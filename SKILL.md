---
name: onshape
description: Create, modify, and inspect Onshape CAD documents, Part Studios, parts/bodies, and assemblies through the Onshape REST API. Invoke explicitly as /onshape <task> to drive CAD operations, or it triggers automatically whenever the user mentions Onshape, a cad.onshape.com URL, or wants to build/automate/modify CAD bodies, features, or assemblies, generate design variants, or export models (STL/STEP) — even if "Onshape" is not named.
argument-hint: [what to create, modify, or inspect — e.g. "add a 50x20x5mm plate to <doc url>"]
---

# Onshape Automation

Drive Onshape programmatically via its REST API: build Part Studios and features
(bodies), assemble parts, read/modify existing documents, and export geometry.

## Operating procedure (when invoked as /onshape <task>)

The task is in `$ARGUMENTS`. If that is empty, use the request from the
conversation instead. Work through these steps:

1. **Understand the repo context first.** Before touching Onshape, read what the
   project already knows: the auto-loaded `CLAUDE.md`, and scan for an `onshape/`,
   `cad/`, or `hardware/` directory, existing automation scripts, saved document
   URLs, parameter files, or notes. Match the project's conventions (units,
   naming, where outputs go) instead of inventing your own.
2. **Verify credentials.** Confirm `ONSHAPE_ACCESS_KEY` and `ONSHAPE_SECRET_KEY`
   are set. If not, stop and ask the user to export them (keys come from
   https://dev-portal.onshape.com). Never put keys in files.
3. **Resolve the target.** New design -> `create_document`. Existing project ->
   parse the document URL with `OnshapeClient.parse_url` and read the current
   state (`get_features` / `get_assembly`) before changing anything.
4. **Plan, then state it.** Briefly say what operations you will run and what will
   change. The API writes to the LIVE workspace, so for anything destructive or
   bulk, create a version (a restore point) or work in a copy first, and confirm
   with the user before writing.
5. **Execute** via `scripts/onshape_api.py`, using the strategy section below.
6. **Verify and report.** Re-read the feature list or mass properties to confirm
   the result, and give the user the document URL.

## The data model (read this once)

- **Document** (`did`) is the container. Work happens on a **workspace** (`wid`,
  editable), a **version** (`vid`, frozen), or a **microversion** (`mid`). URLs
  encode this as `.../d/<did>/w|v|m/<id>`.
- A document holds **elements** (`eid`): Part Studios, Assemblies, Drawings,
  Feature Studios. A Part Studio holds **features** whose evaluation produces
  **parts/bodies**.
- So "create a body" = add features to a Part Studio. "Build an assembly" =
  create an Assembly element, insert instances, mate them. "Modify a project" =
  read the feature list, then update/delete features.

## Choosing how to create geometry

1. **Capture-and-replay (default).** Build the feature once in the UI,
   `GET .../features` to read the exact `BTFeature` JSON, parametrize it, `POST`
   it back. You replay Onshape's own valid output, sidestepping schema drift.
2. **FeatureScript.** For algorithmic/parametric geometry — store it in a Feature
   Studio or run `eval_featurescript` for measurements/queries.
3. **Code-authored payloads via `scripts/feature_builders.py`.** Hand-built JSON
   is brittle alone, but this module packages the verified `BTFeature`/`BTMSketch`
   shapes (sketch, extrude with boolean-scope handling, chamfer, fillet,
   circle-as-two-arcs, `annular_sector`, etc.) plus a `PartStudio` handle. Reach
   for it when the design is analytic/parametric — coords in meters, feature
   quantities auto-converted to mm.

See `references/endpoints-and-payloads.md` before writing feature payloads, and
`references/lessons-learned.md` for verified fixes to the 400s/401s that bite in
practice (FS `queries` must be a map, boolean `defaultScope` merges all bodies,
chamfer enum is `EQUAL_OFFSETS`, STL export needs redirect re-signing, etc.).

## Common workflows

**Create from scratch**
```python
from onshape_api import OnshapeClient
c = OnshapeClient()
doc = c.create_document("Generated Wing v3")
did, wid = doc["id"], doc["defaultWorkspace"]["id"]
ps = c.create_part_studio(did, wid, "Wing")
```
**Modify an existing project**
```python
did, _, wid, eid = OnshapeClient.parse_url(user_url)
feats = c.get_features(did, wid, eid)
c.update_feature(did, wid, eid, feature_id, edited_feature)
```
**Assemble**
```python
asm = c.create_assembly(did, wid, "Drone Assembly")
c.add_instance(did, wid, asm["id"], source_did=did, source_eid=ps["id"])
```
**Author geometry in code**
```python
from onshape_api import OnshapeClient
from feature_builders import PartStudio, sketch, extrude, circle
c = OnshapeClient(auto_retry=True)
ps = PartStudio(c, did, wid, ps_eid)
sk = ps.add(sketch("Boss", circle("b_", 0.0, 0.0, 0.025)))  # 25mm-radius, meters
ps.add(extrude("Boss", sk, 0.010))                           # 10mm deep
ps.check("after boss")                                       # GET-only regen check
```
**Export for fabrication / simulation**
```python
open("wing.stl","wb").write(c.export_stl(did, wid, eid))
```

## Guardrails

- Writes hit the LIVE workspace. Create a version before destructive/bulk edits,
  and confirm what will change first.
- The API is rate-limited; batch reads, avoid tight polling loops.
  `OnshapeClient(auto_retry=True)` waits out 429s automatically (honouring
  Retry-After; never retries the 402 annual-quota error) — see
  `references/api-efficiency.md`.
- If a call 404s, reconcile `API_VERSION` in `scripts/onshape_api.py` with the
  Glassworks explorer (https://cad.onshape.com/glassworks/explorer/).

## Maintaining this skill

### Learn from your mistakes (update skill memory)

`references/lessons-learned.md` is this skill's persistent memory. **Whenever you
hit and resolve a mistake — a 4xx/5xx, a wrong payload shape, a FeatureScript
error, a bad assumption about the data model, an export that needed special
handling — you MUST record it there so neither you nor any future session repeats
it.** Treat a debugging session that produced a fix but no logged lesson as
unfinished work.

How to log it:
- Append a numbered entry in the existing **symptom → cause → fix** format. Be
  specific: include the exact error text, the call that triggered it, and the
  precise correction.
- If the fix belongs in code (e.g. a client helper sent the wrong default),
  patch `scripts/onshape_api.py` too and reference it in the lesson.
- If a lesson is now wrong or superseded, correct it rather than leaving stale
  guidance.

These updates only help others once pushed — so they fall under the commit-and-
push rule below.

### Commit and push every change

This skill is a git repo (https://github.com/SalvatoreMastrangelo/onshape).
**Whenever you change any of its own files — `SKILL.md`, `README.md`, any
`references/*.md` (including a new lessons-learned entry), or any helper/utility
script under `scripts/` — you MUST commit and push that change.** A skill
improvement that lives only on this machine is lost to every other session and
user.

After editing skill files:

```bash
cd ~/.claude/skills/onshape   # the skill's repo root
git add -A
git commit -m "<what changed and why>"
git push
```

Notes:
- This applies only to edits to the skill's own files, not to user CAD work or
  outputs produced in their project.
- Keep the commit message specific (e.g. "lessons-learned: fix chamfer enum").
- If the push fails (no remote/auth), tell the user and leave the commit staged
  rather than silently dropping it.
