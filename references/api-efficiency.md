# Onshape API efficiency — fewer requests, same CAD accuracy

Distilled from a real build that stalled on `429`s (brake disc/pad/caliper).
Read this *before* a build that will add many features — plan the call budget up
front. See `lessons-learned.md` #13 for the incident.

## The limits that actually bite
- **Per-endpoint throttle → HTTP 429.** Windows/thresholds differ per endpoint
  and are undocumented. **`POST .../featurescript` (FS eval) is the strict one.**
  `POST/GET /features`, `DELETE`, `shadedviews` renders, and assembly inserts are
  NOT the bottleneck — don't waste effort "optimizing" those away.
- **Annual call quota → HTTP 402** (not retryable): ~2,500/user/yr Free·Std·EDU,
  5,000 Professional, 10,000/Full-User Enterprise. Every wasted FS eval is burned
  from this yearly budget permanently — so this matters even when you're not 429'd.
- **Headers:** successful responses carry `X-Rate-Limit-Remaining` (slow down as
  it nears 0); a `429` carries **`Retry-After`** (seconds to wait — real values
  are large, e.g. 450 = 7.5 min). **Re-hitting the endpoint resets the clock**,
  so honour `Retry-After` instead of polling.
- **Exempt (free):** FeatureScript that lives *inside the model* (a custom feature
  in a Feature Studio runs server-side, doesn't count) — only the REST `/featurescript`
  *eval* endpoint counts. Also App-Store apps and webhooks.
- Sources: https://onshape-public.github.io/docs/auth/limits/ ·
  https://onshape-public.github.io/docs/api-adv/errors/ ·
  https://www.cadsharp.com/blog/onshape-api-rate-limits/

## The two wins (cut FS-endpoint calls ~4–5×)
1. **One end-of-build FS "report", not per-feature evals.** A single FS function
   returns body count + per-body volumes + bbox in one call. Per-feature regen
   status is FREE from the `featureStates` map in the single `GET /features`
   response — read that for OK/WARNING/ERROR; never FS-eval per step. (Catches the
   boolean-merge / empty-region failures of lessons #4/#6/#8 at the end instead.)
2. **One batched edge-selection FS call returning `{name:[edgeIds]}`,** not one
   eval per chamfer/fillet. Do all edge selecting up front in a single function,
   then POST each chamfer (chamfer POSTs are cheap, not FS). Split into 2 only if
   a chamfer must exist before the next selection.

```javascript
// ONE call: report + all edge groups
function(context is Context, queries){
  var s = qBodyType(qEverything(EntityType.BODY), BodyType.SOLID);
  var bodies = evaluateQuery(context, s);
  var vols = []; for (var b in bodies){ vols = append(vols, evVolume(context,{"entities":b})/1e-9); }
  var bx = evBox3d(context, {"topology": s});
  var circ = qGeometry(qOwnedByBody(s, EntityType.EDGE), GeometryType.CIRCLE);
  var grp = { "boreMouth":[], "rim":[] };
  for (var e in evaluateQuery(context, circ)){
    var d = evCurveDefinition(context,{"edge":e}); var r=d.radius/millimeter; var z=abs(d.coordSystem.origin[2]/millimeter);
    if (r>12.5 && r<13.5 && z>39 && z<41) grp.boreMouth = append(grp.boreMouth, transientQueriesToStrings(e));
    else if (r>163 && r<167) grp.rim = append(grp.rim, transientQueriesToStrings(e));
  }
  return { "count":size(bodies), "vols":vols, "zmin":bx.minCorner[2]/millimeter, "zmax":bx.maxCorner[2]/millimeter, "grp":grp };
}
```

## Other rules
- **Feature creation cannot be batched** — `POST .../features` takes exactly one
  feature (`BTFeatureDefinitionCall-1406`, no array). That's fine, it's not the
  limited endpoint. For bulk *edits* of existing features there IS an array
  endpoint: `POST .../features/updates` (`BTUpdateFeaturesCall-1748`).
- **Compute geometry in Python when you can** — all dimensions are analytic
  (`annular vol = pi*(ro^2-ri^2)*t`, `sector = (ro^2-ri^2)*theta*h`, holes
  `-pi*r^2*depth*n`). Body *count* is the one thing Python can't predict if a
  boolean might merge — so if you keep one FS call, make it the count+vols report.
- **Backoff:** on 429 sleep exactly `Retry-After` (+jitter); exp-backoff if the
  header is absent; **never retry 402** — surface it. The client now exposes
  `OnshapeError.status_code` / `.retry_after` for this.
- **Renders:** one isometric by default; add a view only when the first hides
  the feature you need to confirm.

## Target budget per part-studio build
~1–2 FS evals total (one batched edge call + one report), N cheap feature POSTs,
one GET `/features`, one render. Old per-feature pattern was ~6–14 FS evals — that
is what trips the limit.
