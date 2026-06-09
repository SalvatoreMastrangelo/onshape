"""
Parametric sketch + feature builders for the Onshape REST API.

These construct the BTMSketch / BTFeature JSON that `POST .../features` expects,
so you can author geometry *in code* instead of capture-and-replay. Distilled
from a real, fully-automated brake-disc / caliper / pad build. Capture-and-replay
(see references/endpoints-and-payloads.md §3) is still the safest path for
one-off or unusual features; reach for these helpers when a build is analytic and
parametric (every dimension is a number you compute) and you want to generate it
end-to-end without touching the UI.

UNITS — everything here is METERS.
  Sketch geometry coordinates are stored as raw doubles in Onshape's base unit
  (meters): `circle("c_", 0.05, 0, 0.05)` is a 50 mm-radius circle centered 50 mm
  out. Feature quantities (extrude depth, chamfer width, fillet radius) are
  Onshape *expression strings* with units — these helpers convert meters → a
  millimetre expression for you (`depth=0.01` → `"10.0 mm"`). So you pass meters
  everywhere and keep one unit in your head.

DEFAULT PLANES — TOP / FRONT / RIGHT are the deterministic ids Onshape assigns the
  three default datum planes in *every* new Part Studio; they are stable across
  studios, so you can sketch on them without a query. If a sketch-plane reference
  ever 400s, `GET .../features` and confirm the default-plane ids for that studio.

Usage:
    from onshape_api import OnshapeClient
    from feature_builders import PartStudio, sketch, extrude, circle, TOP

    c   = OnshapeClient(auto_retry=True)
    ps  = PartStudio(c, did, wid, eid)
    sk  = ps.add(sketch("Boss sketch", circle("b_", 0.0, 0.0, 0.025)))  # r=25mm
    ps.add(extrude("Boss", sk, 0.010))                                  # 10mm deep
    ps.check("after boss")                                             # GET-only regen check
"""
import math

from onshape_api import API_VERSION

# Deterministic ids of the three default datum planes (same in every part studio).
TOP, FRONT, RIGHT = "JDC", "JCC", "JEC"


# ---------------------------------------------------------------- sketch entities
# All coordinates are in METERS. Each helper returns a list of BTMSketchCurveSegment
# dicts; concatenate them and hand the list to sketch(). Entity/point ids only need
# to be unique within a sketch — the `prefix` argument keeps them distinct.

def origin_arc(eid_, radius, a0, a1, sp, ep, cid):
    """Arc of `radius` centered on the sketch origin, sweeping a0->a1 (radians)."""
    return {"btType": "BTMSketchCurveSegment-155", "entityId": eid_,
            "startPointId": sp, "endPointId": ep, "startParam": a0, "endParam": a1,
            "centerId": cid,
            "geometry": {"btType": "BTCurveGeometryCircle-115", "radius": radius,
                         "xCenter": 0.0, "yCenter": 0.0, "xDir": 1.0, "yDir": 0.0,
                         "clockwise": False}}


def radial_line(eid_, angle, r0, r1, sp, ep):
    """Line along a ray from the origin at `angle`, from radius r0 to r1."""
    return {"btType": "BTMSketchCurveSegment-155", "entityId": eid_,
            "startPointId": sp, "endPointId": ep, "startParam": r0, "endParam": r1,
            "geometry": {"btType": "BTCurveGeometryLine-117", "pntX": 0.0, "pntY": 0.0,
                         "dirX": math.cos(angle), "dirY": math.sin(angle)}}


def line2(eid_, p0, p1, sp, ep):
    """Straight segment between two (x, y) points."""
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    L = math.hypot(dx, dy)
    return {"btType": "BTMSketchCurveSegment-155", "entityId": eid_,
            "startPointId": sp, "endPointId": ep, "startParam": 0.0, "endParam": L,
            "geometry": {"btType": "BTCurveGeometryLine-117", "pntX": p0[0], "pntY": p0[1],
                         "dirX": dx / L, "dirY": dy / L}}


def annular_sector(prefix, ri, ro, theta, phi=0.0):
    """Closed annular sector (pie slice with a hole): inner radius ri, outer ro,
    centered on angle `phi`, half-width `theta` (radians). Returns 4 segments."""
    a0, a1 = phi - theta, phi + theta
    pA, pB, pC, pD = (prefix + n for n in "ABCD")
    cid = prefix + "ctr"
    return [radial_line(prefix + "l0", a0, ri, ro, pA, pB),
            origin_arc(prefix + "out", ro, a0, a1, pB, pC, cid),
            radial_line(prefix + "l1", a1, ro, ri, pC, pD),
            origin_arc(prefix + "in", ri, a0, a1, pA, pD, cid)]


def circle(prefix, cx, cy, r):
    """A full circle. Onshape stores a closed circle as TWO half-arcs, not one
    segment — building it as a single 0..2pi arc fails to bound a region."""
    g = {"btType": "BTCurveGeometryCircle-115", "radius": r, "xCenter": cx,
         "yCenter": cy, "xDir": 1.0, "yDir": 0.0, "clockwise": False}
    pR, pL = prefix + "R", prefix + "L"
    return [{"btType": "BTMSketchCurveSegment-155", "entityId": prefix + "a1",
             "startPointId": pR, "endPointId": pL, "startParam": 0.0, "endParam": math.pi,
             "centerId": prefix + "c", "geometry": g},
            {"btType": "BTMSketchCurveSegment-155", "entityId": prefix + "a2",
             "startPointId": pL, "endPointId": pR, "startParam": math.pi, "endParam": 2 * math.pi,
             "centerId": prefix + "c", "geometry": dict(g)}]


def rect(prefix, cx, cy, w, h, ang):
    """Rectangle centered at (cx, cy), size w x h, rotated by `ang` (radians)."""
    ca, sa = math.cos(ang), math.sin(ang)

    def R(dx, dy):
        return (cx + dx * ca - dy * sa, cy + dx * sa + dy * ca)

    p = [R(-w / 2, -h / 2), R(w / 2, -h / 2), R(w / 2, h / 2), R(-w / 2, h / 2)]
    ids = [prefix + str(i) for i in range(4)]
    return [line2(prefix + f"e{i}", p[i], p[(i + 1) % 4], ids[i], ids[(i + 1) % 4])
            for i in range(4)]


# ----------------------------------------------------------------------- features

def sketch(name, ents, plane=TOP):
    """A newSketch feature on `plane` (default TOP) containing `ents` (a list of
    sketch-entity dicts from the helpers above). Returns a BTFeature dict."""
    return {"btType": "BTMSketch-151", "featureType": "newSketch", "name": name,
            "parameters": [{"btType": "BTMParameterQueryList-148", "parameterId": "sketchPlane",
                            "queries": [{"btType": "BTMIndividualQuery-138",
                                         "deterministicIds": [plane]}]}],
            "entities": ents, "constraints": []}


def extrude(name, sk, depth, op="NEW", opposite=False, symmetric=False,
            start_off=None, start_opposite=False, scope=True):
    """Extrude the regions of sketch feature-id `sk` by `depth` meters.

    op:        "NEW" | "ADD" | "REMOVE" | "INTERSECT".
    opposite:  flip the extrude direction.
    symmetric: extrude both ways (total length = 2*depth).
    start_off: offset the START of the extrude by this many meters (a "from"
               offset); start_opposite flips that offset direction.
    scope:     for ADD/REMOVE booleans — True merges against ALL bodies
               (defaultScope). Pass a LIST of deterministic body ids to limit the
               boolean to specific bodies (defaultScope=False). NOTE: leaving the
               default True is the classic silent-merge trap — two separate bodies
               you meant to keep distinct get unioned. See lessons-learned.md.
    """
    p = [{"btType": "BTMParameterEnum-145", "parameterId": "bodyType", "value": "SOLID",
          "enumName": "ExtendedToolBodyType"},
         {"btType": "BTMParameterEnum-145", "parameterId": "operationType", "value": op,
          "enumName": "NewBodyOperationType"},
         {"btType": "BTMParameterQueryList-148", "parameterId": "entities",
          "queries": [{"btType": "BTMIndividualSketchRegionQuery-140", "featureId": sk}]},
         {"btType": "BTMParameterEnum-145", "parameterId": "endBound", "value": "BLIND",
          "enumName": "BoundingType"},
         {"btType": "BTMParameterQuantity-147", "parameterId": "depth",
          "expression": f"{depth * 1000.0} mm"},
         {"btType": "BTMParameterBoolean-144", "parameterId": "oppositeDirection",
          "value": opposite},
         {"btType": "BTMParameterBoolean-144", "parameterId": "symmetric",
          "value": symmetric}]
    if start_off is not None:
        p += [{"btType": "BTMParameterBoolean-144", "parameterId": "startOffset", "value": True},
              {"btType": "BTMParameterEnum-145", "parameterId": "startOffsetBound",
               "value": "BLIND", "enumName": "StartOffsetType"},
              {"btType": "BTMParameterQuantity-147", "parameterId": "startOffsetDistance",
               "expression": f"{start_off * 1000.0} mm"},
              {"btType": "BTMParameterBoolean-144", "parameterId": "startOffsetOppositeDirection",
               "value": start_opposite}]
    if op in ("ADD", "REMOVE", "INTERSECT"):
        if scope is True:
            p.append({"btType": "BTMParameterBoolean-144", "parameterId": "defaultScope",
                      "value": True})
        else:  # explicit list of deterministic body ids
            p.append({"btType": "BTMParameterBoolean-144", "parameterId": "defaultScope",
                      "value": False})
            p.append({"btType": "BTMParameterQueryList-148", "parameterId": "booleanScope",
                      "queries": [{"btType": "BTMIndividualQuery-138", "deterministicIds": scope}]})
    return {"btType": "BTMFeature-134", "featureType": "extrude", "name": name, "parameters": p}


def chamfer(name, edge_ids, width):
    """Equal-offset chamfer of `width` meters on the given edge ids. The chamfer
    enum that actually works is EQUAL_OFFSETS (see lessons-learned.md)."""
    return {"btType": "BTMFeature-134", "featureType": "chamfer", "name": name, "parameters": [
        {"btType": "BTMParameterEnum-145", "parameterId": "chamferType",
         "value": "EQUAL_OFFSETS", "enumName": "ChamferType"},
        {"btType": "BTMParameterQueryList-148", "parameterId": "entities",
         "queries": [{"btType": "BTMIndividualQuery-138", "deterministicIds": edge_ids}]},
        {"btType": "BTMParameterQuantity-147", "parameterId": "width",
         "expression": f"{width * 1000.0} mm"}]}


def fillet(name, edge_ids, radius):
    """Edge fillet of `radius` meters on the given edge ids."""
    return {"btType": "BTMFeature-134", "featureType": "fillet", "name": name, "parameters": [
        {"btType": "BTMParameterEnum-145", "parameterId": "filletType", "value": "EDGE",
         "enumName": "FilletType"},
        {"btType": "BTMParameterQueryList-148", "parameterId": "entities",
         "queries": [{"btType": "BTMIndividualQuery-138", "deterministicIds": edge_ids}]},
        {"btType": "BTMParameterQuantity-147", "parameterId": "radius",
         "expression": f"{radius * 1000.0} mm"}]}


# ----------------------------------------------------------- part-studio handle

class PartStudio:
    """Thin convenience wrapper around one Part Studio: add features, run
    FeatureScript, and do a rate-limit-friendly GET-only regen check.

        ps = PartStudio(client, did, wid, eid)
    """

    def __init__(self, client, did, wid, eid):
        self.c, self.did, self.wid, self.eid = client, did, wid, eid
        self.path = client._ps(did, wid, eid)

    def add(self, feature):
        """POST one BTFeature; returns the new featureId."""
        return self.c.request("POST", self.path + "/features",
                              body={"feature": feature}).get("feature", {}).get("featureId")

    def fs_raw(self, script):
        """POST a raw FeatureScript function string; returns the full response."""
        return self.c.request("POST", self.path + "/featurescript",
                              body={"script": script, "queries": {}})

    def fs(self, expr):
        """Eval a FeatureScript expression with `s` pre-bound to all solid bodies
        and `bb` to their bounding box. Returns the serialized result value.
        Costs one /featurescript call — the rate-limited endpoint, so batch
        these (see references/api-efficiency.md)."""
        s = ("function(context is Context, queries){"
             " var s=qBodyType(qEverything(EntityType.BODY),BodyType.SOLID);"
             " var bb=evBox3d(context,{\"topology\":s}); return " + expr + "; }")
        return self.fs_raw(s)["result"]["value"]

    def edges(self, body_script):
        """Run a FeatureScript function BODY that returns an array of edge
        strings; returns them as a Python list. Batch all edge selections into
        ONE call where possible — each call hits the limited endpoint."""
        r = self.fs_raw("function(context is Context, queries){" + body_script + "}")
        return [e["value"] for e in r["result"]["value"]]

    def check(self, label=""):
        """GET-only regen check — NO FeatureScript, so it does not touch the
        rate-limited endpoint. Reads the `featureStates` map from a single
        GET /features and flags anything not OK. Returns True if all clean.

        Necessary but NOT sufficient: 'OK' means the feature regenerated, not
        that the geometry is what you intended (a boolean can silently merge
        bodies; an empty sketch region extrudes to volume 0). For those, do ONE
        end-of-build FS report of body count + volumes (see api-efficiency.md)."""
        fl = self.c.request("GET", self.path + "/features")
        fsd = fl.get("featureStates", {}) or {}
        bad = [(f.get("name"), fsd.get(f.get("featureId"), {}).get("featureStatus"))
               for f in fl.get("features", [])
               if fsd.get(f.get("featureId"), {}).get("featureStatus") not in ("OK", None)]
        print(f"  [{label}] features OK" if not bad else f"  [{label}] !! {bad}")
        return not bad


def render(client, did, wid, eid, view, path, w=1200, h=900, asm=False):
    """Save a shaded PNG of a part studio (or assembly, asm=True) to `path`.
    `view` is an Onshape named view ("isometric", "front", "top", ...) or a
    16-element view matrix. Renders are not the rate-limited endpoint, but they
    still cost annual quota — one isometric is usually enough."""
    import base64
    kind = "assemblies" if asm else "partstudios"
    q = {"viewMatrix": view, "outputWidth": str(w), "outputHeight": str(h),
         "pixelSize": "0", "useAntiAliasing": "true", "showAllParts": "true"}
    r = client.request("GET", f"/api/{API_VERSION}/{kind}/d/{did}/w/{wid}/e/{eid}/shadedviews",
                       query=q)
    with open(path, "wb") as fh:
        fh.write(base64.b64decode(r["images"][0]))
    print("  saved", path)
    return path
