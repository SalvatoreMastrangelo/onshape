# Onshape automation — lessons learned (field notes)

Hard-won, verified-in-practice notes from real builds. Read this alongside
`endpoints-and-payloads.md` — it captures the specific 400s/401s that cost time
and the exact corrections. Each entry is **symptom → cause → fix**.

First logged: 2026-06-08, building a multi-part brake pad (sketches with arcs,
extrudes, chamfer, scoped booleans, metadata, STL + render export) entirely via
hand-authored `BTFeature` payloads — no UI capture. It worked; capture-and-replay
is *not* mandatory for analytic sketch loops as long as you verify (see #5/#9).

---

## 1. `eval_featurescript` — `queries` must be a MAP, not a list
- **Symptom:** `400 Cannot deserialize value of type LinkedHashMap<String,List<String>> from Array value` on `POST .../featurescript`.
- **Cause:** API v10 wants `queries` as a JSON object `{}`. The old reference
  said `"queries": []`; the original client helper sent `queries or []`.
- **Fix:** send `{"script": ..., "queries": {}}`. The client's
  `eval_featurescript` has been patched to default to `{}` (see `onshape_api.py`).

## 2. Default datum-plane IDs (Part Studio)
- **Top = `JDC`, Front = `JCC`, Right = `JEC`.** Reusable directly as
  `deterministicIds` in a sketch's `sketchPlane` query.
- Generic way to fetch any geometry's id:
  `transientQueriesToStrings(evaluateQuery(context, qCreatedBy(makeId("Top"), EntityType.FACE)))`.
  The strings it returns ARE the deterministic ids that feature queries accept.

## 3. `transientQueriesToStrings(singleEntityQuery)` returns a STRING, not an array
- **Symptom (FS):** `Iterator loop requires map or array, value is string`.
- **Cause:** when iterating `for (var e in evaluateQuery(...))`, each `e` is a
  single-entity query and `transientQueriesToStrings(e)` comes back as one
  string in v10 — don't `for ... in` over it.
- **Fix:** `ids = append(ids, transientQueriesToStrings(e));` (append the string).
  Avoid `concatenateArrays` for this; per-element `append` is robust.

## 4. Annular-sector sketch from arcs + lines — this DOES work, verify it
- Build a closed loop from 2 arcs (`BTCurveGeometryCircle-115`, param = angle in
  **radians**, increasing) + 2 radial lines (`BTCurveGeometryLine-117`, param =
  signed distance from `pntX/pntY` along `dirX/dirY`). **Share the corner
  `pointId`s across adjacent segments** so the region closes.
- Region selection for the extrude: `BTMIndividualSketchRegionQuery-140` with
  `featureId` = the sketch feature id (selects all regions of that sketch).
- Don't trust feature state alone — confirm the loop closed by checking the
  extrude's solid volume against the analytic value (annular-sector area
  `= (ro^2 - ri^2) * theta`, theta in radians). It matched to 4 sig figs.

## 5. Sketches are NOT automatically "too hard to hand-author"
- The general guidance favors capture-and-replay, but for **analytic loops
  (lines/arcs/circles/rectangles)** hand-authoring is reliable *if you verify
  geometry numerically* (#9). Reserve capture-and-replay for fillet/draft/sheet-
  metal features and anything whose schema you can't predict.

## 6. Boolean `defaultScope: true` merges with ALL solids — scope it
- **Symptom:** two parts silently collapsed into one after an `ADD`/`REMOVE`
  extrude (body count dropped from 2 → 1).
- **Cause:** `operationType` ADD/REMOVE with `defaultScope: true` unions/cuts
  against **every** solid in the studio. Two bodies sharing a coincident face
  (e.g. friction sitting on a backing plate at z=0) get merged even though the
  tool only touched one of them.
- **Fix:** set `defaultScope: false` and pass an explicit
  `booleanScope` (`BTMParameterQueryList-148`, `parameterId: "booleanScope"`)
  with `deterministicIds: [targetBodyId]`. Get the target body's id from FS:
  `transientQueriesToStrings(body)`.
- **Rule:** after every boolean op, re-check the **body count**, not just states.

## 7. When a feature 400s on a parameter, read the feature spec — don't guess enums
- **Symptom:** `Parameter chamferType in feature ... does not match its feature spec`.
- **Fix:** `GET /api/v10/partstudios/d/{did}/w/{wid}/e/{eid}/featurespecs`,
  filter to your `featureType`, and read each parameter's exact `parameterId`,
  `enumName`, and `options`.
- Concrete corrections found this way (chamfer): enum value is **`EQUAL_OFFSETS`**
  (plural, not `EQUAL_OFFSET`); distance `parameterId` is **`width`**; there's
  also a `chamferMethod` enum (`FACE_OFFSET` / `APEX_RANGE`).

## 8. Verifying geometry — filter to solids; volume 0 is usually a wire body
- `qEverything(EntityType.BODY)` also returns the sketch's **wire bodies**
  (volume 0). The first volume read looked like "everything is 0" because the
  one solid was last in the list.
- Use `qBodyType(qEverything(EntityType.BODY), BodyType.SOLID)`. Read
  `evVolume` + `evBox3d` (min/maxCorner give z-extent to confirm placement) and
  compare to expected numbers. Feature state `OK` does **not** prove non-empty
  geometry.

## 9. STL export returns a 307 to a regional host that needs its OWN signature
- **Symptom:** `GET .../stl` → 307 → following it → `401 Unauthenticated`.
- **Cause:** the redirect points to e.g. `cad-euw1.onshape.com/modelexport?...`.
  It is **not** a presigned URL — it must be HMAC-signed over *its* path+query.
  HMAC is path-specific, so the original signature doesn't carry over.
- **Fix:** `allow_redirects=False`, take `Location`, sign
  `('GET', urlparse(loc).path, urlparse(loc).query)`, then GET `loc` with those
  headers. The client's `export_stl` has been patched to do this.

## 10. Shaded render for visual verification (and to show the user)
- `GET .../partstudios/.../shadedviews?viewMatrix=isometric&outputWidth=1100&outputHeight=800&pixelSize=0&useAntiAliasing=true&showAllParts=true`
  → `{"images": ["<base64 png>"]}`. Decode and save. Great for confirming the
  result looks right and for delivering a preview image.

## 11. Naming parts + setting color/material via metadata
- `POST /api/v10/metadata/d/{did}/w/{wid}/e/{eid}/p/{partId}` with
  `{"properties": [{"propertyId": ID, "value": ...}]}`.
- Standard part property ids: **Name `57f3fb8efa3416c06701d60d`**,
  **Appearance `57f3fb8efa3416c06701d60c`**, **Material `57f3fb8efa3416c06701d615`**.
- Appearance value shape: `{"color": {"red":R,"green":G,"blue":B}, "opacity":255, "isGenerated": false}`.
- Discover ids/format for any element with `GET .../metadata/.../p/{partId}`.
- Setting true material (density) needs a full material-library object — fiddly;
  if you only need realism, set Name + Appearance and compute mass from
  volume × density yourself.

## 12. Workflow that proved reliable — BUT mind the rate limit (see #13)
Build **one feature at a time** and check `featureStates` from the **single GET
`/features`** response after a batch. Do **NOT** run an FS eval after *every*
feature — that is what blew the FeatureScript rate limit (#13). Verify geometry
(solid count / volume / bbox) with **one** FS eval at the *end* of a build, or
compute it analytically in Python (you already know the dimensions). Catch the
boolean-merge (#6) and closed-region (#4) issues with the end-of-build check.

---

# Field notes, round 2 (2026-06-08) — detailing a full disc+pad+caliper+assembly

## 13. The `/featurescript` endpoint has a tight quota — it will lock you out
- **Symptom:** after dozens of FS evals, every `POST .../featurescript` returns
  `429 Too many requests` for a long time (≈ an hour). GET `/features`,
  POST `/features`, DELETE, assembly endpoints, and `shadedviews` keep working —
  the throttle is **per-endpoint** and FS is the strict one.
- **Cause:** calling FS twice per feature (body count + volume) plus once per
  chamfer/fillet edge-selection. Dozens of features → hundreds of FS calls.
- **Fixes (do all of these):**
  1. `check()` should be **GET-only** (read `featureStates`); never FS per step.
  2. Need geometry numbers? One FS eval at the very end, or compute in Python.
  3. **Batch every edge selection into ONE FS call** that returns a map/arrays
     `{sel1:[ids], sel2:[ids], ...}` instead of one FS call per chamfer.
  4. Wrap the client so HTTP 429 **waits and retries** (exponential backoff,
     start ~20s, cap ~300s; honour `Retry-After` if present). The user usually
     prefers waiting to failing.
  Roughly: a detailed part went from ~60 FS calls to ~3 with no loss of accuracy.

## 14. `extrude` start offset — place features at any depth without datum planes
- `startOffset:true` + `startOffsetBound:"BLIND"` + `startOffsetDistance:"X mm"`
  shifts the extrude START off the sketch plane. Lets you cut piston bores /
  bosses / face slots at arbitrary z from a sketch on the Top plane.
- **GOTCHA:** `startOffsetOppositeDirection` is **independent** of
  `oppositeDirection`. The start offset always goes +normal unless you set
  `startOffsetOppositeDirection:true`. For features on the −z (inboard) side you
  must set BOTH `oppositeDirection:true` AND `startOffsetOppositeDirection:true`,
  or the cut/add lands in empty space (silent `INFO`, no geometry change).
- The extrude spec also has `symmetric`, `hasSecondDirection`, and full
  second-direction bounds — read them from `featurespecs` (#17).

## 15. FeatureScript reserved word: `box`
- `var box = evBox3d(...)` → `PARSE: mismatched input 'box' expecting ID`.
  `box` is reserved. Use `bx`/`bbx`. (`bb` is fine.)

## 16. Assemblies — positioning, deleting, and the missing endpoints
- **`transformedinstances` ADDS new pre-transformed instances** — it does NOT
  move existing ones. Body:
  `{isRelative:false, transformGroups:[{transform:[16 row-major, metres],
  instances:[{documentId,elementId,workspaceId,isWholePartStudio,isAssembly}]}]}`.
  Insert a whole Part Studio transformed → all its solids land at that transform.
- There is **no delete-instance** and **no move-existing-instance** REST call
  found in v10. To reposition, rebuild the assembly (it's cheap, non-FS).
- **Delete an element/tab:** `DELETE /api/v10/elements/d/{did}/w/{wid}/e/{eid}`
  (returns empty body). Used to scrap a messy assembly / temp viz tab.
- **Design-in-place** is the least-friction strategy: build each part in world
  coords so it inserts at identity; only transform the parts that must differ
  (e.g. the mirrored/opposed second pad: rot 180° about X via
  `[1,0,0,0, 0,-1,0,0, 0,0,-1,tz, 0,0,0,1]`).
- An assembly **auto-updates** when its referenced Part Studios change — only
  rebuild it if a referenced **eid changes** (i.e. you deleted+recreated a part).
- Render an assembly with `GET /api/v10/assemblies/.../shadedviews` (same params
  as part studios).

## 17. Reading feature specs to get exact parameters
- `GET /api/v10/partstudios/d/{did}/w/{wid}/e/{eid}/featurespecs` →
  `{featureSpecs:[ {featureType, parameters:[...]} ]}`. Each parameter has
  `parameterId`, `btType` (`BTParameterSpec*`), `enumName`, `options` (string
  list), and `defaultValue` (the `BTMParameter*` to emit). This is how to learn
  enums/ids for **fillet** (`filletType:EDGE`, `radius`), **chamfer**
  (`chamferType:EQUAL_OFFSETS`, `width`), **cPlane** (`cplaneType:OFFSET`,
  `offset`), **hole** (V3, huge — prefer extrude+chamfer for c'bore/c'sink).

## 18. Scoped booleans for multi-body part studios (revisit of #6)
- A part studio with >1 solid (e.g. pad = backing + friction) needs every
  ADD/REMOVE **scoped**: `defaultScope:false` + `booleanScope`
  (`BTMParameterQueryList-148`, deterministicIds=[bodyId]). Get stable body ids
  once via FS (`transientQueriesToStrings`) — they equal the part ids
  (e.g. `JHD`,`JKD`) and stay valid across later feature edits, so you can reuse
  them WITHOUT another FS call. A tab/boss that doesn't solidly overlap its scope
  body becomes a **separate body** (`INFO`) — give it real overlap.

## 19. Self-calibrating edge selection (robust chamfers)
- Hardcoded radius/z filters miss when your dimension assumptions are slightly
  off (cost me the pad chamfers twice). Instead select by **relative** geometry:
  compute the body's `evBox3d` max/min z in the same FS, then pick circle edges
  whose `evCurveDefinition(...).coordSystem.origin[2]` is within ~0.6 mm of it.
  Grabs "all top-face perimeter edges" without knowing the exact radius.

## 20. Mechanical fit is on YOU — model clearances, then verify
- Parts that share space silently interfere. A caliper looked fine but its
  pistons (protruding to z=±30 mm) overlapped the pad backing (z=±33 mm) → "no
  room for the pad." Always lay out the **z/clearance stack** explicitly
  (disc face → friction → backing → piston tip → plate face) and leave a gap.
- **Verify the fit visually**: build a throwaway assembly of just the mating
  parts (caliper + pads, no disc), render `front`/`isometric`, inspect the gaps,
  then `DELETE` the temp element.

## 21. Efficiency reference
See `references/api-efficiency.md` (request-budget techniques) when a build will
add many features — plan the call budget before you start, not after a 429.
