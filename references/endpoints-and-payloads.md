# Onshape endpoints & payloads — reference

All paths are relative to `https://cad.onshape.com`. Replace `v10` with the
current version if Glassworks shows a newer one. `did`/`wid`/`eid` are document,
workspace, and element ids. Verify any endpoint live in the **Glassworks API
Explorer**: https://cad.onshape.com/glassworks/explorer/

## Table of contents
1. Documents & elements
2. Part Studio features (creating bodies)
3. The capture-and-replay recipe (do this for real feature creation)
4. FeatureScript evaluation
5. Assemblies
6. Part metadata (name/colour)
7. Export
8. Gotchas

---

## 1. Documents & elements
| Action | Method | Path |
|---|---|---|
| List my documents | GET | `/api/v10/documents` |
| Create document | POST | `/api/v10/documents` body `{"name","isPublic"}` |
| List elements (tabs) | GET | `/api/v10/documents/d/{did}/w/{wid}/elements` |
| Create Part Studio | POST | `/api/v10/partstudios/d/{did}/w/{wid}` body `{"name"}` |
| Create Assembly | POST | `/api/v10/assemblies/d/{did}/w/{wid}` body `{"name"}` |
| Create version (restore point) | POST | `/api/v10/documents/d/{did}/versions` body `{"name","workspaceId"}` |

## 2. Part Studio features (creating bodies)
| Action | Method | Path |
|---|---|---|
| Get feature list | GET | `/api/v10/partstudios/d/{did}/w/{wid}/e/{eid}/features` |
| Add feature | POST | `/api/v10/partstudios/d/{did}/w/{wid}/e/{eid}/features` body `{"feature": <BTFeature>}` |
| Update feature | POST | `.../features/featureid/{fid}` body `{"feature": <BTFeature>}` |
| Delete feature | DELETE | `.../features/featureid/{fid}` |

A `BTFeature` is a typed JSON object. A minimal extrude looks structurally like:
```json
{
  "btType": "BTMFeature-134",
  "featureType": "extrude",
  "name": "Extrude 1",
  "parameters": [
    {"btType":"BTMParameterQueryList-148","parameterId":"entities","queries":[/* sketch region */]},
    {"btType":"BTMParameterEnum-145","parameterId":"endBound","value":"BLIND","enumName":"BoundingType"},
    {"btType":"BTMParameterQuantity-147","parameterId":"depth","expression":"10 mm"}
  ]
}
```
Do not author these from scratch in production — use the recipe below.

Third option: `scripts/feature_builders.py` ships ready-made parametric
constructors — sketch entities (`origin_arc, radial_line, line2, annular_sector,
circle, rect`), features (`sketch, extrude, chamfer, fillet`), the deterministic
default-plane ids `TOP/FRONT/RIGHT`, a `PartStudio(client, did, wid, eid)` handle
(`.add(feature)`, `.fs_raw/.fs/.edges`, `.check(label)`), and `render(...)`. Use
it when a build is fully analytic/parametric. **All coordinates are in meters**
(`0.05` = 50 mm); feature quantities auto-convert to mm expression strings. A full
circle must be built as **two half-arcs** (a single 0..π arc can't bound a region)
— `circle()` does this for you. Extrude booleans default to `defaultScope=True`,
which silently merges against **all** bodies (the classic merge trap); pass an
explicit list of body ids to scope it.

## 3. The capture-and-replay recipe (the reliable way)
1. In the Onshape UI, manually create the feature you want (e.g. a sketch + an
   extrude) once, with representative values.
2. `GET .../features` and find your feature in the `features` array. Copy its
   full JSON object verbatim — this is a guaranteed-valid `BTFeature` for the
   current API version.
3. Save it as a template. Replace the numeric `expression` strings (e.g.
   `"10 mm"`) and any sketch coordinates with parameters / f-strings.
4. `POST` the parametrized object back to `.../features` (same doc to add, or a
   fresh doc to reproduce). To generate variants, loop over parameter sets.

This sidesteps schema drift entirely: you are replaying Onshape's own output.
Sketches are the fiddly part — capturing a real sketch feature and editing its
point coordinates is far easier than building `BTMSketch` geometry by hand.

## 4. FeatureScript evaluation
POST `/api/v10/partstudios/d/{did}/w/{wid}/e/{eid}/featurescript`
body `{"script": "<FeatureScript>", "queries": {}}`. NOTE: `queries` must be a
JSON **map** `{}`, not a list — a `[]` returns 400 (see lessons-learned.md #1).

Use for measurement, queries, and validation (e.g. "what is the mass / bounding
box / face count after my edits"). Example script body:
```
function(context is Context, queries) {
    return evVolume(context, { "entities": qEverything(EntityType.BODY) });
}
```
The response contains a serialized result you parse out of `result.message`.
For persistent algorithmic geometry, put FeatureScript in a **Feature Studio**
element and reference the custom feature from the Part Studio.

## 5. Assemblies
| Action | Method | Path |
|---|---|---|
| Get assembly definition | GET | `/api/v10/assemblies/d/{did}/w/{wid}/e/{eid}` |
| Insert instance | POST | `.../e/{eid}/instances` body `{documentId, elementId, workspaceId, isWholePartStudio|partId}` |
| Transform instances | POST | `.../e/{eid}/transformedinstances` |
| Create mate / relations | POST | use captured payloads from a hand-built mate |

Insert from a **version** (set `versionId` instead of `workspaceId`) when you
want the assembly to reference a frozen state rather than the live workspace.

Plain `instances` only drops parts at the origin. To **position** a part, POST to
`transformedinstances` with a 16-element row-major 4×4 transform — the translation
sits in the last column (indices **3, 7, 11**) in **meters**:
```json
{
  "isRelative": false,
  "transformGroups": [
    {
      "transform": [1,0,0,0, 0,1,0,0, 0,0,1,0.028, 0,0,0,1],
      "instances": [
        {"documentId":"...","elementId":"...","workspaceId":"...",
         "isWholePartStudio":true,"isAssembly":false}
      ]
    }
  ]
}
```
The example above offsets the part +28 mm in z. Client helpers:
`add_instance(...)` (origin only) and `add_transformed_instance(did, wid, eid,
source_did, source_eid, transform, ...)`.

## 6. Part metadata (name/colour)
| Action | Method | Path |
|---|---|---|
| List parts (get `partId`) | GET | `/api/v10/parts/d/{did}/w/{wid}/e/{eid}` |
| Set part name / colour | POST | `/api/v10/metadata/d/{did}/w/{wid}/e/{eid}/p/{partId}` |

Properties are keyed by opaque `propertyId`. The two you almost always want:

| Property | propertyId | Value |
|---|---|---|
| Name | `57f3fb8efa3416c06701d60d` | the string |
| Appearance / colour | `57f3fb8efa3416c06701d60c` | `{"color":{"red":R,"green":G,"blue":B},"opacity":255,"isGenerated":false}` (R/G/B 0–255) |

```json
{
  "jsonType": "metadata-part",
  "properties": [
    {"propertyId":"57f3fb8efa3416c06701d60d","value":"Rotor"},
    {"propertyId":"57f3fb8efa3416c06701d60c",
     "value":{"color":{"red":200,"green":40,"blue":40},"opacity":255,"isGenerated":false}}
  ]
}
```
Client helpers: `get_parts(did, wid, eid)` and
`set_part_metadata(did, wid, eid, part_id, name=..., color=(r,g,b))`.

## 7. Export (connects to printing / sim)
| Format | Path |
|---|---|
| STL (mesh, for 3D printing) | GET `.../partstudios/.../stl?mode=binary&units=millimeter` |
| STEP / Parasolid / glTF | POST `.../partstudios/.../translations` (async; poll the translation id) |

STL is synchronous and returns bytes. STEP/Parasolid go through the async
translation endpoint: POST to start, then GET `/api/v10/translations/{id}` until
`requestState == "DONE"`, then download from the returned `resultExternalDataIds`.

## 8. Gotchas
- **401 Unauthorized**: almost always the signing string. Check field order
  (method, nonce, date, content-type, path, query), lowercase, trailing `\n`,
  and that the Date header is English RFC-1123 (locale bug).
- **403 Forbidden**: the API key lacks the scope, or you don't have access to
  that document.
- **404 on a known endpoint**: version mismatch — bump/lower `API_VERSION`.
- **Stale reads after a write**: writes create a new microversion; re-`GET` the
  feature list rather than reusing ids from before the write.
- **Sketches**: hardest payloads. Always capture-and-replay rather than build.
