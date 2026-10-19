# FilmEditor audit log

A dated record of what changed, why, who reviewed it, and what was actually verified. It
is the shared reference for everyone working on the repo (George, Joel, and AI agents).

Each entry separates **verified** results from claims that are **not verified**. Raw
evidence (logs, acceptance JSON, machine measurements, chat transcripts) stays private on
the owner's Mac in the git-ignored `reports/` folder. Repository rules forbid committing
it, because it contains machine paths, private media details and agent state. Ask George
if you need a specific record; this log names the record type for each entry.

Conventions:
- Dates are 2026.
- "Fixture" means a scripted fake, not a live service or the native app.
- Commit hashes refer to `github.com/georgieee03/filmeditor`.

> **Branch note:** this copy is on `george/filmeditor-update`, the version before ArtCraft. The fal.ai, Moments, Clip FX and theme files mentioned here exist only on `artcraft-integrated`.

## Branch map (as of Oct 19)

| Branch | Head | Contents |
| --- | --- | --- |
| `main` | `f0ad486` | Native editor rebuild through beat editing and project delivery (Oct 11). |
| `george/filmeditor-update` | `f7ab89d` + docs | Adds the maintenance workflow, named chats, and Claude as the embedded chat. This is the version before ArtCraft. |
| `artcraft-integrated` | `d20204e` + docs | Adds fal.ai key-moment analysis, Clip FX, the ArtCraft-style theme, and single-app installs on top of the branch above. |

---

## Sep 23 — Kdenlive assessment (superseded)

- The project began by assessing KDE Kdenlive as a Premiere replacement.
- The owner then had every Kdenlive artefact removed. Nothing from Kdenlive remains in this
  repository. The old workspace folder name "Kden" survives only as a legacy alias on the
  owner's Mac.

## Oct 1–2 — First Codex-driven Mac build

- An earlier packaged build was set up as a Mac app driven by an AI agent (Codex at the time).
- Added: a project picker (create, open, delete), media and reference deletion, and ordinal
  references ("first video", "second video").
- **Verified:** 67 unit tests passed at the time.

## Oct 8–11 — Native Premiere-style rebuild (`main`, `f0ad486`)

**Architecture:**
- AppKit + WKWebView shell (`native/`), loading the UI from `filmapp://app`.
- Python backend over stdio JSON IPC (`film/`).
- MLT/FFmpeg through a pinned, patched Shotcut MCP adapter (`patches/`; the dependency is in the
  ignored `.deps/`).
- HyperFrames for motion scenes.
- Apple Vision for reframing.
- A private Unix-socket MCP for external agents.

**Features:**
- dark multitrack UI, drag-to-timeline, Photos import (picker and drag);
- stream-index playback fix;
- stabilization (FFmpeg deshake), auto-reframe from landscape to portrait (Vision), audio
  cleanup;
- Openverse music search (CC0/PD/CC BY);
- automatic media detection;
- BPM/beat cut planning, reference-video analysis, audio extraction;
- token meter, desktop↔in-app chat round-trip, per-project export folders.

**Verified:**
- 256 unit tests.
- Native validation of beat planning, reference analysis, audio extraction, token metering,
  chat round-trip and video-only delivery folders.

Details: `docs/VALIDATION.md`, `docs/CONTEXT_HANDOFF.md`.

**Not established:** Premiere parity, realtime GPU effects, broad HDR/Log handling,
long-film reliability, notarization.

## Oct 11 — Workspace cleanup and maintenance workflow

- **Cleanup.** A dedicated cleanup role removed verified duplicate app builds, a previous app
  backup, Python caches and small obsolete temporary files.
  - Exact duplicate build removed: 184,268,778 logical bytes.
  - A reviewed seven-day cache plan selected 0 files.
  - The workspace moved to a canonical folder, with the repo in `source/`. Git state, the
    venv and MCP paths were relocated, and file inodes and SHA-256 hashes were preserved.
- **Maintenance workflow.**
  - Added `maintenance/` (AGENTS, WORKFLOW, HANDOFF), the lead / Astra reviewer / Luna support
    roles, `scripts/maintenance.py` (conservative, allowlisted cache plans) and named embedded
    chats (`film/chats.py`, `web/chats.*`).
  - **Verified:** 288 tests, no skips. 20 native chat-management checks. All 33 bundled files
    matched source.
  - **Verified:** a reviewer independently checked 86 protected media and timeline files
    (195,151,560 bytes) with zero mismatches.
- **Performance audit (read-only snapshot, 8 GB M1):**
  - Backend idle footprint is about 48 MiB RSS across the main and Python processes.
    Warm local RPC median: `/api/library` 0.3 ms, `/api/state` 0.6 ms.
  - Proxies are 720p H.264/AAC; exports use originals.
  - `heavy_jobs` = 1, HyperFrames workers = 1, single-threaded FFmpeg.
  - The UI polls state every 4 s, chat every 900 ms, and renders every 10 s (1.5 s while
    active). `Editor.renders()` loads the global render history before filtering, so its cost
    can grow with history.
  - Project caches have no general eviction routine.
  - **Not measured:** export throughput and long-film rendering.
- **Preservation rule.** An owner-approved original edit project, a beat-workflow verification
  project, camera originals, exports and the private evidence in `reports/` must never be
  deleted or overwritten. They live on the owner's Mac, not in git.

## Oct 16 — Claude becomes the embedded chat (`f7ab89d`)

- `film/claude.py` drives the installed Claude Code CLI (stream-json, pinned `filmeditor` MCP
  server). The chat lifecycle moved to `film/assistant.py`.
- Codex remains selectable with `FILM_AI_PROVIDER=codex`.
- Full access means `bypassPermissions`; the owner explicitly asked for no approval prompts.
- `CLAUDE.md` files and the project agents in `.claude/agents/` (astra-reviewer, luna-support,
  cleanup-crew) map the maintenance roles to Claude Code.
- **Verified:**
  - 303 tests.
  - The app was rebuilt and installed with a valid signature.
  - One live, read-only Claude turn ran in the installed app on a disposable synthetic project.
- **Not verified:** a live Claude editing or rendering workflow.

## Oct 16–17 — ArtCraft study and key-moment analysis (`artcraft-integrated`)

**Request.** Install ArtCraft 0.41.0, reverse-engineer it with REA, and bring its features into
FilmEditor while keeping Claude as the chat. Mid-task the owner ruled out AI-generated images
and video. fal.ai is to be used **only to analyze frames** from timeline clips for key moments.

**Reverse-engineering findings:**
- ArtCraft is a notarized Tauri/Rust app (Developer ID: Learning Machines LLC). Its source is
  public under Apache-2.0 (`storytold/artcraft`).
- The embedded React frontend was extracted from the binary and analyzed with REA; the
  semantic graph was truncated at its size limits.
- Its router sends generation to fal (user API key), ArtCraft's own cloud, and consumer web
  sessions for Grok, Sora, Midjourney and WorldLabs. The web-session paths emulate those
  sites' anti-bot checks; **none of that was ported**.
- fal queue protocol, as used by ArtCraft and documented by fal:
  - `POST https://queue.fal.run/{endpoint}` with `Authorization: Key …`;
  - status polling (`IN_QUEUE`, `IN_PROGRESS`, `COMPLETED`);
  - ArtCraft rejects status URLs whose host is not `queue.fal.run`.
- For analysis, fal documents `openrouter/router/vision`.

**Owner decisions:**
- Store the owner's own fal.ai key in the macOS login Keychain. This is the only exception to
  the no-API-key rule, recorded in `AGENTS.md`.
- Scope: frame analysis, frame extraction and timeline upgrades. No generation, and no
  background removal.

**Implemented:**
- `film/fal.py`:
  - fixed host, URLs built from a UUID-validated request id, no redirects, 2 MiB response cap;
  - `X-Fal-Store-IO: 0`, web search and reasoning off;
  - daily spend limit (default $1, $0.05 held per request) with spend bookkeeping locked
    across processes;
  - the key is set only through the trusted native `falKey` operation, never over MCP.
- `film/moments.py` and the ✦ Moments panel:
  - one ffmpeg pass per clip that keeps the first frame of each interval, labelled with its
    own decoded timestamp;
  - optional analysis against an edit brief;
  - moments become markers, non-ripple trims, or a new Selects sequence;
  - MCP tools `film_moments_*` and `film_fal_status`;
  - resuming after a restart only collects requests already sent.
- `web/clipfx.*`: inspector keyframes with linear/hold/smooth easing, rectangle and ellipse
  masks with feather, blend modes (`qtblend_mode`), blur, and cinematic bars. All of these use
  existing engine operations.

**Reviews:** an Astra-role reviewer (general-purpose Opus at xhigh, because the project agent
was not registered in that session) reviewed the work three times.
1. **Plan review: revise.** Issues found:
   - the key could be set over MCP;
   - status-URL matching was wrong;
   - there was no spend cap;
   - the mask semantics were wrong.
2. **Execution review: revise.** Issues found:
   - "non-ripple" trims rippled, because the engine only honours `ripple:false` for
     edge+delta trims;
   - frame labels were early by half the sample gap;
   - time-remapped clips were not skipped;
   - quitting discarded paid results;
   - several smaller issues.
3. **Re-verification: proceed.** Two remaining low issues (metadata-spoofed `showinfo` parsing
   and an interrupt during the slot wait) were then fixed.

**Verified:**
- 329 tests OK.
- Frame labels checked against frame content in synthetic video.
- Clip FX engine acceptance 102/102 (`tests/real_clipfx_acceptance.py`).
- 27 headless-Chromium UI checks (that one-off script is not in the repo).
- App rebuilt and installed: signature valid, bundled files identical to source.

**Not verified:**
- Any live fal.ai request (needs the owner's key); all fal results are fixtures.
- The panels in the native app.
- The rendered look of masks, bars and blend modes.

Details: `docs/FAL_MOMENTS.md`, `docs/CLIP_FX.md`,
`maintenance/plans/2026-10-16-fal-moments-plan.md` (all on `artcraft-integrated`).

## Oct 19 — One installed app, ArtCraft-style UI, publishing

- **One installed app.**
  - Spotlight showed several FilmEditor apps: rollback copies, the build output, and copies in
    `build/`. The owner asked for exactly one.
  - Every extra copy was moved to the Trash (recoverable) and unregistered from LaunchServices.
  - `build_mac_app.py --install` now moves the app it replaces to the Trash and removes the
    build output; `--keep-build` keeps the build output.
  - **Verified:** Spotlight and LaunchServices list only `~/Applications/FilmEditor.app`.
- **UI theme.** `web/theme.css` was matched to ArtCraft's shipped design.
  - Tokens were measured from its UI rendered in a browser, with analytics stripped and the
    Tauri bridge stubbed: `#121212` background, `#171717` panels, `#272727` lines, `#2d81ff`
    primary, Source Sans 3/Outfit (system fallbacks).
  - Restyling only.
  - **Verified:** reviewed in browser dev mode on a synthetic project.
  - **Not verified:** a review in the native app.
- **Publishing.**
  - `SOURCE_MANIFEST.json` was regenerated from the git-tracked files, and
    `scripts/publish.py --dry-run` validates it.
  - Pushed `artcraft-integrated` and `george/filmeditor-update`.
  - Added this log and `docs/COLLABORATOR_GUIDE.md` to both branches.

## Open items

1. A live fal.ai moment analysis with the owner's key, and native-app acceptance of the Moments,
   Clip FX and theme changes.
2. A live Claude editing or rendering workflow in the native app.
3. Retiring the legacy "Kden" alias on the owner's Mac, only after nothing depends on it.
4. `tests/browser_smoke.py` already failed before these changes: its fixture engine lacks
   tools such as `list_mlt_services`.
5. The Clip FX engine limit: extending a trimmed clip leaves its animation range at the old
   length until it is re-animated.
6. Bundling the Outfit and Source Sans 3 font files (both OFL-licensed) for an exact ArtCraft
   match.
