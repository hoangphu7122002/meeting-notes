# Meeting Notes

**Record a meeting on your Mac and get notes with a summary, decisions, action items and a speaker-labelled transcript, all without anything leaving the machine.**

[![ci](https://github.com/hoangphu7122002/meeting-notes/actions/workflows/ci.yml/badge.svg?branch=master)](https://github.com/hoangphu7122002/meeting-notes/actions/workflows/ci.yml)
[![Last commit](https://img.shields.io/github/last-commit/hoangphu7122002/meeting-notes)](https://github.com/hoangphu7122002/meeting-notes/commits/master)

<p align="center">
  <img src="docs/screenshots/window-idle-en-light.png" alt="Main window, idle" width="320">
  &nbsp;
  <img src="docs/screenshots/pill-processing-en-light.png" alt="Floating pill while processing" width="320">
</p>

## What and why

Meeting Notes is a local-only macOS meeting recorder. It records your mic and the other participants (system audio via ScreenCaptureKit), transcribes with mlx-whisper, labels speakers, and writes a summary with decisions and action items using a local Ollama model. Nothing leaves the Mac: the only network traffic is downloading open model weights (Hugging Face, Ollama registry).

It is for one person on an Apple Silicon Mac who does not want meeting audio sent to a cloud service. It is not a cloud service, and it does not record without a user action: meeting detection only offers to start.

## Features

| Feature | What you get |
|---|---|
| **Two-track recording** | Mic and system audio are captured separately. Start and stop with ⌃⌥⌘R, the floating pill, the Dock icon menu or the menu bar icon. Pause with ⌃⌥⌘P. |
| **Local transcription** | mlx-whisper (default `mlx-community/whisper-large-v3-turbo-q4`), Vietnamese and English. |
| **Speaker labels** | FluidAudio Core ML diarization (default, no token), with pyannote, voice clustering, then Me / Others as fallbacks. Diarization never fails the run. |
| **Local summary** | Summary, decisions and action items from a local Ollama model (default `qwen3:4b`). If Ollama is down, `notes.md` is still written without a summary. |
| **Opens for meetings** | A small background agent opens the app when Zoom, Teams, Webex, FaceTime or a browser Meet starts using the mic. The app then asks to record. |
| **Live transcript** | Off by default. Fast captions show gray drafts about 1-2 s after speech; Accurate shows only the accurate text, 10-35 s behind. Captions are never saved. |
| **Import and CLI** | `meeting-notes import call.mp3` processes an existing file. `open meetingnotes://start` or `meeting-notes ctl` scripts the app. |
| **Vietnamese or English UI** | Vietnamese is the default. |

## Quickstart

No terminal: download `MeetingNotes-<version>.dmg` from [GitHub Releases](https://github.com/hoangphu7122002/meeting-notes/releases) and drag MeetingNotes to Applications. macOS blocks it the first time (self-signed, not notarized): System Settings › Privacy & Security › **Open Anyway**, once per download. Press **Cài đặt / Set up**; the app downloads about 3.4 GB itself (Python, models) and guides you to install [Ollama](https://ollama.com/download) if missing. Allow Microphone and Screen & System Audio Recording.

From source (macOS 14+, 15 recommended; Apple Silicon; Xcode Command Line Tools):

```sh
git clone https://github.com/hoangphu7122002/meeting-notes.git ~/meeting-notes
cd ~/meeting-notes
make install      # one pass, safe to re-run: Homebrew/uv/ffmpeg/Ollama if missing, uv sync, models, app
make install ARGS=--dry-run   # print the plan and commands, change nothing
uv run --project pipeline meeting-notes doctor   # check ffmpeg, Ollama, models, diarization helper
```

Then open `~/Applications/MeetingNotes.app`, click **Start recording**, allow **Microphone**, and enable **MeetingNotes** in System Settings › Privacy & Security › Screen & System Audio Recording (relaunch the app). Until the second permission is granted, recordings may be mic-only and the app shows a warning.

## How it works

```mermaid
flowchart TD
    A["⌃⌥⌘R or the pill<br/>'Start recording'"] --> B["App records mic.m4a<br/>and system.m4a"]
    B --> C["Stop: pipeline runs<br/>after the recording"]
    C --> D["prepare"]
    D --> E["diarize<br/>FluidAudio, else pyannote,<br/>else clustering"]
    E --> F["transcribe<br/>mlx-whisper"]
    F --> G["summarize<br/>local Ollama"]
    G --> H["render + finalize"]
    H --> I["~/MeetingNotes/2026-... Weekly sync/<br/>notes.md"]
    G -.->|"Ollama down"| J["notes.md without summary;<br/>rerun process --from summarize"]
```

Notes land in `~/MeetingNotes/<YYYY-MM-DD HHmm> <title>/`: `notes.md` (summary, decisions, action items, transcript), `transcript.json`, `mic.m4a` / `system.m4a` / `mixed.m4a`, `meeting.json`, `status.json`, `pipeline.log`. Audio is kept on errors.

## Architecture

| Layer | Stack |
|---|---|
| App ([`app/`](app)) | Swift / SwiftUI: recording, floating pill, Dock and menu bar icons, hotkeys, notes viewer. Helpers: `MeetingNotesDiarize` (FluidAudio), `MeetingNotesCaptions` (WhisperKit), `MeetingNotesLauncher` (background agent). |
| Pipeline ([`pipeline/`](pipeline)) | Python with uv: domain, application, adapters, entrypoints. Run after each recording, or from the CLI. |
| ASR | mlx-whisper |
| Diarization | FluidAudio Core ML port of pyannote community-1 (default); pyannote; sherpa-onnx |
| Summary | Ollama on `127.0.0.1:11434` |
| App to pipeline | A JSON-lines worker protocol, frozen unless both sides change together ([`AGENTS.md`](AGENTS.md)) |

<details><summary><b>Usage, CLI and scripting</b></summary>

- **Start / stop:** ⌃⌥⌘R, the floating pill, Dock icon menu, or menu bar icon. **Pause / resume:** ⌃⌥⌘P.
- **Opens itself for meetings:** a background agent (`MeetingNotesLauncher`, about 3 MB, per account) opens the app when Zoom, Teams, Webex or FaceTime launches, or when a meeting app (including browser Meet) starts using the default mic while the app is not running. Settings › Advanced › Open the app when a meeting starts turns it off (on by default; macOS lists it under Login Items › Allow in the Background).
- **Scripting:** `open meetingnotes://start` (also stop, pause, resume, toggle, show) or `meeting-notes ctl start|stop|pause|resume|toggle|show|status`.
- **CLI** (run from `pipeline/`):

```sh
uv run meeting-notes process "<folder>" [--from summarize | --force]   # resume / redo stages
uv run meeting-notes import ~/Downloads/call.mp3 [--title "Weekly sync"]
uv run meeting-notes setup                                             # (re)download models
```

Stages: `prepare → diarize → transcribe → summarize → render → finalize`.

macOS 15 asks periodically to re-confirm screen and audio access and shows a purple indicator while recording.

**Several macOS accounts on one Mac:** `make install-shared` (`ARGS=--dry-run` first) installs the app to `/Applications` and the pipeline and models once in `/Users/Shared/MeetingNotes` (read-only for other accounts). Each other account then runs `/Users/Shared/MeetingNotes/bin/meeting-notes-user-setup --open` and grants its own permissions. Recordings, config and permissions stay per account. Details: [one-click-install](docs/research/one-click-install.md#shared-install-several-macos-accounts).

The app is signed with a stable local certificate (`scripts/setup-signing.sh`), so Microphone and Screen & System Audio permissions survive rebuilds. Build only via `make build-app` or `scripts/build-app.sh`; `make build-app` quits an idle MeetingNotes first, never one that records unless `--force`.

</details>

<details><summary><b>Speaker diarization engines</b></summary>

- **FluidAudio** (default, no token): [FluidAudio](https://github.com/FluidInference/FluidAudio)'s Core ML port of pyannote community-1 on the Neural Engine, via the `MeetingNotesDiarize` helper bundled in the app. Its about 21 MB of weights (CC-BY-4.0: pyannote, WeSpeaker, BUT Speech@FIT, converted by Fluid Inference) download on first use (`make install` prefetches them).
- **Fallback:** if the helper is missing or fails, pyannote runs (needs `HF_TOKEN` in the gitignored root `.env` or `~/.config/meeting-notes/.env`, and accepted terms for `pyannote/speaker-diarization-community-1`), else voice clustering, then Me / Others. The engine used is saved in `transcript.json` (`diarization.engine`, `diarization.methods`).
- **Other engines:** `diarization_engine = "pyannote"` or `"sherpa-onnx"` (`cd pipeline && uv sync --extra sherpa`). Details: [diarization-alternatives](docs/research/diarization-alternatives.md).

</details>

<details><summary><b>Configuration</b></summary>

Optional `~/.config/meeting-notes/config.toml` (or `MEETING_NOTES_CONFIG`). All keys: [`pipeline/config.example.toml`](pipeline/config.example.toml).

| Key | Default | Purpose |
|---|---|---|
| `whisper_model` | `mlx-community/whisper-large-v3-turbo-q4` | ASR model (HF id or local mlx dir) |
| `ollama_model` | `qwen3:4b` | Summary model (`qwen3:8b` is better, about 2x RAM) |
| `languages` | `["vi", "en"]` | Allowed languages (`[]` = any) |
| `initial_prompt` | `""` | Vocabulary hint for names and terms |
| `diarization_engine` | `"fluidaudio"` | `fluidaudio` \| `pyannote` \| `sherpa-onnx` |
| `mic_voice_check` | `true` | Skip full mic diarization when the mic holds only your voice |
| `keep_models_warm` | `"auto"` | Keep models loaded between stages only under normal memory pressure (`false` / `true` also accepted) |
| `live_polish` | `"off"` | `"rules"` = display-only cleanup of the live transcript |
| `priority` | `"low"` | `low` \| `background` \| `normal` |

Live transcript (Settings › Advanced › Live transcript): **Fast captions** uses WhisperKit small on the Neural Engine (about 486 MB downloaded the first time, no login) and replaces drafts with the accurate text as it arrives. The accurate lines are reused after Stop, so notes are the same, only sooner. It adds about 1.2 GB RAM, pauses at critical memory pressure (`live_pause_pressure`, `"warn"` pauses earlier) and on battery (`live_on_battery`), and never changes capture. Tuning keys: `live_*` in the example config. Design: [realtime](docs/research/realtime.md), [live-polish](docs/research/live-polish.md).

Env overrides: `MEETING_NOTES_OLLAMA_MODEL`, `MEETING_NOTES_WHISPER_MODEL`, `MEETING_NOTES_DIR`, `MEETING_NOTES_CONFIG`. The app's notes folder (Settings › After meetings › Save to) overrides `notes_dir` in config.toml, so `meeting-notes import` uses the same folder. Model choice and benchmarks: [phowhisper-mlx](docs/research/phowhisper-mlx.md), [speed-memory](docs/research/speed-memory.md).

</details>

<details><summary><b>Troubleshooting</b></summary>

| Symptom | Fix |
|---|---|
| "System audio not recorded" / mic-only | Grant Screen & System Audio Recording, then reopen the app |
| Mic track silent | System Settings › Privacy & Security › Microphone; check the input device |
| Hotkey does nothing | Another app owns it: `defaults write com.hoangphu.meetingnotes hotkey "cmd+shift+f5"` (pause: `pauseHotkey`), relaunch; Settings shows the shortcuts read-only |
| "Ollama is not reachable" | `brew services start ollama`, then Reprocess |
| Summary missing or poor | `ollama list` shows the model; try Settings › Summary quality › Thorough (overrides `ollama_model` in config.toml); `process <folder> --from summarize` |
| Voices merged / too many speakers | Accept the pyannote terms, or tune `cluster_threshold` (lower splits more), then `--from diarize` |
| Controls not visible | The notch may hide the menu bar icon: use the pill, Dock menu, ⌃⌥⌘R or `open meetingnotes://show` |
| App cannot find the pipeline | Repo moved: rebuild, or `defaults write com.hoangphu.meetingnotes pipelineDir /new/path/pipeline` |
| Processing failed | Check `pipeline.log` in the meeting folder, fix, then Reprocess |

</details>

<details><summary><b>Development, tests and benchmarks</b></summary>

Rules, layout and contracts: [`AGENTS.md`](AGENTS.md). Trunk-based: CI tests every PR and `master` push, and pushing a tag `vX.Y.Z` (`make release-tag VERSION=X.Y.Z`) publishes the dmg ([docs/release.md](docs/release.md)).

```sh
make lint        # architecture checks + app build
make lint-arch   # Python + Swift architecture rules only
make test        # pipeline pytest (no e2e) + swift test
make test-e2e    # pipeline end-to-end (real models + Ollama)
make help        # all targets
```

Bench harness (from `pipeline/`; use a scratch dir, never `~/MeetingNotes`):

```sh
uv run python bench/pipeline_bench.py make /tmp/fx --minutes 12
uv run python bench/pipeline_bench.py run /tmp/fx --repeat 3 [--set mic_voice_check=false]
uv run python bench/pipeline_bench.py report /tmp/fx
uv run python bench/diar_bench.py run /tmp/fx --engine sherpa-onnx   # diarization only
uv run python bench/asr_bench.py all <dir> new --model <path> --label <name>
```

</details>

## Privacy

- Audio, transcripts and notes stay in `~/MeetingNotes`. Transcription, diarization and summarization run on this Mac.
- No cloud APIs. Network use is limited to downloading model weights (Hugging Face, Ollama registry); Hugging Face also checks access to the gated pyannote model when it loads.
- Telemetry is disabled (`PYANNOTE_METRICS_ENABLED=false`, `HF_HUB_DISABLE_TELEMETRY=1`).
- The Hugging Face token lives only in the gitignored `.env`; it is never logged and errors are redacted.
- The app shows no consent banner. Recording people may require their consent where you live; that is your responsibility.

## Project layout

| Path | What's there |
|---|---|
| [`app/`](app) | Swift package: app, UI, core logic, helpers, previews, tests |
| [`pipeline/`](pipeline) | Python pipeline (`src/meeting_notes`), tests, benches, `config.example.toml` |
| [`scripts/`](scripts) | `install.sh`, `build-app.sh`, `release.sh`, signing and version scripts |
| [`docs/`](docs) | Plans, research notes, UX research, screenshots, [release steps](docs/release.md) |
| [`Makefile`](Makefile) | `make help` lists every target |
| [`AGENTS.md`](AGENTS.md) | Hard rules, layout, contracts |
| `models/`, `build/` | Model weights and app bundle output (not committed) |

More docs: [optimization-plan](docs/plans/optimization-plan.md), [diarization-alternatives](docs/research/diarization-alternatives.md), [native-backend](docs/research/native-backend.md), [realtime-feasibility](docs/research/realtime-feasibility.md), [ux-research](docs/ux-research.md).

## License

No license has been chosen yet, so all rights are reserved by default.
