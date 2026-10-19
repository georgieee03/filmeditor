# Key moments with fal.ai (frame analysis only)

Added 2026-10-16. The owner asked to reverse-engineer ArtCraft 0.41.0 and reuse its fal.ai
integration. They chose not to generate images or video; fal.ai is used here only to analyze
frames sampled from clips already on the timeline.

## What ArtCraft does

Sources: the installed `~/artcraft/ArtCraft.app`; its embedded Tauri frontend, extracted and
analyzed with REA; Mach-O strings; and the public Apache-2.0 source at
https://github.com/storytold/artcraft.

- **Architecture.** ArtCraft is a Tauri/Rust app. Its `artcraft_router` sends image, video,
  3D and audio generation to several providers: fal (with a user API key), ArtCraft's own
  cloud, and consumer web sessions for Grok, Sora, Midjourney and WorldLabs. The web-session
  providers emulate those sites' anti-bot checks. FilmEditor adopts none of the generation or
  web-session paths.
- **ArtCraft's fal client.** `crates/api_clients/fal_client`:
  - submits with `POST https://queue.fal.run/{endpoint}` and header `Authorization: Key …`;
  - polls the status until it reads `IN_QUEUE`, `IN_PROGRESS` or `COMPLETED`, then fetches the
    result;
  - rejects status URLs whose host is not `queue.fal.run`.
- **fal's analysis endpoint.** ArtCraft calls fal only for generation. For analysis, fal
  documents `openrouter/router/vision`. It accepts `prompt`, `model`, `image_urls`,
  `system_prompt`, `temperature`, `max_tokens`, `reasoning` and `enable_web_search`, and
  returns `output` and `usage.cost`. Sources:
  - https://fal.ai/docs/model-apis/model-endpoints/queue
  - https://fal.ai/models/openrouter/router/vision/api

## What FilmEditor implements

### The ✦ Moments panel and MCP tools

| Tool | What it does |
| --- | --- |
| `film_moments_extract` | Runs locally and is free. For each video clip in the active sequence (up to 8 clips, or chosen `item_ref`s), it runs one ffmpeg pass that keeps the first decoded frame in each of 4–16 equal intervals of the clip's source range (at most 600 s), as 512 px JPEGs plus a contact sheet. Each frame is labelled with its own decoded timestamp (`showinfo` after `select`). |
| `film_moments_analyze` | Paid. For each clip, it sends one request to `openrouter/router/vision` containing that clip's frames (labelled with their source times) and the user's brief. It returns candidate moments: `start`, `end`, `score`, `label` and `reason`. |
| `film_moments_apply` | Turns chosen moments into edits: sequence markers; a non-ripple trim of a clip to one moment (sent as edge+delta trims, so later clips keep their positions and a gap may open); or a new **Selects** sequence. The Selects sequence copies the source sequence's size and frame rate and becomes the active sequence. Every edit is checked against the current timeline revision and respects locked tracks. |
| `film_moments_status` / `film_moments_cancel` | Report on or cancel a job. |
| `film_fal_status` | Shows whether a key is set and today's spend. |

### Skipped clips

These are listed with a reason and are not analyzed:
- clips whose resource is not an imported video asset (generators, stills, derived sources);
- speed-changed clips: constant `timewarp` sources, and chains carrying a `<link>` such as a time remap (read from the sequence XML, because the snapshot does not list links).

### Key and settings

- The key, the daily limit (default $1.00) and clearing the key are available only in the app.
  They go through the trusted native operation `falKey` and are never exposed as MCP tools.
- The key is stored in the login Keychain (`FilmEditor-fal.ai`) with `/usr/bin/security -i`,
  so it is passed on standard input and never on a command line.
- Any process running as the same user can read that Keychain item.

### Network

- Requests use pinned HTTPS to `queue.fal.run` only, and redirects are refused.
- Status, result and cancel URLs are built from the fixed app id and a request ID that must be
  a UUID.
- Responses are capped at 2 MiB, and each request has a 5-minute deadline.
- At most 2 requests run at once across the whole process.

### Privacy

- Frames are sent as inline JPEG data URIs.
- Each request sets `X-Fal-Store-IO: 0`, which opts out of fal's request history only.
- fal forwards the request through OpenRouter to the chosen model vendor, and their retention
  is not documented by fal.
- `enable_web_search` and `reasoning` are always false, and `temperature` is 0.2.

### Cost

- Before each new request, $0.05 is held against the daily limit. The limit is soft: a request can cost more than its hold, and concurrent requests can overshoot it slightly. Spend bookkeeping is locked across FilmEditor processes.
- The amount recorded is `usage.cost` when fal reports it. Otherwise the $0.05 reserve is recorded
  whenever fal may have run the request: it was submitted, or it was sent and no HTTP answer
  came back.
- A request that fal refused with an HTTP error, or that was never sent, is recorded as $0.
- Results are cached by frame hashes + brief + model, so re-running an identical analysis costs
  nothing.
- Cancelling is best effort: a request that has already started can still be billed.

### Untrusted output

- The model's JSON is pulled out of free text and checked.
- Times are clamped to the sampled range.
- Labels are capped at 80 characters and reasons at 300, with control characters removed.
- The UI renders text with `textContent`.
- Results are marked `untrusted_model_output`.

### Jobs

- Jobs are stored in `.film/moments/jobs.json`, and frames in `cache/moments/<job>/`.
- Quitting FilmEditor does not cancel submitted requests. On the next launch, opening Moments (or
  any moments tool) collects those results without paying again; resumed collection is allowed
  past the daily limit, because that cost was already incurred. Clips that had not been sent
  are marked "run it again"; nothing new is extracted or submitted without a fresh request.
- Tool results omit the raw model text, which stays in the job file.

## Limits and evidence

- Moments are model suggestions over a small sample of frames. A score is the model's
  judgement, not a calibrated confidence. Motion, audio and anything between samples are not
  seen. Check the frames before cutting.
- Sample labels are the decoded frames' own timestamps, verified against frame content in
  `tests/test_moments.py` (synthetic video whose brightness encodes the frame number).
- Model ids are passed through to OpenRouter. The list in the panel is a suggestion; fal
  documents no fixed catalogue for this endpoint.
- Tests `tests/test_fal.py` and `tests/test_moments.py` use a scripted fal server and a fake
  Keychain. The extraction test uses real ffmpeg on synthetic video.
- **No live fal.ai request has been made; it needs the owner's key. Native-app acceptance of
  the panel is not yet recorded.**
