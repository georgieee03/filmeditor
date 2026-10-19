# Plan: fal.ai key-moment analysis and timeline upgrades (2026-10-16)

## Owner request

1. Install ArtCraft 0.41.0 (done: `~/artcraft/ArtCraft.app`, notarized Developer ID, Learning
   Machines LLC) and reverse-engineer it with REA.
2. Keep Claude as the embedded chat.
3. **Revised mid-task:** no AI-generated images or video. Use fal.ai, as ArtCraft does, but
   only to *analyze* frames extracted from clips on the timeline and find each clip's key
   moments for the edit the user describes.
4. From ArtCraft's feature list, also chosen: frame extraction, plus timeline upgrades in the
   style of its OpenCut editor.

The owner chose fal.ai and authorized storing their own fal key in the macOS Keychain. This
amends the "no paid API keys" rule for this one provider, for analysis only.

## Reverse-engineering findings

Sources: REA `analyze_javascript_application` of the extracted frontend (Evidence
`ev_5b43df96…`; semantic graph truncated), Mach-O strings, and the public Apache-2.0 source at
github.com/storytold/artcraft.

- **What ArtCraft is:** a Tauri/Rust app with a React frontend. Generation goes through
  `artcraft_router`, whose providers are fal (user API key), ArtCraft cloud, and several
  consumer web sessions (Grok, Sora, Midjourney, WorldLabs, Kinovi). The web-session providers
  scrape those sites and emulate their anti-bot checks (OpenAI Sentinel, x-statsig). None of
  that is ported.
- **fal client** (`crates/api_clients/fal_client`):
  - `POST https://queue.fal.run/{endpoint}` with `Authorization: Key <key>` returns
    `request_id`, `status_url` and `response_url`.
  - It polls `status_url` for `IN_QUEUE`, `IN_PROGRESS` and `COMPLETED`.
  - It rejects any status URL whose host is not `queue.fal.run`.
  - It runs in polling-only mode, with no webhook.
- **ArtCraft uses fal only for generation.** fal's current docs list `openrouter/router/vision`
  as the analysis endpoint. It takes `prompt`, `model`, `image_urls` (data URIs allowed),
  `system_prompt`, `temperature`, `max_tokens` and `reasoning`, and returns `output` text plus
  `usage.cost`.
  - `fal-ai/any-llm/vision` is deprecated.
  - `fal-ai/video-understanding` needs a public `video_url`, so it is not used.
  - Source pages: fal.ai/docs/model-apis/model-endpoints/queue,
    fal.ai/models/openrouter/router/vision/api,
    fal.ai/docs/documentation/model-apis/media-expiration.

## Design

### A. `film/fal.py`: fal queue client, analysis only

- **Key storage.** The key is kept in the login Keychain under service `FilmEditor fal.ai`,
  account `api_key`.
  - It is written with `security -i`, with the command on stdin, so the key never appears in
    argv. It is read with `security find-generic-password -w`.
  - The key is never returned to the UI, logs, MCP results or `project.json`.
  - `FILM_FAL_KEY` overrides the Keychain, for fixtures and tests only.
- **Network rules.** It reuses `music._https_address` and `_PinnedHTTPS`: HTTPS on port 443
  only, global IPs, pinned connections, TLS SNI, deadlines and cancellation.
  - The host allowlist is exactly `queue.fal.run`.
  - Redirects are refused.
  - Status and response URLs must be on `queue.fal.run` and match the submitted endpoint and
    request ID.
  - Response bodies are capped at 2 MiB.
- **Endpoint.** Requests go only to the fixed endpoint `openrouter/router/vision`. The model is
  chosen from a curated allowlist (default `google/gemini-2.5-flash`).
- **Privacy.**
  - Every request sends `X-Fal-Store-IO: 0`, so fal does not keep it in dashboard history.
  - Frames travel as inline JPEG data URIs, never through fal CDN uploads, which are public by
    default.
  - The UI says clearly that frames are sent to fal.ai and the selected model provider.
- **Job lifecycle.**
  - Submit, poll every 2 s up to a 5-minute deadline, then fetch the result.
  - Cancel issues `PUT cancel_url`.
  - Jobs persist in `.film/fal/jobs.json` so polling resumes after a restart.
  - A per-workspace semaphore allows at most 2 in-flight analyses.
  - `usage.cost` is recorded per job and shown in the UI.

### B. `film/moments.py`: key-moment analysis

- **Input:** the active sequence's clips (all video clips, or selected `item_ref`s), a free-text
  edit brief, a frame budget (default 24 per clip, maximum 48), and the model.
- **Frame selection** (local, under `heavy()`):
  - Take each clip's source range `in..out` from the inspected timeline.
  - Sample uniformly, then add scene-change candidates from `reference.measure_transitions`.
  - Each frame is a 512 px JPEG kept in `cache/moments/<job>/`, labelled
    `clip#, source seconds, timeline frame`.
- **Batching:** one fal request per clip, with at most 16 images per request. A clip with more
  frames than that is split into chunks, and the results are merged.
- **Prompt:**
  - The system prompt asks for strict JSON:
    `{"moments":[{"start":s,"end":s,"score":0-1,"label":"…","reason":"…"}]}`, using only
    the labelled timestamps.
  - The user's brief is passed as data.
  - Footage text and model output are treated as untrusted. Output is parsed defensively: JSON
    is extracted from the text and validated, times are clamped to the clip's source range, and
    the result is capped at 12 moments per clip.
- **Results** are written to `.film/moments/<job>.json` together with the brief, model, frame
  list, raw model text, cost and timeline revision.
- **Edit actions** are all ordinary revision-checked edits:
  - "Add markers" uses `add_marker`.
  - "Trim clip to moment" uses `trim_item`.
  - "Build selects sequence" creates a new sequence with `add_clip` and in/out per chosen
    moment. It never alters the source sequence.
- **Fallback:** "Extract frames only" runs the local pipeline with no network and shows a
  contact sheet, so Claude can view the frames itself through `film_view_image`.

### C. MCP tools (Claude can drive all of this)

| Tool | Type |
| --- | --- |
| `film_moments_extract` | local, read-only |
| `film_moments_analyze` | open-world, costs money, needs a configured key |
| `film_moments_status` | read |
| `film_moments_cancel` | |
| `film_fal_status` | read: reports whether a key is configured, never the key itself |

There is no MCP tool to set the key; it is set only in the UI. `instructions.py` gets a short
section: analyze only when the user asks for moment or AI analysis, report cost, and verify the
returned moments by viewing the frames before cutting.

### D. UI: `web/moments.js` and `web/moments.css`

- A toolbar button opens the Moments dialog. It contains:
  - a fal key field (password input, save and clear, configured yes/no);
  - the brief textarea, clip scope, frame budget and model;
  - a privacy and cost note;
  - the job list with status and cancel;
  - per-clip results with thumbnails, score and reason.
- Actions per moment: jump to it, add a marker, trim the clip, add it to a selects sequence.
- New routes go through the existing `/api/call` path. New static files are added to the
  `server.py` allowlist and `index.html`.

### E. Timeline upgrades: `web/clipfx.js`, existing engine operations only

All of these use `add_filter`, `update_filter`, `remove_filter`, `animate_clip`, `split_item`
and `remove_item` with services verified in the installed MLT (`melt -query`).

- **Keyframe at playhead.**
  - It reads the clip's existing MCP-owned animation, inserts or replaces the point at the
    playhead, and re-applies it with `animate_clip`.
  - The easing choice offered is linear, hold or smooth, which is what the engine exposes.
  - A Luna task must first confirm that the snapshot exposes the existing keyframes; if it does
    not, the feature is limited to whole-clip ramps.
- **Shape mask.** `mask_start` with `filter=frei0r.alphaspot` (rectangle or ellipse, position,
  size, feather, invert), followed by `mask_apply`.
- **Blend mode.** The `qtblend_mode` filter (normal, multiply, screen, overlay, darken, lighten,
  and so on).
- **Blur.** `avfilter.gblur` with a sigma control.
- **Cinematic bars.** A rectangle mask with an aspect preset (2.39:1, 1.85:1) over the track
  below.
- **Split and delete.** Split at the playhead, then remove the left or right part, with ripple
  on or off.
- **Locked tracks.** All of the above go through `Editor.check_locks`.

### F. Docs and records

- `docs/FAL_MOMENTS.md` describes the implemented behavior and its limits. Model output gives
  candidate moments, not certainty, and fixture tests do not count as live fal acceptance.
- `AGENTS.md` and `instructions.py` get the fal analysis exception.
- `THIRD_PARTY_NOTICES.md` credits ArtCraft (Apache-2.0) as the reference for the fal queue
  protocol. No ArtCraft code is copied verbatim.
- The handoff entry is updated.

## Tests (stdlib unittest, fixtures)

- `tests/test_fal.py`:
  - Keychain set/get/clear with a patched `security` runner; the key is never in argv.
  - Submit, poll and result with a patched `_request`.
  - Host and URL mismatches are rejected; redirects are refused.
  - `X-Fal-Store-IO` is sent; cancel works; jobs resume after restart; size cap holds.
- `tests/test_moments.py`:
  - Frame selection covers the source range; scene candidates are merged.
  - JSON parsing handles fenced text, garbage and out-of-range times.
  - Marker, trim and selects edit ops are revision-checked.
  - MCP schema registration.
  - A local-only extract makes no network calls.
- `node --check` on the new JavaScript.
- The full suite runs.
- Live fal acceptance needs the owner's key and is recorded separately. It is not claimed from
  fixtures.

## Ownership (bounded support tasks)

| Owner | Files | Must not touch |
| --- | --- | --- |
| Luna-1 | `film/fal.py`, `tests/test_fal.py` | everything else |
| Luna-2 | `web/clipfx.js`, `web/clipfx.css` | any `film/*.py` |
| Lead | `film/moments.py`, `web/moments.*`, `film/core.py` registration, `film/desktop.py` and `film/server.py` routes and allowlist, `index.html`, `instructions.py`, docs, `AGENTS.md` | |

## Preservation

Nothing touches originals, the Massive project, Beat workflow verification, exports, reports or
`.deps`. Moment analysis writes only to `cache/moments` and `.film/moments`. Selects go into a
new sequence.

## Revision 1, after the Astra-role review (verdict: revise)

The reviewer ran as a general-purpose Opus `xhigh` agent with the astra-reviewer brief,
because the project subagent was not registered in this session. Accepted changes:

1. **The key is set only through the trusted native transport.** Set, clear and the spend limit
   go through native action `falKey`: Swift `case "falKey"` → `Desktop.dispatch` operation
   `falKey`, which is `trusted`-only. These are never `ws.call` names, so MCP and socket clients
   cannot reach them.
2. **Key validation and honesty about the Keychain.**
   - The key must match `^[A-Za-z0-9_:.\-]{16,256}$` before it is written with
     `security -i ... -U`. Reads have a timeout.
   - `FILM_FAL_KEY` is honored only when `FILM_FAL_TEST=1`, and it is removed from the
     Claude/Codex/engine child environments.
   - Docs state that an item created with `/usr/bin/security` can be read by any process
     running as the user, including the full-access agent. Keeping the key out of MCP results
     prevents accidental disclosure; it is not a security boundary.
3. **URLs are built, never trusted.**
   - Status, result and cancel URLs are built from the fixed app id `openrouter/router` plus a
     UUID-validated `request_id`, following fal-js queue.ts.
   - Returned URLs are ignored and never persisted.
   - The result URL is tried first as `/requests/{id}`, with `/response` as a fallback.
4. **`fal.py` has its own small HTTPS client** for POST, GET and PUT. It reuses only
   `_https_address` and `_PinnedHTTPS`, follows no redirects, and accepts these statuses:
   200, 202, plus 400 and 404 on cancel. Tests patch `_PinnedHTTPS` and `getaddrinfo`, not
   the client.
5. **Spend controls.**
   - At most 8 clips × 16 frames per job, with one request per clip (no chunking).
   - A daily USD ceiling, settable only from the UI (default $1.00), is enforced before each
     submit. Spend is recorded from `usage.cost`.
   - A local cache keyed on the hashes of frames, brief, model and prompt version.
   - `enable_web_search`, `reasoning` and `temperature` are fixed at false, false and 0.2.
6. **Clip ranges come from the `Editor.snapshot` items** (`in_frame`, `out_frame`, `resource`,
   `item_ref`). Clips with a speed or timewarp change, generators and images are skipped with a
   stated reason. Frame times are converted using the sequence fps.
7. **One ffmpeg pass per clip**, with an evenly spaced `fps` filter, under `heavy()`, and a
   600 s cap on the analyzed source span. Scene-change sampling is dropped, because it rarely
   triggers inside a single-camera clip.
8. **Timeline effects corrected:**
   - A masked effect is `mask_start(filter=frei0r.alphaspot, filter.0..9)` → effect →
     `mask_apply`. A shape cutout is `mask_start` + `alphaspot` without `mask_apply`, and it is
     only visible over a lower track; the UI says so.
   - Blend mode is `qtblend_mode.mode`, using QPainter::CompositionMode integers (Qt docs). It
     only affects upper tracks with qtblend compositing.
   - Blur is `avfilter.gblur` `av.sigma`, static.
   - Cinematic bars are a masked `brightness` effect at level 0 outside a centered rectangle,
     so they show black on any track.
   - Keyframe at the playhead reads `transition.rect` and owned filters from the snapshot. It
     sends one `animate_clip` call with a single interpolation and every channel at every
     point, and it warns that "smooth" is approximate.
   - Split-and-delete is dropped because split and ripple delete already exist.
9. **Selects sequence** copies the source sequence's width, height and fps through
   `film_new_project`. The active sequence switches to the new selects sequence, and the UI and
   MCP result say so. Trim-to-moment is non-ripple (`ripple:false`).
10. **Static allowlists** in `film/server.py` and `native/FilmEditor.swift` are updated.
    README privacy and SECURITY.md are updated. Open-world schemas use a local helper rather
    than `core.schema()`.
11. **Privacy wording** names fal.ai, OpenRouter and the chosen model vendor. `X-Fal-Store-IO: 0`
    is described as opting out only of fal's request history. Retention by OpenRouter and the
    vendor is undocumented, and the UI says so.
12. **Job handling.**
    - Writes to `jobs.json` and `usage.json` are atomic under a lock.
    - The concurrency semaphore is module-global (2).
    - Polling stops on `ws.stopping`.
    - Cancel is best-effort, and an in-progress request may still be billed.
13. **Model output is untrusted.** `label` and `reason` are capped at 80 and 300 characters,
    control characters are stripped, and results carry `untrusted_model_output: true`. The UI
    renders with `textContent` only.

Ownership is unchanged except that `native/FilmEditor.swift` and `film/desktop.py` belong to the
lead. The `fal.py` interface is fixed before support work starts (see `film/fal.py` docstring).
Support task: `web/clipfx.js` and `web/clipfx.css` only.
