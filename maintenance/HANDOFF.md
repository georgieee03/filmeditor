# FilmEditor maintenance continuation

## Mission and authority

Maintain and fix FilmEditor in `/Users/georgejobi/filmeditor/source`. The owner
requested this lead, Astra at Extra High for plan/execution/research/orchestration
review, Luna support agents, chat management, compute/storage/speed analysis and
a conservative cache-clearing system run through Cleanup Crew.

## Context sources

- **Rebuild Premiere-style editor** — `codex://threads/01a11e5b-5d74-72f2-b274-2f6cf1638600`.
  Read its latest four turns and repository `docs/CONTEXT_HANDOFF.md` before this
  setup; older details remain in that handoff and `docs/VALIDATION.md`.
- **Cleanup Crew** — `codex://threads/01a12d28-df15-7ec3-aefd-bd892c50391f`.
  Prior cleanup removed verified duplicate app builds, a previous app backup,
  Python caches and small obsolete temporary artifacts. Records are local under
  `reports/cleanup-20261011*.json`; do not repeat their already-completed work.
- **Add FilmEditor maintenance workflow** — `codex://threads/01a12d5a-0d11-7e61-9fa6-b0e88133255a`.
  Maintenance owner chat. The FilmEditor maintenance section was created;
  tools accepted chat moves, but sidebar membership readback must be verified.

## Established state

Setup baseline: clean repository `main`, HEAD
`f0ad48657b45b50102487fe55fff5f6f42478974`. Installed native FilmEditor uses
AppKit/WKWebView, stdio backend and private Unix MCP. MLT/FFmpeg handle picture
editing/rendering; HyperFrames handles authored motion scenes. Codex inference
uses the existing ChatGPT-authenticated service.

Latest prior qualification reports 256 source tests and native validation of
beat planning, reference analysis, audio extraction, token metering, desktop ↔
embedded chat editing and videos-only delivery folders. These are prior recorded
results, not tests rerun by this setup. Read the newest validation record for
exact evidence. No Premiere parity, realtime GPU effects, broad HDR/Log or
long-film qualification is established.

Preserve **Massive — Codex original edit**, its entire project, exact final movie,
song and source media. Preserve **Beat workflow verification** and the current
feature/music acceptance reports. Private retention records identify exact paths;
do not infer dispensability from names or from a project's use for testing.
Keep heavy_jobs=1 and HyperFrames/engine workers=1 on this 8 GB M1.

## Review decisions

Astra approved the maintenance plan with explicit gates: native-library lock
held through media-cache revalidation and removal, exact leaf-file allowlists,
fail-closed reference scanning, stale/tampered-plan and symlink protection.
Preview movies and reference-analysis outputs remain protected. Embedded chat
management must serialize with turn start and ignore callbacks from retired
RPC generations; legacy conversation history must survive migration.

## Resume procedure

Read current Git state, this file, and the latest local report before making a
new claim about runtime or storage. For a new maintenance task, follow WORKFLOW.md:
plan → Astra review → bounded Luna tasks → integration/checks → Astra execution
review → exact Cleanup Crew assignment → verified handoff.

Setup implementation/measurement results will be appended below when verified.

## Workspace organization — 2026-10-11

Cleanup Crew moved the same physical workspace to `/Users/georgejobi/filmeditor`
and the repository to `source/`. The old `/Users/georgejobi/Kden` points to the
new root, and root `filmeditor` points to `source`, preserving existing chats,
MCP configuration and virtual-environment shebangs without duplicate data.
`.local/mac-env.sh` now uses canonical source paths. Git HEAD, branch, index and
working changes survived. Historical evidence remains unchanged.

The original MP3 moved unchanged, with inode and SHA-256 preserved, to
`/Users/georgejobi/Movies/FilmEditor/audio/Drake - Massive.mp3`; a source-tree
symlink retains its old path. Both protected project copies remain intact.
The media library, installed app and all existing evidence were preserved.

The reviewed seven-day cache plan selected zero files and reclaimed zero bytes.
Cleanup Crew removed the verified duplicate build app: 184,268,778 logical bytes
/ 199,684,096 summed allocated bytes. These counts are not an observed APFS
capacity change. Private records are in `reports/maintenance-20261011/`.

Latest owner instruction: use the canonical filmeditor workspace for all future
work and delete Kden **only after nothing still requires it**. Use explicit
canonical workdirs in tools now. Venv/MCP path references are being relocated;
existing Codex chats still record old cwd and must be retargeted through supported
controls before the Kden alias can be safely removed.

The owner updated the project. Live `list_projects` verified **filmeditor**,
primary folder `/Users/georgejobi/filmeditor/source`, and Git recognition.
Existing chat cwd migration remains separate. The latest live readback reports
Add FilmEditor maintenance workflow and Cleanup Crew at the canonical workspace
root. Rebuild Premiere-style editor, Extract and save to folder, and the
historical Set up and assess Kdenlive chat still record Kden. This is a recent-chat
listing, not a complete archived-history census. Built-in project moves did not
rewrite those older saved paths. The sidebar section also retains pending client
identities for the lead/Crew despite accepted moves; their actual project
membership reads null and needs reconciliation through supported controls.
The supported experimental settings API has no accessible existing-daemon
transport in this app session; do not launch a competing server or inject into
stdio. Preserve the Kden link until canonical cwd readback is verified for every
affected active and archived chat. No raw preference/session database edits.

## Verified maintenance build

The configured suite passed **288 tests, no skips** from the canonical checkout.
Installed native chat-management acceptance passed **20 checks**, reopen,
signature and unchanged shared timeline; fixture history, no model calls.
All 33 bundled app/Python/web files matched source. Astra independently verified
86 protected media/timeline files (195,151,560 bytes), zero mismatches, and the
unobstructed native screenshot. Normal FilmEditor reopened at the project library.
Detailed private overview: `reports/maintenance-20261011/OVERVIEW.md`.

Exact duplicate build removal was separately authorized by the maintenance lead
after installed-build verification, amending the read-only organization proposal;
it was not part of the zero-file cache plan. The previous app remains a rollback
backup while the owner tries the updated editor.

## Runtime references verified

Cleanup Crew relocated four venv shebangs and three activation scripts plus the
FilmEditor MCP command/args and canonical trust entries. Python, pip, Playwright
and shell activation checks passed; unrelated config values and permissions are
unchanged. Historical pyvenv creation metadata stays intact. Astra independently
checked all eight changed files and parsed configuration. Private record:
`reports/maintenance-20261011/runtime-relocation-result.json`.

## Sedona live observation — 2026-10-11

The owner requested read-only monitoring of an embedded-chat reel edit. Private
observations and the project-pinned native API helper are under ignored
`reports/maintenance/sedona-monitor/`. A five-minute heartbeat named
`monitor-sedona-reel-edit` watches only the current requested run and pauses on
completion or scope change. It must remain quiet on unchanged state and avoid
creative edits, extra model turns, renders, project switching or restarts.

At 18:11 MST the chat was actively inspecting scenes; no edit or render for this
request had completed. A stabilization attempt was rejected because source pixel
aspect metadata is unknown. The saved sequence remained horizontal. Prior
preview completions predate this requested edit and do not qualify the new reel.
Use fresh native busy/events and revision-consistent snapshots; the independent
desktop thread reader labeled the turn interrupted while the native editor was
working, so its status is insufficient for live diagnosis. Resume from the
private latest observation and notification record to avoid duplicate alerts.

## Claude conversion — 2026-10-16

The owner asked (in a Claude Code session) to convert the workspace for Claude and
make Claude the embedded chat instead of Codex. The GPT-6 Astra/Luna team was not used:
those models are unavailable in Claude Code, and this session did the work directly.

- `CLAUDE.md` at the workspace root and in `source/` import the shared `AGENTS.md` and map
  the Codex-only roles to project subagents in `source/.claude/agents/`
  (`astra-reviewer` Opus/xhigh read-only, `luna-support` Opus/max, `cleanup-crew`).
  Claude cannot message the Codex Cleanup Crew chat.
- Embedded chat: `film/claude.py` drives the installed Claude Code CLI over stream-json
  with the pinned FilmEditor MCP server. Chat lifecycle moved verbatim into
  `film/assistant.py`; `film/codex.py` keeps only its adapter and remains selectable with
  `FILM_AI_PROVIDER=codex`. Chats store Claude sessions in separate fields from Codex
  threads. UI routes and internal identifiers keep their `codex` names; visible text says Claude.
- Source suite: **303 tests passed** (`unittest discover`), all `web/*.js` pass
  `node --check`. Claude coverage is fixture-only (`tests/fixture_claude.py`).
- The owner signed in the bundled Claude Code CLI (`claude auth login`). Shells started from
  a Claude desktop session inherit `CLAUDE_CODE_SIMPLE` and related variables that hide the
  sign-in; `film/claude.py` now strips them from its child process.
- Rebuilt and installed `~/Applications/FilmEditor.app` (signature valid, bundle matches
  source). The install rotates the old app to `FilmEditor.previous.app`, so the earlier
  rollback copy was first preserved as `FilmEditor.previous-20261011.app`.
- Live native read-only Claude turn passed on a disposable synthetic project. It used
  film_status, film_assets and inspect_project (one failed call, then a successful retry),
  had no approvals or edits, and the backend stopped cleanly. Evidence:
  `reports/claude-live-20261016/`.
- Not done: a live Claude edit/render or AI edit workflow, commit/push, and regenerating
  `SOURCE_MANIFEST.json` for the new files before `scripts/publish.py`.

## ArtCraft study, fal.ai key moments and Clip FX — 2026-10-16/17

The owner installed ArtCraft 0.41.0 (`~/artcraft/ArtCraft.app`, notarized, Learning Machines
LLC) and asked for it to be reverse-engineered with REA and its features brought into
FilmEditor, keeping Claude as the chat. Mid-task the owner ruled out AI-generated images and
video. fal.ai is used **only to analyze frames** from timeline clips for key moments. The owner
chose and authorized their own fal.ai key in the login Keychain; AGENTS.md now records this as
the single API-key exception. Plan and review record:
`maintenance/plans/2026-10-16-fal-moments-plan.md`.

**Team substitution.** The `astra-reviewer`/`luna-support` project agents were not registered in
this session. Each role ran as a general-purpose Opus agent, given the role file's brief and its
pinned effort level. Astra reviewed twice (plan: revise; execution: revise); every finding was
fixed and then re-checked.

**Shipped (uncommitted).**
- `film/fal.py`: fal queue client.
  - Fixed host `queue.fal.run`, built URLs, no redirects.
  - `X-Fal-Store-IO: 0`; web search and reasoning off.
  - Daily spend limit with a $0.05 hold per request.
  - The key is set only through the trusted native `falKey` operation (Swift, `desktop.py`,
    `desktop.js`).
- `film/moments.py` and the ✦ Moments panel (`web/moments.*`), with MCP tools
  `film_moments_*` and `film_fal_status`.
- `web/clipfx.*`: inspector keyframes with easing, shape masks, blend mode, blur and cinematic
  bars.
- Docs: `docs/FAL_MOMENTS.md`, `docs/CLIP_FX.md`.
- README privacy, SECURITY.md, THIRD_PARTY_NOTICES (ArtCraft Apache-2.0, used as a reference
  only) and `instructions.py` updated.

**Verified.**
- Suite: 329 tests OK.
- `node --check` passes on all web JavaScript; `swiftc -typecheck` passes on the native sources.
- `tests/real_clipfx_acceptance.py`: 102/102 against a temporary engine project.
- Frame labels checked against frame content with synthetic video.
- All fal results are fixtures.

**Installed 2026-10-17.**
- At the owner's request, ran `scripts/build_mac_app.py --install`.
- Before installing, the existing rollback `FilmEditor.previous.app` (the Oct 11 17:03 build) was
  renamed to `FilmEditor.previous-20261016.app`, because the installer deletes that name. The
  Oct 16 app is now `FilmEditor.previous.app`, and `FilmEditor.previous-20261011.app` is unchanged.
- Installed bundle checks:
  - `codesign --verify --deep --strict` passes.
  - All 42 bundled `app.py`, `film/` and `web/` files are byte-identical to source.
  - The bundled Python loads the six new tools and strips `FILM_FAL_KEY`.
- The native binary was compiled from the current `FilmEditor.swift`, which typechecks with the
  `falKey` case. Swift inlines short literals, so `strings` cannot confirm that case.

**Not done.**
- No live fal request; it needs the owner's key.
- No native acceptance run of either panel in the installed app.
- Rendered look of masks, bars and blend modes not checked.
- No commit.
- `SOURCE_MANIFEST.json` not regenerated.

## One installed app and ArtCraft-style UI — 2026-10-19

**One installed app.** The owner wanted exactly one FilmEditor app on the Mac.
- Moved to the Trash with Finder (restorable until emptied) and unregistered from
  LaunchServices: the three rollback copies (`FilmEditor.previous*.app`), the `build/` copy, and
  the app this install replaced.
- `scripts/build_mac_app.py --install` now moves the app it replaces to the Trash and removes the
  build output; `--keep-build` keeps the build output.
- Dev-mode and acceptance-script defaults fall back to `~/Applications/FilmEditor.app` when there
  is no build copy.
- Spotlight and LaunchServices now list only `~/Applications/FilmEditor.app`.

**UI overhaul.** New `web/theme.css`, loaded last, matches ArtCraft 0.41.0's shipped design.
- Tokens were measured from its UI rendered in the in-app browser, with analytics stripped and
  the Tauri bridge stubbed: `#121212` background, `#171717` panels, `#272727` lines, `#2d81ff`
  primary, 8–16 px radii, Source Sans 3/Outfit with system fallbacks.
- Restyled: the pill workspace nav, rounded floating panels, segmented tabs, timeline clips and
  playhead, raised buttons, all dialogs including module dialogs, and the library cards.
- Restyling only; no logic changed. The theme was reviewed in browser dev mode on a synthetic
  project; it has not been viewed in the native app.

**Verification.**
- 329 tests OK; JavaScript and Swift checks pass; Clip FX engine acceptance 102/102.
- Rebuilt and installed the app: signature valid, 43 bundled files identical to source.
- `SOURCE_MANIFEST.json` regenerated from the git-tracked files; `publish.py --dry-run` validates
  164 files.
- Committed on branch `artcraft-integrated`; it includes the earlier Claude-conversion commit.
- No Astra review of the CSS-only theme was run.

## Child processes no longer inherit the native stdio pipe — 2026-11-23

**Bug.** On 2026-11-22, while editing "IRIS_Lab experiment", every `film_scene_render` made
the backend exit cleanly ("FilmEditor's backend exited (0)") about 1.4 s into HyperFrames'
compile step, and the render logged `render_cancelled_by_sigterm`. In native mode the backend's
stdin is the app's stdio IPC pipe (`film/desktop.py`). The HyperFrames Popen passed no `stdin`,
so the Node CLI inherited that pipe. The backend loop treats an empty `readline()` as EOF and
returns normally, which matches the exit code 0. Probable mechanism: the CLI read from the pipe
or changed its shared file flags (e.g. non-blocking). This is inferred, not traced. A manual
render with `</dev/null` worked.

**Fix (branch `fix/child-stdin-devnull`).** Every backend child launched with `subprocess` now
gets `stdin=subprocess.DEVNULL` or an explicit pipe:
- `core.py`: the HyperFrames render, its post-render ffprobe and ffmpeg decode checks, and
  `run_media` (used by editor, ingest previews, moments, music and reference ffmpeg calls).
- `enhance.py`: `_process`.
- `claude.py`: `claude auth status`.
- `fal.py`: Keychain `security` calls that pass no input. `security -i` still uses its input pipe.

Already safe: `rpc.py` `JsonlProcess` (Claude, Codex, Shotcut MCP bridge) uses `stdin=PIPE`.

**Tests.**
- `tests/test_mac.py` adds three tests:
  - The scene-render Popen receives `DEVNULL`.
  - A real `run_media` child sees empty stdin while a pending IPC line on the parent's fd 0
    stays unread.
  - An AST guard fails if any `subprocess` call in `film/` omits `stdin`/`input`.
- `test_fal.py`'s fake `run` now accepts `stdin` and checks that no-input calls get `DEVNULL`.
- All three new tests fail on the old code.
- The full suite passes: 332 tests OK.

**Not verified.**
- Native-app acceptance: no render was reproduced in the running app. The installed bundle
  still has the old code until the app is rebuilt and reinstalled.
- No Astra review.
- Not pushed.

## Local Whisper transcription — 2026-12-11

The owner asked to bring in https://github.com/openai/whisper, integrate it into the editor,
and check its VRAM requirements against this Mac. The work is uncommitted on branch
`fix/child-stdin-devnull`, on top of `fb55371`. Astra/Luna were not used; this session did the
work directly.

**Hardware.** Apple M1, 8 GB unified memory, 7-core GPU (Metal 4), macOS 26.7.3. There is no
separate VRAM: Whisper's "Required VRAM" figures come out of shared memory. The rule refuses any
model above 60% of physical memory, so tiny, base and small are allowed, and medium (~5 GB),
turbo (~6 GB) and large (~10 GB) are refused. Whisper on MPS fails with a float64 error in its
word-timestamp alignment, so it runs on CPU in fp32.

**Install.**
- Whisper is cloned at `86098128c0b4` into `.deps/whisper`.
- `.deps/whisper-venv` (955 MB) holds openai-whisper 20250625 and torch 2.15.0.
- tiny, base and small are downloaded to `~/Library/Application Support/FilmEditor/whisper-models`
  (705 MB).
- `scripts/setup_whisper.py` reproduces this.

**Shipped.**
- `film/transcribe.py`: jobs and the four `film_transcribe_*` MCP tools.
- `film/whisper_runner.py`: runs in the Whisper venv with `-I`.
- `core.py` registration and agent instructions.
- A Whisper row in *Edit tools → SRT captions* (`web/advanced.js`) that fills the SRT editor for
  review.
- The build passes `FILM_WHISPER_PYTHON`; PyTorch is not bundled.
- Docs: `docs/TRANSCRIPTION.md`, README, THIRD_PARTY_NOTICES.

**Verified.**
- 340 tests OK (8 new), with 1 skip, the opt-in live test.
- `node --check` passes on all web JavaScript.
- `FILM_TEST_WHISPER=1` live test: real Whisper tiny transcribed synthetic `say` speech through
  ffmpeg extraction and the backend job.
- Benchmarks on 59 s of speech: tiny 13 s / 0.9 GB, base 23 s / 1.2 GB, small 57 s / 2.3 GB.
- The caption UI renders in the retired browser host: model list correct, oversized models
  disabled.

**Found, not fixed.** The retired browser tests (`tests/browser_projects.py`,
`browser_smoke.py`) fail on unchanged code: `/api/editor` returns `'path'` with
`fixture_engine.py`.

**Installed 2026-12-11.**
- At the owner's request, ran `scripts/build_mac_app.py --install`. The replaced app went to the
  Trash.
- Signature is valid. All 45 bundled `app.py`, `film/` and `web/` files are byte-identical to
  source.
- `runtime.json` sets `FILM_WHISPER_PYTHON` to the source venv.
- The bundled Python loads the four tools, imports Whisper and allows tiny, base and small.

**Not done.**
- No native-app GUI run.
- No test on real camera dialogue.
- No commit.
- `SOURCE_MANIFEST.json` not regenerated.

**Real-media test, 2026-12-11.**
- The owner supplied 20 long screencasts with spoken dialogue: 9 h 9 min of video, 824,400 frames.
- FilmEditor's native backend (`film.desktop.Desktop`) ran headless, with the app closed, imported
  all 20 parts onto one sequence of a library test project, and Whisper base transcribed each part
  as a separate job. The run took 44 min, 12–13× real time, at about 1.8 GB peak, with free memory
  at or above 51%. Each part was saved as its own caption track.
- Fix found by this test: `MAX_SPAN` was raised from 30 to 60 minutes, because 7 parts were longer
  than 30 minutes. Rebuilt and reinstalled 2026-12-12 with the 60-minute limit: signature valid,
  45 bundled files byte-identical to source, bundled Python reports `MAX_SPAN` 3600 and allows
  tiny, base and small.
- Spot checks against burned-in captions matched; Whisper small was used to re-check unclear lines.

## Push to GitHub — 2026-12-14

The owner asked to review the workspace chats and push the updates, including Whisper, to a
branch. The Whisper work and the stdin fix (`fb55371`) were pushed together on
`whisper-transcription`, based on `artcraft-integrated`. `SOURCE_MANIFEST.json` was regenerated
from the tracked files. The real-media test details above were summarized without the private
source material because the repository is public.
