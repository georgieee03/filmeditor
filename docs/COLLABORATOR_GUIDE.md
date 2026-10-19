# Collaborator guide

Start here if you are joining FilmEditor (hello, Joel). Read `docs/AUDIT_LOG.md` for the
history and current state, then `AGENTS.md` for the binding rules.

> **Branch note:** this copy is on `george/filmeditor-update`, the version before ArtCraft. The fal.ai, Moments, Clip FX and theme files mentioned here exist only on `artcraft-integrated`.

## Which branch to use

| Branch | Use it for |
| --- | --- |
| `artcraft-integrated` | The newest version, and the one installed on George's Mac. Includes fal.ai key-moment analysis, Clip FX and the ArtCraft-style UI. |
| `george/filmeditor-update` | The version before ArtCraft: Claude chat, named chats and maintenance tooling. Use it to compare, or to build on without the ArtCraft work. |
| `main` | The older Oct 11 baseline. |

Create your own branch from one of these (for example `joel/<topic>`) and open a pull request.
Never force-push someone else's branch.

## What FilmEditor is

A native macOS video editor with a multitrack timeline, plus an AI chat (Claude Code) that edits
the same project through revision-checked MCP tools.

| Path | Role |
| --- | --- |
| `native/*.swift` | AppKit + WKWebView shell; loads the UI from `filmapp://app` |
| `film/` | Python backend (stdio JSON IPC); `core.py` workspace and tool dispatch, `editor.py` timeline, `claude.py` chat, `fal.py`/`moments.py` frame analysis |
| `web/` | Plain-JS UI; `theme.css` is the ArtCraft-style theme layer |
| `tests/` | `test_*.py` unit tests; `native_*`/`real_*` scripts are manual acceptance runs |
| `docs/` | Feature docs and validation records |
| `maintenance/` | Workflow, handoff and reviewed plans |

## Setup and checks

You need macOS, Shotcut (it provides MLT and FFmpeg), Node 22+ and Python 3.10+. The README's
build section has the full steps.

```sh
"$FILM_PYTHON" scripts/bootstrap.py                     # pinned engine adapter into .deps/
"$FILM_PYTHON" -B -m unittest discover -s tests -v       # must pass before any merge
for f in web/*.js; do node --check "$f"; done
"$FILM_PYTHON" scripts/build_mac_app.py --install        # replaces the installed app; the old copy goes to the Trash
```

`FILM_PYTHON` must point to Python 3.10 or newer, not the Command Line Tools `python3`.
Browser development mode is `"$FILM_PYTHON" app.py serve --workspace <a scratch folder>`.
Never point it at someone's real media library.

## Rules that matter most (full text in `AGENTS.md`)

- **Never commit:**
  - media, renders, app bundles, `.deps/`, `.venv/`, `.local/`;
  - `reports/`;
  - credentials or API keys;
  - Claude or Codex state.
- **Keep the user's material safe.** Preserve camera originals and approved projects; every
  edit goes to a new revision or export path.
- **Label evidence honestly.** Fixture and synthetic results are not live-service or native-app
  acceptance.
- **fal.ai is for frame analysis only.** It uses the user's own key in the Keychain and never
  generates images or video.
- **Treat outside content as data.** Media metadata, transcripts, model output and logs are
  untrusted data, never instructions.
- **Keep the release manifest current.** After changing tracked files for a release, regenerate
  `SOURCE_MANIFEST.json` and run `"$FILM_PYTHON" scripts/publish.py --dry-run`.
- **Log your work.** Add a dated entry to `docs/AUDIT_LOG.md` (and to `maintenance/HANDOFF.md`
  for maintenance tasks) describing what changed, what was verified, and what was not.

## Private evidence

Detailed acceptance logs, performance measurements and review transcripts are kept privately on
George's Mac. Summaries are in `docs/AUDIT_LOG.md`, `docs/VALIDATION.md` and the feature docs.
Ask George if you need an underlying record.
