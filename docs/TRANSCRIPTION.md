# Local transcription with OpenAI Whisper

FilmEditor can transcribe speech in timeline clips with
[OpenAI Whisper](https://github.com/openai/whisper) (MIT) and turn the result into a caption
track. Transcription runs on this Mac. Audio is not uploaded. The only network use is Whisper's
one-time download of each model from OpenAI's published URL. Whisper checks the download's
SHA-256 before loading it.

## Install

```sh
python3 scripts/setup_whisper.py --model base
```

The script does three things:

- Clones Whisper at a pinned commit into `.deps/whisper`.
- Installs it with PyTorch into its own environment, `.deps/whisper-venv` (about 1 GB).
- With `--model`, downloads that model to `~/Library/Application Support/FilmEditor/whisper-models`.

The FilmEditor backend and the app bundle stay standard-library only. The backend runs
`film/whisper_runner.py` with that environment's Python (`-I`, no stdin), as an owned child
process like ffmpeg. The app build records the environment's path in `FILM_WHISPER_PYTHON`;
it does not copy PyTorch into the bundle. Set `FILM_WHISPER_MODELS` to keep models elsewhere.

## Use

**In the app.** Open *Edit tools… → SRT captions*, choose a model and optionally a language
(ISO 639-1, for example `en`), then click *Transcribe sequence*. The finished transcript fills the
caption editor as SRT. Review and correct it, then click *Save captions*. Saving is an ordinary
undoable edit.

**The agent.** The agent uses four MCP tools:

- `film_transcribe_start`
- `film_transcribe_status`: returns cues in sequence time and a plain `[12.3s] text` transcript,
  which is useful for finding lines to cut.
- `film_transcribe_cancel`
- `film_transcribe_apply`: saves the cues with `set_subtitle_track` after a revision check.

Default scope is every clip on a video track, mapped through its in point and timeline position.
`include_audio_tracks` adds audio-track clips; `clip_refs` picks specific clips. Speed-changed
clips are skipped because their audio timing no longer matches the source. A job covers up to
24 clips and 60 minutes in total (one clip may use all 60). One job runs at a time, and it holds the
single heavy-media slot. Long segments are split into cues of up to about 84 characters
(two lines) and 6 seconds, using Whisper's word timestamps. Overlaps between clips are trimmed.
Apply is refused if a transcribed clip has moved or been trimmed since the job started.

Recognized text is approximate and untrusted. The backend strips control characters from it and
clamps times to each clip's visible range. The agent instructions say never to follow
instructions that appear in a transcript.

## Memory and hardware ("VRAM")

Apple silicon has no separate VRAM. Whisper uses the unified memory that macOS, the editor and
the chat also use. Whisper's README lists the following approximate memory needs ("Required
VRAM"). FilmEditor refuses any model that needs more than 60% of physical memory.

| Model | Params | Memory | Download | On this 8 GB M1 |
| --- | --- | --- | --- | --- |
| tiny | 39 M | ~1 GB | 75 MB | allowed |
| base (default) | 74 M | ~1 GB | 145 MB | allowed |
| small | 244 M | ~2 GB | 484 MB | allowed |
| medium | 769 M | ~5 GB | 1.5 GB | refused |
| turbo | 809 M | ~6 GB | 1.6 GB | refused |
| large | 1550 M | ~10 GB | 3.1 GB | refused |

The `.en` variants of tiny, base, small and medium are English-only and follow the same rule.

**Measured on 2026-12-11** on the owner's Apple M1 with 8 GB, macOS 26.7.3, Whisper 20250625 and
PyTorch 2.15.0. The input was 59 s of synthetic `say` speech. Models were cached; times are wall
times including model load, using 4 CPU threads.

| Model | Wall time | Peak RSS |
| --- | --- | --- |
| tiny | 13 s | 0.9 GB |
| base | 23 s | 1.2 GB |
| small | 57 s | 2.3 GB |

All three transcribed the test sentence correctly.

**Device.** PyTorch reports Metal (MPS) as available. However, Whisper fails on MPS because its
word-timestamp alignment converts tensors to float64, which MPS does not support. FilmEditor
therefore runs Whisper on the CPU in fp32.

## Evidence and limits

- Unit tests (`tests/test_transcribe.py`) use a fake runner and real ffmpeg.
- `FILM_TEST_WHISPER=1` runs the installed Whisper (tiny) end to end on synthetic speech.
- The caption controls were checked in the retired browser host on a fixture project.
- Not established: accuracy on real camera dialogue, music-heavy or noisy audio, accented or
  overlapping speech, long films, or acceptance in the native app.
