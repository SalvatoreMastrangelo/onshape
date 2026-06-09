# Onshape Skill for Claude Code

A [Claude Code](https://claude.com/claude-code) **skill** that lets Claude drive
[Onshape](https://www.onshape.com) programmatically through its REST API: create
and modify Part Studios and features (bodies), build assemblies, read and edit
existing documents, and export geometry (STL/STEP).

It ships a minimal, dependency-light Python client (`scripts/onshape_api.py`)
plus reference docs that capture the API quirks that actually bite in practice
(signing, payload schemas, rate limits, export redirects). It also ships
`feature_builders.py` for authoring geometry in code — parametric
sketch/extrude/chamfer/fillet builders with a `PartStudio` handle.

## How it works

The skill is just a folder Claude Code loads at session start. When you ask
Claude to do something CAD-related — or invoke it explicitly with
`/onshape <task>` — Claude reads `SKILL.md`, follows the operating procedure
there, and calls the Python client to talk to Onshape on your behalf.

## Requirements

- [Claude Code](https://docs.claude.com/en/docs/claude-code) installed
- Python 3.8+
- The `requests` Python package (the only third-party dependency)
- An Onshape account with API access

## Setup

### 1. Install the skill

Clone this repo into your Claude Code skills directory so Claude discovers it:

```bash
git clone https://github.com/SalvatoreMastrangelo/onshape.git ~/.claude/skills/onshape
```

> Use `~/.claude/skills/<name>` for a **personal** skill (available in every
> project) or `<repo>/.claude/skills/<name>` to scope it to a single project.

### 2. Install the Python dependency

```bash
pip install requests
```

### 3. Get Onshape API keys

1. Go to the [Onshape Developer Portal](https://dev-portal.onshape.com) → **API keys**.
2. Create a key pair and grant it the scopes you need (Read/Write application data).
3. Copy the **access key** and **secret key** — the secret is shown only once.

### 4. Export your credentials

The client reads keys from environment variables (never store them in files):

```bash
export ONSHAPE_ACCESS_KEY="your-access-key"
export ONSHAPE_SECRET_KEY="your-secret-key"
```

Add these to your shell profile (`~/.bashrc`, `~/.zshrc`, …) to persist them.

### 5. Verify the setup

Run the built-in smoke test — it lists the first few documents you can see:

```bash
python3 ~/.claude/skills/onshape/scripts/onshape_api.py
```

If you see document IDs and names printed, you're ready. A `401` means the keys
are wrong or not exported; a `404` usually means the API version needs a bump
(see Troubleshooting).

## Usage

Inside a Claude Code session, just describe what you want. The skill triggers
automatically whenever you mention Onshape, paste a `cad.onshape.com` URL, or ask
to build/modify/export CAD. You can also invoke it explicitly:

```
/onshape add a 50x20x5mm plate to https://cad.onshape.com/documents/<did>/w/<wid>/e/<eid>
```

Examples of things to ask for:

- "Create a new Onshape document with a 100×40×10 mm bracket."
- "Read the features in `<doc url>` and increase the fillet radius to 3 mm."
- "Assemble these two parts and mate them coaxially."
- "Export part `<eid>` from `<doc url>` as an STL in millimeters."

Claude will plan the operations, confirm anything destructive (writes hit the
**live** workspace), execute via the Python client, then verify and hand back the
document URL.

### Using the client directly

`scripts/onshape_api.py` is a standalone module — you can import it in your own
scripts without Claude:

```python
from onshape_api import OnshapeClient

c = OnshapeClient()                       # reads keys from env vars
doc = c.create_document("My Part")
did, wid = doc["id"], doc["defaultWorkspace"]["id"]
ps = c.create_part_studio(did, wid, "Part Studio 1")
```

Or author geometry in code with `feature_builders` (everything in meters):

```python
from feature_builders import PartStudio, sketch, circle, extrude

ps = PartStudio(c, did, wid, eid)         # a Part Studio handle
sk = ps.add(sketch("Sketch 1", circle("c1", 0, 0, 0.02)))   # r = 20 mm
ps.add(extrude("Extrude 1", sk, 0.005))                     # 5 mm thick
```

## Repository structure

```
onshape/
├── SKILL.md                              # the skill: operating procedure + data model
├── README.md                             # this file
├── scripts/
│   ├── onshape_api.py                    # HMAC-signed REST client + convenience methods
│   └── feature_builders.py               # parametric sketch/feature builders + PartStudio handle
└── references/
    ├── endpoints-and-payloads.md         # endpoint map and feature-payload shapes
    ├── lessons-learned.md                # verified fixes for the common 400s/401s
    └── api-efficiency.md                 # rate-limit / batching / back-off guidance
```

## Troubleshooting

| Symptom | Likely cause / fix |
| --- | --- |
| `401 Unauthorized` | Keys missing or wrong. Confirm `ONSHAPE_ACCESS_KEY` / `ONSHAPE_SECRET_KEY` are exported. On non-English systems, the Date header must be RFC-1123 in English — the client already handles this. |
| `404 Not Found` | The path API version may be stale. Reconcile `API_VERSION` in `scripts/onshape_api.py` against the [Glassworks explorer](https://cad.onshape.com/glassworks/explorer/). |
| `429 Too Many Requests` | Rate limited. Batch reads and back off — see `references/api-efficiency.md`. |
| `400` on a feature/FeatureScript call | Payload schema quirk. See `references/lessons-learned.md` (e.g. FeatureScript `queries` must be a map, not a list). |

## Security notes

- API keys are **secrets**. Keep them in environment variables; never commit them.
- The API writes to the **live** workspace. For destructive or bulk edits, create
  a version (restore point) or work in a copy first.

## License

Provided as-is for use with Claude Code. See repository for details.
