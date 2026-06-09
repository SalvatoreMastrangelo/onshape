"""
Minimal, dependency-light Onshape REST client.

Why this exists:
  Onshape's official Python clients (onshape-client / onshapepy) are archived
  and pinned to old API versions. The robust path in 2026 is to talk to the
  REST API directly. This file does exactly that: HMAC-signed requests plus a
  handful of convenience methods for the operations a skill actually needs.

Auth:
  Onshape signs: METHOD \n NONCE \n DATE \n CONTENT-TYPE \n PATH \n QUERY \n
  (lowercased), HMAC-SHA256 with the secret key, base64-encoded. The request
  BODY is NOT part of the signature. The Date header must be RFC-1123 in
  ENGLISH regardless of system locale -- we use email.utils.formatdate to
  guarantee that (a classic source of mysterious 401s on non-English machines).

Credentials:
  Generate an API key pair at https://dev-portal.onshape.com (Developer Portal)
  -> "API keys". Give it the scopes you need (Read/Write application data).
  Then export:
      export ONSHAPE_ACCESS_KEY=...
      export ONSHAPE_SECRET_KEY=...
"""

import os
import re
import sys
import json
import time
import base64
import hashlib
import hmac
import random
import string
from email.utils import formatdate
from urllib.parse import urlencode, urlparse

import requests

# The API is versioned in the path (/api/v{N}/...). Onshape bumps this often and
# newer versions add stricter element-type checking. Keep it in ONE place so you
# can confirm the current default in the Glassworks explorer and bump it here.
#   https://cad.onshape.com/glassworks/explorer/
DEFAULT_BASE = "https://cad.onshape.com"
API_VERSION = "v10"   # verify against Glassworks; most endpoints also work unversioned


class OnshapeError(RuntimeError):
    """Carries status_code and (on 429) retry_after seconds so callers can
    back off correctly. See references/api-efficiency.md."""
    def __init__(self, message, status_code=None, retry_after=None, headers=None):
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after
        self.headers = headers or {}


class OnshapeClient:
    def __init__(self, access_key=None, secret_key=None, base_url=DEFAULT_BASE, auto_retry=False, max_retries=8):
        access_key = access_key or os.environ.get("ONSHAPE_ACCESS_KEY")
        secret_key = secret_key or os.environ.get("ONSHAPE_SECRET_KEY")
        if not access_key or not secret_key:
            raise OnshapeError(
                "Set ONSHAPE_ACCESS_KEY and ONSHAPE_SECRET_KEY (env vars) "
                "or pass them explicitly."
            )
        self.access_key = access_key.encode("utf-8")
        self.secret_key = secret_key.encode("utf-8")
        self.base_url = base_url.rstrip("/")
        self.auto_retry = auto_retry      # on 429, sleep Retry-After and retry
        self.max_retries = max_retries

    # ---- low-level signing -------------------------------------------------
    @staticmethod
    def _nonce(n=25):
        alphabet = string.ascii_letters + string.digits
        return "".join(random.choice(alphabet) for _ in range(n))

    def _headers(self, method, path, query_string="", ctype="application/json"):
        nonce = self._nonce()
        date = formatdate(timeval=None, localtime=False, usegmt=True)  # locale-safe RFC1123
        to_sign = (
            f"{method}\n{nonce}\n{date}\n{ctype}\n{path}\n{query_string}\n"
        ).lower().encode("utf-8")
        sig = base64.b64encode(
            hmac.new(self.secret_key, to_sign, hashlib.sha256).digest()
        )
        auth = b"On " + self.access_key + b":HmacSHA256:" + sig
        return {
            "Date": date,
            "On-Nonce": nonce,
            "Authorization": auth.decode("utf-8"),
            "Content-Type": ctype,
            "Accept": "application/json",
        }

    def request(self, method, path, query=None, body=None):
        """Signed request. With auto_retry=True, transparently waits out HTTP 429
        rate limits (honouring the Retry-After header) and retries up to
        max_retries times. 402 (annual quota exhausted) and every other error are
        never retried -- they raise immediately. See references/api-efficiency.md."""
        attempt = 0
        while True:
            try:
                return self._request_once(method, path, query, body)
            except OnshapeError as e:
                if (not self.auto_retry or e.status_code != 429
                        or attempt >= self.max_retries):
                    raise
                wait = (e.retry_after + 2) if e.retry_after else min(2 ** attempt + 1, 60)
                attempt += 1
                print(f"  [429] {method} {path} -- waiting {wait}s "
                      f"(retry {attempt}/{self.max_retries})", file=sys.stderr, flush=True)
                time.sleep(wait)

    def _request_once(self, method, path, query=None, body=None):
        """path must start with /api/...  query is a dict. body is a dict (JSON)."""
        method = method.upper()
        query_string = urlencode(query or {})
        headers = self._headers(method, path, query_string)
        url = self.base_url + path + (f"?{query_string}" if query_string else "")
        data = json.dumps(body) if body is not None else None
        resp = requests.request(method, url, data=data, headers=headers, timeout=60)
        if resp.status_code >= 400:
            ra = resp.headers.get("Retry-After")
            raise OnshapeError(
                f"{method} {path} -> {resp.status_code}: {resp.text[:800]}",
                status_code=resp.status_code,
                retry_after=int(ra) if ra and str(ra).isdigit() else None,
                headers=dict(resp.headers),
            )
        return resp.json() if resp.content and "json" in resp.headers.get("Content-Type", "") else resp.content

    # ---- url helpers -------------------------------------------------------
    @staticmethod
    def parse_url(doc_url):
        """Turn a browser URL into (did, wvm_type, wvmid, eid).
        e.g. https://cad.onshape.com/documents/<did>/w/<wid>/e/<eid>"""
        m = re.search(r"/documents/([^/]+)/(w|v|m)/([^/]+)(?:/e/([^/?#]+))?", doc_url)
        if not m:
            raise OnshapeError(f"Could not parse Onshape URL: {doc_url}")
        return m.group(1), m.group(2), m.group(3), m.group(4)

    def _ps(self, did, wid, eid):
        return f"/api/{API_VERSION}/partstudios/d/{did}/w/{wid}/e/{eid}"

    def _asm(self, did, wid, eid):
        return f"/api/{API_VERSION}/assemblies/d/{did}/w/{wid}/e/{eid}"

    # ---- documents & elements ---------------------------------------------
    def create_document(self, name, public=False):
        return self.request("POST", f"/api/{API_VERSION}/documents",
                            body={"name": name, "isPublic": public})

    def create_part_studio(self, did, wid, name="Part Studio"):
        return self.request("POST", f"/api/{API_VERSION}/partstudios/d/{did}/w/{wid}",
                            body={"name": name})

    def create_assembly(self, did, wid, name="Assembly"):
        return self.request("POST", f"/api/{API_VERSION}/assemblies/d/{did}/w/{wid}",
                            body={"name": name})

    def list_elements(self, did, wid):
        return self.request("GET", f"/api/{API_VERSION}/documents/d/{did}/w/{wid}/elements")

    def delete_element(self, did, wid, eid):
        """Delete a tab (Part Studio / Assembly / etc.). Handy for idempotent
        rebuilds: remove the old element, then recreate it from scratch."""
        return self.request("DELETE", f"/api/{API_VERSION}/elements/d/{did}/w/{wid}/e/{eid}")

    # ---- part studio features (the "create bodies" surface) ----------------
    def get_features(self, did, wid, eid):
        return self.request("GET", self._ps(did, wid, eid) + "/features")

    def get_parts(self, did, wid, eid):
        """List the parts in a Part Studio. Each item has a `partId` you need for
        metadata, mass properties, per-part STL export, assembly insertion, etc."""
        return self.request("GET", f"/api/{API_VERSION}/parts/d/{did}/w/{wid}/e/{eid}")

    # ---- part metadata (name / colour) ----
    def set_part_metadata(self, did, wid, eid, part_id, name=None, color=None):
        """Rename a part and/or set its appearance colour. Onshape's metadata API
        keys properties by opaque propertyId; the two you almost always want:
            name        -> 57f3fb8efa3416c06701d60d  (value = the string)
            appearance  -> 57f3fb8efa3416c06701d60c  (value = {color:{red,green,
                           blue}, opacity, isGenerated})
        `color` is an (r, g, b) tuple, each 0-255."""
        props = []
        if name is not None:
            props.append({"propertyId": "57f3fb8efa3416c06701d60d", "value": name})
        if color is not None:
            r, g, b = color
            props.append({"propertyId": "57f3fb8efa3416c06701d60c",
                          "value": {"color": {"red": r, "green": g, "blue": b},
                                    "opacity": 255, "isGenerated": False}})
        return self.request("POST",
                            f"/api/{API_VERSION}/metadata/d/{did}/w/{wid}/e/{eid}/p/{part_id}",
                            body={"jsonType": "metadata-part", "properties": props})

    def add_feature(self, did, wid, eid, feature):
        """feature = a BTFeature dict (see references/endpoints-and-payloads.md).
        Best obtained via the capture-and-replay pattern, not hand-written."""
        return self.request("POST", self._ps(did, wid, eid) + "/features",
                            body={"feature": feature})

    def update_feature(self, did, wid, eid, feature_id, feature):
        return self.request("POST", self._ps(did, wid, eid) + f"/features/featureid/{feature_id}",
                            body={"feature": feature})

    def delete_feature(self, did, wid, eid, feature_id):
        return self.request("DELETE", self._ps(did, wid, eid) + f"/features/featureid/{feature_id}")

    def eval_featurescript(self, did, wid, eid, script, queries=None):
        """Run FeatureScript in the context of a part studio. Great for
        measurements, queries, and validation. Returns the serialized result.

        NOTE: API v10 wants `queries` as a JSON MAP, not a list. Passing []
        yields 400 "Cannot deserialize ... LinkedHashMap from Array".
        See references/lessons-learned.md #1."""
        body = {"script": script, "queries": queries if queries is not None else {}}
        return self.request("POST", self._ps(did, wid, eid) + "/featurescript", body=body)

    # ---- assemblies --------------------------------------------------------
    def add_instance(self, did, wid, eid, source_did, source_eid,
                     source_wvm="w", source_wvmid=None, part_id=None):
        """Insert a part/part-studio (or another assembly) into an assembly."""
        body = {
            "documentId": source_did,
            "elementId": source_eid,
            "isAssembly": False,
            "isWholePartStudio": part_id is None,
        }
        if source_wvm == "v":
            body["versionId"] = source_wvmid
        else:
            body["workspaceId"] = source_wvmid or wid
        if part_id:
            body["partId"] = part_id
        return self.request("POST", self._asm(did, wid, eid) + "/instances", body=body)

    def add_transformed_instance(self, did, wid, eid, source_did, source_eid, transform,
                                 source_wvm="w", source_wvmid=None, is_relative=False):
        """Insert a part studio into an assembly AT A GIVEN POSITION. Plain
        add_instance drops parts at the origin; this places them. `transform` is a
        16-element ROW-MAJOR 4x4 matrix; the translation lives in the last column
        (indices 3, 7, 11) in METERS. Identity-with-offset example (move +28mm in
        z): [1,0,0,0, 0,1,0,0, 0,0,1,0.028, 0,0,0,1]. Uses POST
        .../transformedinstances."""
        inst = {"documentId": source_did, "elementId": source_eid,
                "isWholePartStudio": True, "isAssembly": False}
        if source_wvm == "v":
            inst["versionId"] = source_wvmid
        else:
            inst["workspaceId"] = source_wvmid or wid
        body = {"isRelative": is_relative,
                "transformGroups": [{"transform": list(transform), "instances": [inst]}]}
        return self.request("POST", self._asm(did, wid, eid) + "/transformedinstances", body=body)

    def get_assembly(self, did, wid, eid):
        return self.request("GET", self._asm(did, wid, eid))

    # ---- export (connects to fabrication / simulation) ---------------------
    def export_stl(self, did, wid, eid, query=None):
        """Export STL bytes. The endpoint 307-redirects to a REGIONAL host
        (e.g. cad-euw1.onshape.com/modelexport?...) that is NOT a presigned URL
        -- it must be HMAC-signed over its OWN path+query. So: don't follow the
        redirect automatically; re-sign the Location. See lessons-learned.md #9."""
        q = {"mode": "binary", "units": "millimeter"}
        q.update(query or {})
        path = self._ps(did, wid, eid) + "/stl"
        qs = urlencode(q)
        url = self.base_url + path + (f"?{qs}" if qs else "")
        resp = requests.get(url, headers=self._headers("GET", path, qs),
                            allow_redirects=False, timeout=120)
        if resp.status_code in (301, 302, 303, 307, 308):
            loc = resp.headers["Location"]
            u = urlparse(loc)
            resp = requests.get(loc, headers=self._headers("GET", u.path, u.query),
                                timeout=180)
        if resp.status_code >= 400:
            raise OnshapeError(f"GET stl -> {resp.status_code}: {resp.text[:400]}")
        return resp.content


if __name__ == "__main__":
    # tiny smoke test: list the documents you can see
    c = OnshapeClient()
    docs = c.request("GET", f"/api/{API_VERSION}/documents", query={"filter": 0, "limit": 5})
    for d in docs.get("items", []):
        print(d["id"], "-", d["name"])
