# Optimization plan: speed after Stop, RAM, live transcription, one-click install

Date: 2026-10-23. Status: **W1 done, W2 started**: Phase 0 harness (0.1, 0.2a synthetic fixtures, 0.4 run labels),
1.1 mic-track skip, the long-block hallucination fix and 1.2 single encoder pass are built; Phase 4 adaptive
keep-warm and 2.2 (Ollama unload under pressure) are built, **gains unmeasured**; baseline under "normal"
pressure, real fixtures (0.2b), the baseline report (0.5), 2.1, 2.3-2.5 are open. 0.3 `diar_bench` and 3.3
sherpa-onnx (opt-in, not adopted) and 3.4 FluidAudio (3.8-6.7x faster at +0.3 pp DER) are built and measured; **FluidAudio is the default diarizer** (bundled helper, pyannote fallback) and Phase 7 M1 is met in dev mode (one-pass `make install`, no HF login); keep-warm measured (no gain under warn). Results: sections 7-9. Machine: M1 Pro, 16 GB, macOS 15.5, memory pressure
usually "warn" with 16-20 GB swap. Inputs: [`native-backend.md`](../research/native-backend.md),
[`diarization-alternatives.md`](../research/diarization-alternatives.md),
[`one-click-install.md`](../research/one-click-install.md), [`live-polish.md`](../research/live-polish.md),
[`realtime.md`](../research/realtime.md), [`realtime-feasibility.md`](../research/realtime-feasibility.md),
[`speed-memory.md`](../research/speed-memory.md) and the code under `pipeline/`.

Labels: **[local]** measured on this Mac, **[V]** vendor claim, **[B]** blog or single run, **[est]** estimate from
code reading. Every gain below is an estimate until Phase 0 measures it.

Settled: **no Go/Rust rewrite** (expected gain 1-5 %, see `native-backend.md` section 1). The levers are which
engine, which algorithm, and how memory is used.

Section 10 (2026-10-25) adds a second-Mac measuring lab, a measure-first method and a backlog of inference-tuning
experiments that are not covered by sections 1-9.

---

## 0. Primer: how the pipeline spends time, and why

After Stop, `application/process_meeting.py` runs six stages in order. For a 1 h two-track meeting (mic = you,
system = everyone else), today's learned timings are:

```
prepare     54 s   3 %  ffmpeg decodes both tracks to 16 kHz WAV and encodes 3 m4a listening copies
diarize    899 s  50 %  pyannote community-1 on PyTorch MPS, run on BOTH tracks in full
transcribe 733 s  41 %  mlx-whisper turbo q4, one call per speaker block (<= 28 s)
summarize  105 s   6 %  Ollama qwen3:4b
render+finalize <1 s
total     1792 s ≈ 30 min
```

Source: EMA stage factors in `~/.cache/meeting-notes/timings.json` (`adapters/outbound/speed_history.py`),
learned from 40-290 s meetings under "warn" pressure and extrapolated to 1 h (`realtime-feasibility.md` section 5).
They likely overstate diarize/transcribe (fixed load costs amortized over short audio) and understate summarize.
That is why Phase 0 comes first.

Why each stage costs what it does:

- **Diarize (50 %).** pyannote slides a 10 s window with a 1 s step, so every second of audio is analysed ~10
  times, then runs a speaker-embedding network per window and clusters. Cost grows with *audio length*, not
  speech. `application/diarize_tracks.py` diarizes the mic track in full even though it usually holds one voice
  (you), so roughly half of this stage answers a question we mostly already know. Priority is `nice 10`, 4 threads,
  batch 8: deliberately gentle, so it runs at ~4x real time instead of the vendor's 20-25x [V].
- **Transcribe (41 %).** Whisper always encodes a padded 30 s window, even for a 3 s block. Per block we pay that
  encoder **at least twice**: `Transcriber.detect_language()` (`adapters/outbound/mlx_transcriber.py`) encodes once
  to pick vi/en, then `mlx_whisper.transcribe()` encodes the same audio again; `split_by_language`
  (`domain/segments.py`) adds detection calls on sub-turns, and each temperature fallback re-encodes. Measured
  fixed floor: ~1.4-1.6 s per call [local], so many short blocks cost far more than their audio.
- **Summarize (6 %).** Prefill + decode inside Ollama (Go + llama.cpp). Small share; not a target.
- **Hidden multiplier: swap.** whisper q4 peaks at 1.24 GB MLX [local], pyannote ~2.2 GB [local], qwen3:4b ~3 GB
  resident [est], next to a browser and a call on a 16 GB Mac with 16-20 GB swap already used. Every bench so far
  ran under "warn". Nobody knows yet whether 30 min is compute or page-in/page-out; it could be a large share.

Why not a rewrite: > 90 % of the time is inside compiled kernels (MLX Metal, PyTorch MPS, ffmpeg, llama.cpp);
Python only schedules them. A faster conductor does not make the orchestra play faster.

So the plan attacks, in order: **measure** (swap vs compute), **stop doing redundant work** (mic diarization,
double encoder), **use a faster diarization engine**, **keep models out of each other's way in RAM**, then move work
**into the meeting** (live A) and make install one click.

---

## 1. Goal and measurable targets

Goal: a 1 h meeting has notes within ~5-8 min of Stop on this Mac, without making the Mac or the call feel slow,
and a colleague installs the app without a terminal or a Hugging Face account.

| Metric | Baseline (source) | Target M1 (Python-only fixes) | Target M2 (+ faster diarizer) | Stretch (+ live A) |
|---|---|---|---|---|
| Post-Stop wall time, 1 h, 2 tracks | 1,792 s ≈ 30 min (EMA, extrapolated, under swap) | ≤ 900 s (50 %) | ≤ 480 s (≈ 8 min) | ≤ 300 s (≈ 5 min) |
| Diarize stage, 1 h | 899 s (EMA) | ≤ 500 s | ≤ 150 s | same |
| Transcribe stage, 1 h | 733 s (EMA) | ≤ 500 s | ≤ 500 s | ≤ 150 s (tail + re-decodes) |
| Peak memory of the worker (RSS + Metal) | whisper 1.24 GB MLX, pyannote ~2.2 GB, peak RSS 0.75-1.1 GB [local]; earlier 4 GB before cache cap | ≤ 2.5 GB; whisper, pyannote and the LLM never resident together | ≤ 2.0 GB | same |
| Swap growth during one 1 h job | unknown (4.9 M page-outs lifetime [local]) | measured, ≤ 1 GB | ≤ 500 MB | ≤ 500 MB |
| Quality guard: WER (vi, en, code-switch) | Phase 0 baseline | ≤ +0.5 pp | ≤ +0.5 pp | ≤ +0.5 pp vs offline (strict reuse) |
| Quality guard: DER (vi set) | Phase 0 baseline (community-1, torch) | ≤ +1 pp | ≤ +2 pp, speaker count right ≥ 80 % of files | same |
| Live A during a call | defers only at critical pressure (was: any non-normal) | n/a | n/a | T2 pass: no audio glitch / FPS drop > 10 %, backlog median < 30 s, skipped < 5 % of speech |
| Install | 14 required steps, ~4.5 GB, 25-45 min, needs Xcode CLT + Homebrew + HF account (`one-click-install.md` section 1) | 10 steps (no HF) | - | 5-6 steps, no terminal, ~15 min wait on 100 Mbps, 1 Gatekeeper approval |

Why these numbers: 50 % is the bar the live-A study already used; 8 min is what a 5x diarizer plus the Python fixes
gives on paper (`realtime-feasibility.md` table: A + 5x diarizer = 19 % of today ≈ 345 s); quality guards reuse the
adoption thresholds of `speed-memory.md` section 5 so a speed win never silently costs accuracy.

---

## 2. Phase 0: measurement harness (do first)

**Why:** every 1 h number above is an extrapolation from sub-5-minute meetings measured under swap. Without a clean
baseline we cannot tell whether a change helped, or whether swap (not compute) is the real bottleneck. Measuring is
also the cheapest task with the biggest chance of changing the plan.

| Task | Files | Why |
|---|---|---|
| 0.1 `bench/pipeline_bench.py`: run `meeting-notes process` on a fixture copy in a fresh process (`nice 10`), record per-stage wall time (`status.json` timings), peak RSS (`/usr/bin/time -l`), MLX peak (`mx.get_peak_memory()`), MPS allocated, `vm_stat` page-ins/outs and `vm.swapusage` before/after, and `kern.memorystatus_vm_pressure_level` sampled every 1 s (reuse `adapters/outbound/load_probe.py`). One JSON line per run; median of 3. | `pipeline/bench/pipeline_bench.py` (new), reuse `bench/asr_bench.py` style | One command that answers "faster? more RAM? more swap?" for every later phase |
| 0.2 Fixtures: (a) synthetic long meetings 10 / 30 / 60 min, two tracks, stitched from the `asr_bench` `say` corpus (vi, en, code-switch, 2-6 speakers, some overlap, known text + RTTM); (b) ≥ 3 real consented meetings ≥ 10 min (vi-heavy, en, code-switched) **copied out by the user** into a gitignored fixture dir outside `~/MeetingNotes`, with hand-corrected transcript and speaker turns for 10 min excerpts. Never read or process recordings in `~/MeetingNotes` in place. | `pipeline/tests/e2e/make_synthetic.py` (extend: `--minutes`, `--speakers`), `bench/fixtures.md` (how-to, no data) | Synthetic gives exact truth and repeatability; real meetings give the numbers that matter (ambient noise, bleed, Vietnamese pacing). The live study showed short real clips decide nothing |
| 0.3 `bench/diar_bench.py` (`make | run <dir> <engine> | all`), each engine in its own process; DER (collar 0 and 0.25), JER, speaker-count error via `pyannote.metrics` | `pipeline/bench/diar_bench.py` (new) | Needed before any diarizer change; no diarization bench exists today |
| 0.4 Run condition labels: every result row stores pressure level at start, min/max during run, swap delta, Ollama models resident (`/api/ps`), AC/battery. Runs default to waiting for "normal" (timeout then `--allow-warn`, labelled). | inside 0.1 / 0.3 | Makes "under warn" vs "clean" comparable instead of mixed |
| 0.5 Baseline report: clean run (Ollama models stopped, pressure normal) vs typical run (warn) on the 60 min synthetic and the real set | results in a scratch dir; summary table appended to this plan | Splits the 30 min into compute vs swap; resets the targets with real numbers |

- **Expected gain:** none directly; decides priorities.
- **Risk:** low. Long synthetic TTS has no disfluencies, so real fixtures are mandatory for quality gates.
- **Acceptance:** 3 repeated runs within ±10 % wall time; report lists stage times, peak memory, swap delta for both conditions.
- **Effort:** 3 days (+ user time to pick and label real meetings).
- **User decision:** which meetings to donate as fixtures; nothing else.
- **Status (W1):** 0.1 + 0.2a + 0.4 built as `pipeline/bench/pipeline_bench.py` (`make | run | report`),
  `bench/meeting_fixture.py` (seeded `say` meetings, any length, 1-6 remote voices, optional second local voice
  and bleed, reference JSON + RTTM) and `bench/bench_metrics.py` (DER with optimal mapping and collar, WER per
  track, vm_stat / swap parsing). MPS allocation is not recorded (process RSS + MLX peak only). Open: 0.2b real
  fixtures, 0.5 clean-vs-warn baseline (pressure was "warn" for every run so far).

---

## 3. Phases by impact / effort

### Phase 1: quick wins in Python (stop redundant work)

**Why this phase first:** both tasks remove work we do twice or do needlessly, in the two stages that are 91 % of
the time, with no new dependency and no install change. They also make every later measurement cheaper.

#### 1.1 Skip full pyannote on the mic track when it holds one voice

- **Why:** the mic is almost always just you; `domain/speakers.py:resolve_two_tracks` already labels it "Me" when
  `mic_speakers = "me"` or one real cluster is found, yet `diarize_tracks.py` pays for a full pyannote pass first.
  Pyannote cost scales with track length, so the mic pass is roughly half the stage. Cheaper alternative to answer
  "one voice or several": VAD for speech regions + a handful of speaker embeddings (the ungated wespeaker
  `embedder()` already exists in `pyannote_diarizer.py`) and a cosine-spread check. Better than always skipping,
  because in-person meetings (several voices on the mic) still get the full path.
- **Tasks:** `application/diarize_tracks.py` (fast path before `diarizer.diarize(tracks["mic"])`);
  `application/ports.py` (`Diarizer.voice_check(audio) -> (turns, single: bool)`);
  `adapters/outbound/pyannote_diarizer.py` (VAD turns + K embeddings over the longest voiced spans);
  `domain/speakers.py` or `domain/clustering.py` (pure single-voice decision, thresholds as constants);
  `mic_speakers = "me"` skips the check entirely. Diarization note says which path ran.
- **Expected gain:** up to ~400-450 s of 899 s for a 1 h meeting [est]; ≈ 25 % of total.
- **Risk:** low-medium. In-person meeting misclassified as one voice merges people into "Me". Mitigation: bias the
  threshold toward "several voices" (falls back to full pyannote), and bleed handling stays unchanged.
- **Acceptance:** on fixtures, mic labels identical to today on single-voice mics; ≥ 95 % of multi-voice mic fixtures
  take the full path; DER unchanged ±0.5 pp; diarize stage ≥ 35 % faster on the 60 min synthetic.
- **Effort:** 2 days. **Decision:** none (default behaviour keeps today's results).
- **Status (W1): built**, config key `mic_voice_check = true` (new public key). `domain/voice_check.py`: energy VAD,
  up to 48 evenly spread 3 s windows with remote speech (dilated system turns) excluded, wespeaker embeddings,
  average-linkage split at cosine distance 0.45; sure single voice only if one group holds all but <= 10 % stray
  windows; < 30 s of mic speech is single by construction. Several voices or unsure: full pyannote, byte-identical
  output (unit-tested). Check costs ~1-2 s (+ ~4 s embedding model load). Measured: section 7.

#### 1.2 One encoder pass per block (dedupe language detection)

- **Why:** each block is encoded 2+ times (detect, then transcribe; more with `split_by_language` and temperature
  fallback). The encoder is the expensive half of a short-block call; the ~1.5 s per-call floor [local] is mostly
  this. Whisper's decoder accepts precomputed audio features (`mlx_whisper.decoding` skips the encoder when given
  `(n_audio_ctx, n_audio_state)` features), so we can encode once, detect language from those features and decode
  from them. Batching blocks (WhisperX style) is the bigger but riskier version; do the dedupe first.
- **Tasks:** `adapters/outbound/mlx_transcriber.py` (`encode(audio)` → features; `detect_language(features)`;
  `transcribe(features_or_audio, language)` through `mlx_whisper.decoding.decode` with our own fallback loop,
  segment timestamps as today); `application/ports.py` (Transcriber protocol: optional `transcribe_auto(audio,
  allowed, prior)`); `application/transcribe_blocks.py:decode_block` and the `detect` closure for
  `split_by_language` (cache features per span). Pin the `mlx-whisper` version in `uv.lock` and test against it.
- **Expected gain:** 30-40 % of transcribe on short blocks [est] → ~200-280 s of 733 s; less on long blocks.
- **Risk:** medium: we take over part of mlx-whisper's call path (seek loop, fallback, timestamps). Mitigation: only
  for blocks ≤ 30 s (all blocks are ≤ 28 s via `whisper_max_chunk_sec`), keep the old path behind a flag for A/B.
- **Acceptance:** `asr_bench` text identical (or WER within ±0.2 pp) at temperature 0 on all variants; language
  choice identical; transcribe stage ≥ 25 % faster on the 60 min synthetic; live chunk p50 decode < 1.2 s.
- **Effort:** 2-3 days. **Decision:** none.
- **Status (W2): built.** `Transcriber.transcribe_auto(audio, choose)` (new port method) encodes the first 30 s
  window exactly as `mlx_whisper.transcribe` builds it, detects the language on those features, and decodes through
  mlx-whisper's own `transcribe` with an `_EncodeOnce` model proxy that serves the precomputed features (checked
  equal to the window) and encodes every other window once, so temperature fallbacks no longer re-encode either.
  We did not fork the seek/fallback loop, so the old path needs no flag: decoding is identical by construction.
  Blocks with several VAD spans still detect on all voiced audio (one extra pass); `split_by_language` sub-turn
  detection is unchanged. Real-model A/B on 40 fixture blocks: language 40/40 and text 40/40 identical, decode
  time -45 %. Measured: section 7.

#### 1.3 Small items (only if Phase 0 shows they matter)

| Item | Why | Files | Gain | Effort |
|---|---|---|---|---|
| Encode the m4a listening copies after notes are written (or in a background step) | They are not needed for diarize/transcribe/summary; the user waits for them today | `application/process_meeting.py:stage_prepare`, `stage_finalize` | part of 54 s [est] | 0.5 day |
| Overlap model load with `prepare` | Loading whisper/pyannote and Metal compile take 5-15 s while ffmpeg runs alone | `process_meeting.py`, `adapters/outbound/model_cache.py` | 5-15 s | 0.5 day |
| Raise `diarization_batch_size` to 16-32 only when on AC and the app is idle (no recording) | Small batches were chosen for short GPU bursts during calls; after Stop nobody is on a call | `config/settings.py`, `pyannote_diarizer.py` | small [gap] | 0.5 day |

### Phase 2: memory and swap

**Why:** if Phase 0 shows significant page-outs during the job, removing them may beat any engine change, and it
is a prerequisite for live A and live polish, which add models while a call is running. The rule is simple: one
heavy model resident at a time, and give memory back immediately.

| Task | Why | Files | Gain | Effort |
|---|---|---|---|---|
| 2.1 Memory telemetry in the job: peak RSS, MLX peak, swap delta and pressure transitions per stage, additive keys in `status.json` timings and `pipeline.log` | Lets every real meeting (not just benches) show whether swap hurt it | `adapters/outbound/progress_reporter.py`, `load_probe.py`, `process_meeting.py` | diagnostic | 1 day |
| 2.2 Strict sequencing: before diarize/transcribe, if an Ollama model is resident (`/api/ps`) and pressure ≥ warn, send `keep_alive: 0` for **our** summary model only; keep `ollama_preload` off by default; release pyannote (`torch.mps.empty_cache`, `gc`) before whisper loads (already done by `done_with_diarizer`, verify with 2.1) | qwen3:4b (~3 GB) kept alive by a previous job or a manual chat competes with whisper/pyannote on a 16 GB Mac | `adapters/outbound/ollama_client.py`, `process_meeting.py`, `model_cache.py` | unknown, possibly large [est] | 1 day |
| 2.3 Cap torch MPS: `PYTORCH_MPS_HIGH_WATERMARK_RATIO` for the worker, and re-check `mlx_cache_limit_mb = 256` on 1 h fixtures | MPS caches freed buffers like MLX did (MLX cache growth cost ~2.5 GB on 1 h before the cap) | `adapters/outbound/system_resources.py`, `pyannote_diarizer.py` | ~0.5-1 GB peak [est] | 0.5 day |
| 2.4 Summary memory: measure KV cache at `ollama_num_ctx = 12288` on a 1 h vi transcript; compare with chunked extraction at a smaller ctx (`summary_chunk_chars`) | The LLM is the largest resident model; a 12k ctx adds KV memory at the end of the pipeline, when swap is already high | `config/settings.py`, `application/summarize_meeting.py`, `bench/summary_bench.py` | 0.3-1 GB [est] | 1 day |
| 2.5 Smaller models only where quality holds: whisper is already turbo q4; test `qwen3:4b-instruct-2507` / `gemma3:4b` for summary quality per GB; no smaller whisper (vi WER risk) | Shrinks the biggest resident model without touching ASR quality | `bench/summary_bench.py` | per model | 1 day bench |

- **Risk:** low; all changes are unloads, caps and measurements. Unloading Ollama costs a reload (~2-3 s) at summarize.
- **Acceptance:** on the 60 min fixture under "typical" conditions, swap growth ≤ 1 GB and no new "critical"
  transitions; worker peak ≤ 2.5 GB; wall time not worse.
- **Effort:** 3-4 days. **Decision:** none (all within current config semantics; new config keys avoided).
- **Status (2026-10-23):** 2.2 built, unmeasured: at job start (unless `ollama_preload`) the worker unloads **our**
  `ollama_model` (`keep_alive: 0`) when `/api/ps` shows it resident and pressure is not "normal"
  (`ollama_client.unload_if_resident`, `wiring.free_llm_under_pressure`). Kept models now `trim()` (gc + MLX
  `clear_cache` / `torch.mps.empty_cache`) after each stage; release already did gc + cache clear. 2.1 telemetry, 2.3
  MPS cap (needs a measured ratio) and 2.4-2.5 are open.

### Phase 3: faster diarization engine

**Why:** even after 1.1, diarization stays the largest stage, and with live A it is the only big thing left after
Stop (A alone saves at most 41 %). The speed comes from the engine (Core ML on the Neural Engine, or ONNX on CPU),
not the host language, and the ANE path also takes diarization off the GPU that whisper and the call use.

| Task | Why | Files | Expected gain | Effort |
|---|---|---|---|---|
| 3.1 Load community-1 from a bundled local dir (sha256-pinned, CC-BY attribution), HF token optional | Same weights for every engine comparison and for install (removes the HF gate, Phase 7 M1). Zero quality change | `config/settings.py` (local path accepted in `diarization_models`), `pyannote_diarizer.py`, `adapters/outbound/hf_hub.py`, `scripts/` fetch-and-verify | none (enabler) | 0.5-1 day |
| 3.2 Vietnamese DER set: 2-3 consented real vi/code-switched meetings with hand-corrected speaker turns (from 0.2) + synthetic stitched set + 3-5 AMI/VoxConverse files for sanity | No engine has published Vietnamese DER; vendor numbers are English/Mandarin. Language-dependent behaviour exists even for acoustic models (soniqo head-to-head) | `bench/diar_bench.py` | gate | 2 days (+ labeling) |
| 3.3 sherpa-onnx adapter (pyannote segmentation-3.0 ONNX + 3D-Speaker/WeSpeaker embeddings), opt-in | Python wheel, no torch, Apache-2.0, ungated; easiest second engine; better than today's agglomerative fallback | `adapters/outbound/sherpa_diarizer.py` (new), `entrypoints/wiring.py`, config `diarization_engine` | 2-5x [est, no Mac numbers] | 2-4 days |
| 3.4 FluidAudio helper CLI (Swift, Core ML port of community-1 on ANE) returning turns as JSON; Python adapter shells out | Highest claimed speed (65-122x RT on ANE [V], 129 MB models), same model family as today, off the GPU | small Swift target in `app/` built into the bundle, `adapters/outbound/fluidaudio_diarizer.py` (subprocess, JSON), `wiring.py` | 5-20x [V, unverified on vi/M1] | 3-5 days |
| 3.5 Decision run: community-1 torch vs sherpa vs FluidAudio on 3.2, while whisper is loaded; wall time, peak memory, DER, speaker count | One table decides default vs opt-in | `bench/diar_bench.py` | - | 1 day |

- **Order inside the phase:** 3.1 → 3.2 → 3.3 → 3.4 → 3.5. sherpa first because it is pure Python and cheap; FluidAudio
  second because it has the biggest upside but adds a Swift binary.
- **Risk:** medium. DER regressions on similar voices and on Vietnamese; sherpa has no PLDA/VBx (weaker speaker
  counting); FluidAudio reported 13.9-15.1 VoxConverse vs ~11 for torch [V]. A new public config key.
- **Acceptance (adopt as default):** DER within +2 pp of community-1 torch on the vi set, speaker count correct
  ≥ 80 % of files, ≥ 5x faster on the 60 min fixture, no rise in peak memory. Otherwise keep it opt-in, or as the
  ungated fallback tier replacing agglomerative clustering.
- **Effort:** 9-13 days. **Decisions:** new config key `diarization_engine` (public API); bundling the FluidAudio
  binary and models; whether a passing engine becomes the default.
- **Status (2026-10-23):** 0.3 `bench/diar_bench.py` built (diarize stage only, fresh low-priority process per run:
  load + diarize time, peak RSS, swap, pressure, DER c0/c0.25 overall and per track, speaker-count error). 3.3 built
  as opt-in: `diarization_engine = "sherpa-onnx"` (default `"pyannote"`), plus `sherpa_embedding_model` and
  `sherpa_cluster_threshold` (new public keys, decision 7), optional extra `uv sync --extra sherpa`, ungated
  sha-pinned models fetched on first use into `models/sherpa-onnx/` (seg-3.0 MIT + CAM++ Apache-2.0; licenses in
  `diarization-alternatives.md` section 6); mic voice check and failures use pyannote. **Measured (section 9): not
  adopted** - 7-24 % slower than community-1 on MPS; at the original threshold 0.5 +0.6 to +10.3 pp DER and a wrong
  speaker count on 3 of 4 fixtures; at 0.9 (now the default) +0.6 to +2.0 pp and 1 of 4 wrong. Default stays pyannote.
  3.2 (vi real-meeting DER set) still open, so no Vietnamese DER for any engine yet.
- **Status 3.4 (2026-10-23): built as opt-in, measured.** `diarization_engine = "fluidaudio"` + `fluidaudio_cli`
  (new public key, empty = `app/.build` or PATH): helper `app/Sources/MeetingNotesDiarize` (FluidAudio 0.17.7, SDK
  Apache-2.0, ungated commit-pinned CC-BY-4.0 weights in `models/fluidaudio/`, no token), Python adapter
  `adapters/outbound/fluidaudio_diarizer.py` shells out per track; mic voice check and failures use pyannote. Not
  bundled in the app. Synthetic fixtures (`diarization-alternatives.md` section 8, all under warn): DER +0.0 to
  +0.3 pp vs community-1 torch, speaker count right 4/4, **3.8-6.7x faster** (60 min: 286 s -> 43 s), but peak
  memory not lower (Python 1.54 GB + CLI 0.61 GB vs 1.18 GB on 60 min). Passes the default bar except memory and the
  missing vi set (3.2); default stays pyannote until 3.2 and bundling (decision: ship binary + CC-BY notices).
- **Status 3.4 update (2026-10-23): FluidAudio is the default (user decision, ahead of 3.2).** `diarization_engine`
  defaults to `"fluidaudio"`; `scripts/build-app.sh` bundles and signs `MeetingNotesDiarize` in `Contents/MacOS` and
  the app passes its path to the worker (`MEETING_NOTES_DIARIZE_CLI`); lookup: `fluidaudio_cli` override → bundle →
  `app/.build` → PATH. Fallback chain: helper missing / download or inference error → pyannote (HF_TOKEN) → ungated
  clustering → VAD; `engine` (what ran) is recorded in `.work/diarization.json` and `transcript.json`.
  `meeting-notes setup` prefetches the models with progress. Still open: 3.2 vi DER set to confirm the default,
  CC-BY notices in Settings › About, a FluidAudio mic voice check (drops torch from the diarize stage).

### Phase 4: warm worker

**Why:** the worker unloads models after each stage (`keep_models_warm = False`) and exits after
`worker_idle_release_min = 1`, which is right for RAM but pays import + load + Metal compile (5-15 s, more under
swap) on every job and every queued import. Keeping models warm only while memory allows gets the latency without
the RAM cost. AGENTS rule 9 still holds: never spawned at launch or while recording unless live is on.

- **Tasks:** adaptive keep-warm in `adapters/outbound/model_cache.py` (keep while the job queue is non-empty and
  pressure is normal; release on warn); app sends `warmup` when Stop is pressed so load overlaps `prepare`
  (`app/Sources/MeetingNotes/Pipeline/` worker client, existing `warmup` command); live job hands its loaded whisper
  to the Stop-time job (already designed, verify with 2.1).
- **Expected gain:** 5-15 s per meeting [est]; more for batch imports. **Risk:** low (RAM held slightly longer).
- **Acceptance:** second job in a queue starts transcribing ≥ 5 s earlier; no model held under "warn".
- **Effort:** 1-1.5 days. **Decision:** none (default unchanged when pressure is not normal).
- **Status (2026-10-23): built, gains unmeasured** (code + unit tests only; no bench, no model load).
  `keep_models_warm` now takes `"auto"` (new default) besides true/false: models stay between stages and queued jobs
  only while `kern.memorystatus_vm_pressure_level` is normal (unknown counts as pressure); on warn or worse they are
  released after the stage, before the other heavy model loads (at most one resident under pressure) and every 5 s
  while the worker is idle (event `{"event":"worker","status":"released","reason":"memory"}`); `true` keeps them
  unless critical; `false` = old behaviour. Idle timeout stays `worker_idle_release_min` (1.0): the worker frees all
  and exits. Policy: `domain/warm_policy.py`; cache: `adapters/outbound/model_cache.py`. App: explicit jobs reuse a
  running worker of any priority (`WorkerReuse`), so "Create notes now" / Retry in "when idle" mode no longer respawns.
  Not built: `warmup` on Stop (the worker loop is serial, so it would not overlap `prepare`, and warmup loads both
  models at once; revisit with a background load after 2.1). **To measure:** second queued job's time to first
  transcribe (target ≥ 5 s earlier), worker peak RSS with both models warm under normal pressure, swap delta,
  how often "auto" actually keeps models on this Mac (pressure is usually warn), and the live→Stop whisper handoff.
  **Measured (section 9, 1 run each, warn):** two queued 12 min jobs in one process: job 2 is 11-13 s faster than job 1
  in every mode, including `false` (imports and file cache); `auto` vs `false` vs `true` differ by <= 3 s on job 2
  (187.1 / 188.1 / 185.5 s), peak RSS 1.29-1.58 GB and MLX peak 1.25 GB in all modes. Under "warn" `auto` releases
  like `false`, as designed; the gain needs "normal" pressure, which this Mac did not reach.

### Phase 5: live transcription (design A) memory-warn policy

**Status:** decided and built (simple form): live runs under "warn", pauses only at "critical" (`live_pause_pressure`, default `critical`; `warn` = old strict). The swap-rate "balanced" policy below stays open and is gated by T2.

**Why:** design A was built (opt-in) but `domain/live_backlog.py:decide()` defers whenever pressure is above
"normal". On this Mac pressure is "warn" most of the time, so live almost never runs and Stop saves nothing. "Warn"
alone does not mean decoding will hurt: whisper q4 is already resident in the live job (1.24 GB), and one chunk at
`nice 10` adds little new memory. The right signal is *swap growing now*, not the pressure level. Without T2 (load
during a real call) we do not know if live disturbs the call, so T2 gates this phase.

| Task | Why | Files | Effort |
|---|---|---|---|
| 5.1 T2: 30 min Zoom/Meet with camera, `meeting-notes live --simulate 1x` vs idle; `powermetrics`, pressure, swap, Zoom stats, `TrackWriter.droppedBuffers` | The only untested risk of A: call stutter from GPU contention | bench script + manual run | 1 day |
| 5.2 T3/T4 re-run on the ≥ 10 min real fixtures (strict reuse rule) | Shipped A was validated on 8.9 min of real audio in total | `bench/live_chunk_bench.py`, `live_reuse_bench.py` | 0.5 day |
| 5.3 Policy "balanced": decode under "warn" when the model is already resident, swap grew < X MB over the last 2 min and backlog < max; defer otherwise; on "critical" skip and release whisper. "strict" = today's behaviour | Lets live run on a normally loaded 16 GB Mac while still backing off when it actually starts to thrash | `domain/live_backlog.py` (`LoadSample.swap_rate_mb_min`, `model_resident`), `adapters/outbound/load_probe.py` (`vm.swapusage`), `application/live_transcribe.py`, `config/settings.py`; Swift: status reason text in `LiveEvents.swift`, `L10n.swift` | 2-3 days |

- **Expected gain:** post-Stop time 59-72 % of today with today's diarizer; 19-47 % with a 2-5x diarizer
  (`realtime-feasibility.md` table) [local replay + est].
- **Risk:** high-medium: call quality, memory. Mitigation: opt-in stays default off; T2 must pass before "balanced"
  is offered.
- **Acceptance:** T2 pass criteria (`realtime.md` section 5) under "balanced"; live decodes ≥ 80 % of speech
  during a typical (warn) meeting; final transcript within 0.5 pp WER of offline on real fixtures.
- **Effort:** 3.5-4.5 days. **Decision:** run live under memory "warn" at all, and which default (strict vs balanced);
  new config key `live_memory_policy`.

### Phase 5b: live captions (design B)

**Status:** built 2026-10-23 (opt-in through Settings › Advanced › Live transcript = Fast captions, the default once
live is on). `MeetingNotesCaptions` helper (WhisperKit 1.1.1, `openai_whisper-small` on the Neural Engine) fed from
the recorder's own buffers; gray draft captions in the pill, replaced by A's text as its chunks land; never written.
Synthetic bench (`bench/caption_bench.py`, 1x): time to first caption p50 1.33 s / p95 1.73 s, caption lag p50 0.5 s,
helper footprint ~0.1 GB (+ Neural Engine weights, <= 0.5 GB), WER 30 % vs A's 6.8 %. Pauses with A's rules
(critical pressure, battery). Open: T2 during a real call, real >= 10 min meetings. Details:
`realtime-feasibility.md` section 11.

### Phase 6: live polish

**Why:** whisper already punctuates; most ugliness in live text is chunk-boundary artefacts (split sentences,
lowercase fragment starts, missing final period), fillers and glossary casing. Deterministic rules fix those in
< 10 ms with zero RAM and zero meaning risk; an LLM adds 1.2-2 GB next to a call on a Mac already at "warn", and
small models over-correct Vietnamese tones. So: rules first, LLM only opt-in and only when the Mac has room.
Polish is a display layer; it never feeds `transcript.json`, notes or the summary.

#### 6.1 Tier 1: rules (default when polish is on)

- **Tasks:** `domain/live_polish.py` (pure: NFC, spacing, join lowercase continuation onto an unterminated
  same-track segment, sentence-start casing, final period at paragraph close, glossary casing, `collapse_repeats`,
  optional pure-interjection hiding, rule-based paragraphing); call site in `application/live_transcribe.py` (or
  sibling `live_polish.py` to stay ≤ 300 lines); additive contract: `ready.features += "live_polish"`, `live` gains
  `"polish":"off|rules|llm"`, new `live_polish` event; Swift `WorkerEvent.livePolish`, `LiveTranscript` polish map,
  pill "raw" toggle, Settings › Recording toggle, `L10n.swift`; both sides in one commit with tests (rule 5).
  `bench/live_polish_bench.py`: rules vs raw on synthetic + ~30 hand-written vi/en spontaneous paragraphs.
- **Expected gain:** readability; boundary F1 ≥ raw + 0.10 [target]. **Risk:** near zero.
- **Acceptance:** WER vs reference unchanged (strict: ±0.0-0.2 pp), casing accuracy ≥ 0.95, each paragraph replaced
  at most twice in the pill.
- **Effort:** 3-4 days. **Decision:** none beyond the opt-in UI.
- **Status (2026-10-23): Python side built**, off by default behind config key `live_polish = "off" | "rules"`
  (+ `live_polish_pause_sec` 2.5, `live_polish_max_words` 80; new public keys). `domain/live_polish.py` (rules +
  `LivePolisher` paragraphing, emits only changed paragraphs), call site in `application/live_transcribe.py`
  (`_announce`, paragraphs closed at stop), `ProgressReporter.live_polish`, worker `ready.features` += `"live_polish"`,
  `live` cmd `"polish"` overrides config for the job, event
  `{"event":"live_polish","job","track","speaker","para","seqs","tier":"rules","text"}`. Raw partials and
  `live_segment` unchanged; no `.work/transcript.polish.jsonl` (polish is recomputed from the re-announced partials on
  resume). Conservative choices: `ừ` (yes) and sentence-final `à` kept; no "?" for vi question particles; old/new tone
  placement (`hoà`/`hòa`) left as decoded. Unit tests incl. Vietnamese NFD input, tone placement, reduplication.
  **Swift side built** (2026-10-23): `WorkerEvent.livePolish` / `LivePolish`, `LiveTranscript.polished` map +
  `displayLines(_:polished:)` (paragraphs replace covered chunks, uncovered tail raw, raw always kept), pill raw toggle,
  Settings › Recording toggle (UserDefaults `livePolish`, off by default, disabled when live is off, applies from the
  next live job), `polish` sent only when `ready.features` has `live_polish`.
  **Not done:** `bench/live_polish_bench.py` (WER/boundary F1/casing acceptance not measured yet).

#### 6.2 Tier 2: LLM strict (opt-in, later)

- **Why later:** worth it only if it actually runs. Run the probe (`gemma3:1b`, `qwen3:1.7b`, 3 paragraphs, normal
  pressure) and the T2 skip-rate measurement first; if the gate skips Tier 2 most of the time, do not ship it.
- **Tasks:** `adapters/outbound/ollama_client.py` (plain-text method, `keep_alive` "2m", unload on pressure);
  deterministic guard in `domain/live_polish.py` (no inserted/substituted words, diacritics kept, digits/glossary/
  language spans unchanged, length ratio 0.8-1.1); scheduling in the live loop only when the chunk queue is empty,
  pressure normal and on AC; config keys `live_polish_model` (default `qwen3:1.7b`), `live_polish_pause_sec`,
  `live_polish_max_words`.
- **Expected gain:** sentence/paragraph quality beyond rules; latency +3-4 s per paragraph [est].
- **Risk:** RAM (+1.2-2 GB), meaning drift in vi. **Acceptance:** guard rejection < 10 %, 0 hallucinations after
  guard, human "same meaning" ≥ 97 %, p50 ≤ 5 s, no normal→warn transition caused by polish.
- **Effort:** 4-6 days incl. bench. **Decision:** whether to offer an LLM during recordings at all; default model.

### Phase 7: one-click install (GitHub Releases, self-signed, first-run wizard)

**Why:** a colleague today needs 14 steps, Xcode CLT, Homebrew, a terminal and a Hugging Face account. The HF step
exists only because pyannote's gate is a lead-capture form; the licence (CC-BY-4.0) allows bundling. Without an
Apple Developer account one Gatekeeper "Open Anyway" is unavoidable, so the design makes it the *only* manual
security step: the app downloads everything else itself (app-initiated downloads are not quarantined) and signs
every release with one stable self-signed certificate so mic/screen permissions survive updates. A frozen Python
bundle (PyInstaller) or a Swift-native rewrite would be 2-8 weeks for no signing benefit.

| Milestone | Tasks (files) | Why | Effort |
|---|---|---|---|
| M1 No HF token | = task 3.1; NOTICE + Settings › About attribution; `HF_TOKEN` stays an optional override | Removes steps 9-12 (account, gate form, token, `.env`) at zero quality cost | 0.5-1 day |
| M2 Packaged mode | Detect pipeline inside the bundle; `MNPipelineDir` → bundle, config + `.env` → `~/Library/Application Support/MeetingNotes/`; bundle `uv`; `UV_PYTHON_PREFERENCE=only-managed`, `UV_PROJECT_ENVIRONMENT` in Application Support (`app/Sources/MeetingNotes/Pipeline/`, `config/loader.py`, `config/__init__.py:hf_token`). Dev mode (repo + `install.sh` + `build-app.sh`) unchanged; `pipeline/`, `models/`, `.env` not moved (rule 7) | The app today bakes the repo path, so every user must build from source | 2-3 days |
| M3 First-run wizard | Swift wizard: "Set up (≈ 3.4 GB)" → `uv sync --frozen`, `meeting-notes setup --json` (whisper; existing progress event shape), Ollama detect / install + `qwen3:4b` pull, permission checklist; resumable, progress, ETA, Retry; recording works before setup finishes (`app/Sources/MeetingNotesUI/Settings/` or new `Setup/`, `adapters/inbound/commands.py`) | One button instead of 8 terminal steps; separate process keeps the worker protocol frozen | 2-3 days |
| M4 ffmpeg optional | `afconvert`/AVFoundation for m4a and common imports; ffmpeg only for webm/mkv (`adapters/outbound/ffmpeg_audio.py`, `audio_files.py`) | Removes Homebrew and GPL bundling questions | 0.5-1 day |
| M5 Release script | `scripts/release.sh`: build, sign with the stable self-signed identity (`setup-signing.sh`), `hdiutil` dmg with an Applications alias and a 3-step "Open Anyway" picture, `gh release create` locally (no macOS CI minutes) | Repeatable releases; stable designated requirement keeps TCC grants | 0.5-1 day |
| M6 In-app updater (public releases only) | Poll the public Releases API, download, swap bundle | No re-approval after the first; impossible without a token if releases are private | 1 day |
| M7 Fresh-Mac acceptance | New macOS user account (or a colleague): dmg → Applications → Open Anyway → Set up → 2 permissions; then update once | Proves the target | 0.5 day |

- **Status (2026-10-23): M1 done for dev installs, differently than planned.** Instead of bundling community-1
  for torch (3.1), the default diarizer is FluidAudio (ungated weights, no token), so `HF_TOKEN` is optional (pyannote
  fallback only). `scripts/install.sh` (`make install`) is one idempotent pass: checks, prints the plan, installs
  missing Homebrew/uv/ffmpeg/Ollama, `uv sync`, builds the helper, `meeting-notes setup` (whisper, embeddings,
  FluidAudio, Ollama model), `build-app.sh`, `doctor`, next steps; `--dry-run`; refuses to quit a recording app
  unless `--force`. Dev mode is now 4 steps (Xcode CLT, clone, `make install`, 2 permissions); M2-M7 open.
- **Status (2026-10-23): M2, M3, M4 and M5 built; M6 and M7 open; nothing published.** `scripts/release.sh`
  (`make release`, `--dry-run`, `--version`) runs `build-app.sh --packaged` (Info.plist `MNPackaged`, pipeline
  source + `uv.lock` in `Contents/Resources/pipeline`, `uv` in `Contents/MacOS`, notices), checks the bundle (signed,
  no `.env`/token/models/recordings) and writes `build/release/MeetingNotes-<version>.dmg` (Applications link,
  vi/en "Open Anyway" read-me) + `SHA256SUMS.txt`: **31 MB** for 0.1.0. First-run wizard (main-window card, Vietnamese
  default): runtime (copy pipeline to `~/Library/Application Support/MeetingNotes/runtime`, `uv sync --frozen
  --no-dev` with a managed Python; verified on this Mac: 14 s from a warm uv cache, venv 1.5 GB), speech and
  diarization models (`meeting-notes setup --only ... --json`), Ollama detect (link to ollama.com or the Homebrew
  command, never installs), summary model pull; resumable, cancellable, `nice 10`, paused while recording or a
  notes job runs, only the runtime step re-runs after an update. ffmpeg optional (macOS `afconvert` fallback).
  `.github/workflows/release-dmg.yml` exists but is manual-only (ad-hoc signed artifact, no release). Steps and
  checklist: `docs/release.md`. Open: M7 fresh-Mac run (Gatekeeper on bundled helpers, permissions surviving an
  update), M6 updater, publishing decisions (section 5).
- **Expected gain:** 14 → 5-6 steps, no terminal, no HF account, ~15 min wait on 100 Mbps; dmg ~0.1-0.15 GB,
  first-run download ~3.4 GB.
- **Risk:** medium: runtime downloads from PyPI/GitHub extend AGENTS rule 1; private repo blocks auto-update;
  losing the signing key forces everyone to re-grant permissions once.
- **Acceptance:** M7 passes with ≤ 6 user steps and 1 Gatekeeper approval; permissions survive an update;
  `doctor` green; a 2 min test meeting produces notes.
- **Effort:** 7-10.5 days. **Decisions:** release visibility, bundling weights, Ollama strategy, network scope,
  signing-key holder, bundle id (section 5).

---

## 4. Order and dependencies

```
Phase 0 (harness, baseline) ─┬─> 1.1 mic skip ─┐
                             ├─> 1.2 encoder ──┼─> checkpoint A (≤ 50 %?)
                             ├─> 2 memory/swap ┘
                             └─> 3.1 bundled weights ─> 3.2 vi DER set ─> 3.3 sherpa ─> 3.4 FluidAudio ─> 3.5 decide ─> checkpoint B (≤ 8 min?)
3.1 = M1 ─> M2 ─> M3 ─> M4 ─> M5 ─> (M6 if public) ─> M7
2 (telemetry) ─> 5.1 T2 ─> 5.3 live policy ─> 6.1 rules polish ─> 6.2 LLM polish (only if probe + skip rate allow)
4 warm worker: after 2.1 (needs memory signal)
```

Week by week (one developer, ~5 working days per week; effort from section 3):

| Week | Work | Exit check |
|---|---|---|
| W1 | Phase 0 harness + fixtures + baseline (3 d); 1.1 mic-track skip (2 d) | Baseline table (clean vs warn); mic skip passes on fixtures |
| W2 | 1.2 single encoder pass (3 d); 2.1-2.3 telemetry, sequencing, MPS cap (2 d) | **Checkpoint A:** post-Stop ≤ 50 % on 60 min fixture, swap measured |
| W3 | 3.1 / M1 bundled community-1 (1 d); 3.2 vi DER set (2 d); 1.3 small items + 2.4-2.5 if Phase 0 flagged them (2 d) | HF token no longer needed; DER baseline |
| W4 | 3.3 sherpa-onnx (3 d); 3.4 FluidAudio CLI start (2 d) | sherpa DER/speed row |
| W5 | 3.4 finish (2 d); 3.5 decision run (1 d); Phase 4 warm worker (1.5 d) | **Checkpoint B:** engine decision; post-Stop ≤ 8 min if an engine passes |
| W6 | 5.1 T2 + 5.2 real T3/T4 (1.5 d); 5.3 live memory policy (3 d) | T2 verdict; live runs under "balanced" |
| W7 | 6.1 Tier 1 rules polish + bench (4 d); buffer (1 d) | Rules polish shipped behind opt-in |
| W8 | M2 packaged mode (3 d); M3 wizard start (2 d) | App runs from the bundle |
| W9 | M3 finish (1 d); M4 ffmpeg optional (1 d); M5 release script (1 d); M7 fresh-Mac test (1 d); M6 if public (1 d) | First GitHub Release installs in ≤ 6 steps |
| W10 (optional) | 6.2 Tier 2 probe (0.5 d), then build only if probe + T2 skip rate allow (4-6 d) | Go / no-go on LLM polish |

Install (W8-W9) can move earlier if colleague onboarding is more urgent than speed; it depends only on M1 (W3)
and the decisions in section 5.

---

## 5. Open decisions for the user

| # | Decision | Options | Blocks | Recommendation |
|---|---|---|---|---|
| 1 | **Code repo visibility**: GitHub API reports `hoangphu7122002/meeting-notes` as **public**, while the stated rule is "private" | make private now / keep public | everything public-facing (weights, binaries) | Decide now; if private is the rule, flip it before any release |
| 2 | **Live under memory "warn"** | strict (today: never decodes under warn) / balanced (swap-rate gate) / off | Phase 5 | Balanced as opt-in, only after T2 passes |
| 3 | **Release repo visibility** | private repo + collaborator invites (manual updates, no updater) / separate public `meeting-notes-releases` repo (link install, auto-update) | M6, M3 download sources | Public releases repo, private code |
| 4 | **Bundle pyannote community-1 weights** | bundle in app (CC-BY-4.0, attribution) / third-party `pyannote-community` mirror (same sha256) / keep HF gate | M1, 3.1 | Bundle, sha-pinned, NOTICE in app |
| 5 | **Ollama** | download official Ollama.app on demand / bundle headless `ollama` (+181 MB) | M3 | Official on demand; reuse an existing install |
| 6 | **Bundle id** | keep `com.hoangphu.meetingnotes` / company id before first release (changing later resets permissions) | M5 | Decide before the first public release |
| 7 | New public config keys | `diarization_engine`, `live_memory_policy`, `live_polish_*` (rule 6: public API once shipped) | Phases 3, 5, 6 | Approve names before merge |
| 8 | Runtime network scope | allow PyPI + GitHub at first run (extends rule 1) / ship Python + wheels in a ~0.5 GB dmg | M2-M3 | Allow, pinned by `uv.lock` hashes |
| 9 | Signing key holder | one release Mac / CI secret | M5 | One Mac + encrypted backup |
| 10 | ffmpeg | drop (AVFoundation) / bundle LGPL build | M4 | Drop; webm/mkv imports need user-installed ffmpeg |
| 11 | Default diarizer after 3.5 | keep community-1 torch / switch to the passing engine | Checkpoint B | Switch only if acceptance passes on the vi set |
| 12 | Fixture donation | which ≥ 10 min real meetings may be copied out and hand-labelled | Phase 0, 3.2, 5.2 | 3 meetings: vi-heavy, en, code-switched |

---

## 6. Out of scope / rejected

| Item | Reason |
|---|---|
| Go or Rust rewrite of the pipeline | > 90 % of time in native kernels; gain ~1-5 % for 4-8 weeks plus quality risk (`native-backend.md`) |
| Swift-native rewrite (option D: WhisperKit/whisper.cpp + FluidAudio, no Python) | Deferred, not rejected: a packaging win (−1.4 GB env), not speed; breaks the frozen contract; revisit only if install size becomes the main goal |
| Design C: MLX streaming Whisper (WhisperLiveKit / SimulStreaming) | Continuous GPU load during calls, draft text only, no vi/code-switch evidence (`realtime.md` section 3) |
| Design B: WhisperKit live captions | Only if captions are still wanted after A ships and T1 passes |
| DiariZen | Best open DER, but weights CC-BY-NC-4.0 and a CUDA-pinned stack |
| NVIDIA Sortformer 4spk / Nemotron-3 | 4-speaker cap / NVIDIA-only NeMo runtime |
| Rev reverb-diarization, Picovoice Falcon | Gated and non-commercial / proprietary |
| Parakeet ASR | No Vietnamese |
| whisper.cpp instead of mlx-whisper | Equal or slower on Mac [B]; same kernels class |
| PhoWhisper switch | A quality track, not speed; separate study (`phowhisper-mlx.md`) |
| Live polish with qwen3:4b during recording, token-level streaming correction, MLX-LM inside the worker | RAM (≈ 3 GB) next to a call; flicker; second LLM runtime against rule 2 |
| Whisper style-prompt as "polish" | Changes the authoritative transcript; separate ASR experiment |
| Frozen Python bundle (PyInstaller), Homebrew cask, `curl \| sh` installer | 2-3 weeks and ~1.5 GB per update without signing benefit; cask brings back Homebrew + quarantine; not one click |
| Notarization / Developer ID | No Apple Developer account (user decision) |
| Apple SpeechAnalyzer | macOS 26 only |
| Cloud ASR, diarization or LLM | AGENTS rules 1-2 |

---

## 7. Measurements (W1)

All runs: M1 Pro 16 GB, on battery, Ollama models not resident, summaries skipped, pipeline priority "low", one
job at a time. **Every run below ended under memory pressure "warn"** (started "normal" except the 2 min smoke;
swap used ~17-19 GB), so these are "typical", not "clean", numbers. Synthetic `say` fixtures only.

Mic voice check verdicts (no pipeline run): 2 min and 12 min single voice → one voice (17/17, 48/48 windows);
10 min with a second person on the mic → several voices (full path); 10 min with speaker bleed → one voice
(47/48 windows, bleed excluded).

`pipeline_bench.py run <12 min, 1 local voice, 2 remote> --set mic_voice_check=true|false`, 2 runs each (medians):

| | diarize | transcribe | wall | peak RSS | WER all (mic) | DER (collar 0 / 0.25) | mic labels |
|---|---|---|---|---|---|---|---|
| check off (today) | 104.9 s | 171.5 s | 288.1 s | 1.34 GB | 6.88 % (12.55 %) | 5.3 % / 0.5 % | Me |
| check on | 60.6 s (**-42 %**) | 187.7 s | 260.0 s (**-10 %**) | 1.41 GB | 7.49 % (13.72 %) | 4.4 % / 0.3 % | Me |

2 min smoke (1 run each, warn): diarize 26.9 → 21.5 s, WER identical, DER 4.6 → 4.1 %.

- Acceptance "diarize ≥ 35 % faster" passes on the 12 min fixture (60 min not run: pressure).
- WER is deterministic across repeats. The +0.61 pp is one whisper hallucination: a 0.37 s segment at the end of
  a VAD-bounded block decoded as 20 words of YouTube outro ("Cảm ơn các bạn đã theo dõi ... lalaschool"); the
  phrase filter (`domain/segments.py:is_hallucination`) misses it because the block is long and the text is longer
  than the phrase + 20 chars. Excluding that sentence on both sides, the skip path has fewer mic errors than today (167 vs 175 of
  1,028 words). Follow-up: reject segments whose word rate is impossible (> ~8 words/s) when they contain a known
  phrase; re-measure before calling the WER guard met. **Done in W2 (section 8): guard met.**
- Transcribe +16 s: VAD gives more, shorter mic turns (75 vs 56) than pyannote, so more whisper calls; 1.2 (one
  encoder pass) attacks exactly this per-call floor.

## 8. Measurements (W2: hallucination filter + 1.2 single encoder pass)

Same machine and fixture (12 min, 1 local voice, 2 remote, `mic_voice_check` on = default), on battery (57 % ->
34 %), pressure "warn" at every run (some started "normal"), swap ~17-19 GB, Ollama models not resident, summaries
skipped, nice 10 + utility QoS, one job at a time. "before" = e372e15 (W1 head), "after" = c757776 (both changes),
`--repeat 2` each, medians (repeats within 1 %):

| | diarize | transcribe | wall | peak RSS | MLX peak | WER all (mic / system) | DER (c0 / c0.25) |
|---|---|---|---|---|---|---|---|
| before | 58.4 s | 186.4 s | 256.1 s | 1.51 GB | 1.25 GB | 7.49 % (13.72 % / 0.54 %) | 4.45 % / 0.33 % |
| after | 59.3 s | 133.2 s (**-29 %**) | 203.9 s (**-20 %**) | 1.52 GB | 1.25 GB | 6.41 % (11.67 % / 0.54 %) | 4.45 % / 0.33 % |

- Transcript diff before -> after: exactly one segment removed, the 0.37 s / 21-word outro ("Cảm ơn các bạn đã theo
  dõi và ủng hộ cho kênh lalaschool Để không bỏ lỡ những video hấp dẫn"); every other segment's text, timing and
  language is identical (encoder reuse changes no output). With it gone the mic-skip path beats W1's full path on
  WER (6.41 % vs 6.88 % all, 11.67 % vs 12.55 % mic), so the 1.1 WER guard is met.
- Filter (`domain/hallucination.py`): known vi/en phrases match ignoring case, punctuation and spaces
  ("lalaschool", "amara.org" never matched before); a segment with a phrase is dropped when it is little more than
  the phrase, the block is < 8 s, phrases cover >= 50 % of its letters, or its words exceed 8 per second of
  whisper's raw segment time; long one-word loops are dropped; without a phrase only > 15 words/s in < 1 s from an
  unsure window (avg logprob < -0.8 or no-speech > 0.5). Unit tests hold real speech that contains the phrases.
- 1.2 acceptance: text identical (pass), language identical (pass), transcribe >= 25 % faster (pass, -29 % on
  12 min; 60 min not run: battery). Live chunk p50 not re-measured.
- Diarize did not change (no code change there). A first "before" pair run from a bare git worktree fell back to
  clustering (no `.env`/`models` there; diarize 12 s, DER 4.1 %) and was discarded (`w2-before-nopyannote-invalid`
  in results.jsonl).

## 9. Measurements (W3: diarization engines, keep-warm)

M1 Pro 16 GB, **on AC**, nice 10 + utility QoS, one heavy job at a time, Ollama models not resident. Waited 10 min
for "normal" pressure before the first run and never got a clean run: every row is **warn** (`--allow-warn`;
some runs started "normal"), swap ~17-19 GB used. Synthetic `say` fixtures only (no Vietnamese real meetings yet).
Full tables and the threshold sweep: `diarization-alternatives.md` section 7.

`diar_bench.py run <fixture> --engine pyannote|sherpa-onnx --repeat 2` (diarize stage only, medians; DER and speaker
counts identical across repeats):

| Fixture | Engine | Time (load + diarize) | DER c0 / c0.25 | Speakers hyp/ref | Peak RSS |
|---|---|---|---|---|---|
| 12 min, 1 local + 2 remote | pyannote community-1 (MPS) | 62.4 s | 4.2 % / 0.2 % | 3/3 | 0.73 GB |
| | sherpa-onnx (CPU, thr 0.5) | 68.0 s | 4.8 % / 0.4 % | 3/3 | 0.70 GB |
| 12 min, 2 local + 2 remote | pyannote | 113.6 s | 6.0 % / 1.6 % | 4/4 | 0.68 GB |
| | sherpa | 130.2 s | 9.9 % / 5.0 % | 5/4 | 0.60 GB |
| 12 min, bleed | pyannote | 64.5 s | 4.6 % / 0.3 % | 3/3 | 0.84 GB |
| | sherpa | 69.2 s | 6.6 % / 1.7 % | 4/3 | 0.64 GB |
| 60 min, 1 local + 3 remote | pyannote | 286.3 s | 5.2 % / 1.0 % | 4/4 | 1.18 GB |
| | sherpa | 353.5 s | 15.5 % / 10.8 % | 8/4 | 1.70 GB |

- Threshold 0.9 (1 run each): sherpa DER 4.8 / 7.7 / 5.6 / 7.2 %, speakers right on 3 of 4; same speed.
- Diarize on 60 min is now 274 s with the mic check (target M1 <= 500 s met on synthetic audio; M2 <= 150 s needs
  a ~2x faster engine: sherpa-onnx on CPU is not it, FluidAudio/ANE (3.4) is the next candidate).
- Peak RSS is process RSS; pyannote's MPS buffers are partly outside it. Swap deltas under warn were noise.

Keep-warm (Phase 4 "to measure"), `pipeline_bench.py run <12 min> --jobs 2 --set keep_models_warm=false|auto|true`
(two queued jobs in one process with one model cache, as the worker; 1 run each, warn):

| keep_models_warm | job 1 | job 2 | peak RSS | MLX peak | swap delta | swap-outs |
|---|---|---|---|---|---|---|
| false | 199.1 s | 188.1 s | 1.40 GB | 1.25 GB | +905 MB | 5.3 GB |
| auto | 200.8 s | 187.1 s | 1.58 GB | 1.25 GB | +329 MB | 2.6 GB |
| true | 197.2 s | 185.5 s | 1.29 GB | 1.25 GB | +710 MB | 3.4 GB |

- Job 2 is 11-13 s faster than job 1 in every mode, including `false` (warm imports and file cache), so the
  keep-warm gain itself is <= 3 s here; WER/DER identical. Under "warn" `auto` releases like `false` by design, so
  its real gain needs "normal" pressure, which this Mac did not reach. Single runs: differences are within noise.


---

## 10. Second-Mac lab and inference-tuning backlog (added 2026-10-25)

**Why this section:** sections 1-9 are the product plan. Section 10 adds (a) a second Mac used as a clean measuring
bench, (b) a measure-first method for every experiment, and (c) a backlog of experiments **not yet in this plan**,
each mapped to an existing task so nothing is duplicated. Goals stay as decided: learning-first, deliverable = a
winning, shipped configuration, ~10+ weeks at a few hours per week, no training or finetuning.

Labels as above, plus **[idea]** (proposed here, no evidence yet) and **[?]** (unverified on macOS).

### 10.1 Lab machine and why it matters

| | Dev Mac (this plan so far) | Lab Mac |
|---|---|---|
| Chip | M1 Pro, 10 CPU (8P+2E), 16 GPU cores, ~200 GB/s | base M5, 10 CPU (4 super + 6 efficiency), 10 GPU cores with Neural Accelerators, ~153 GB/s |
| RAM | 16 GB, pressure "warn", 16-20 GB swap | 16 GB |
| Access | local | SSH, key-only, restricted key, agents have no sudo; a copy of the repo lives outside this checkout |

- Section 9 never reached a "normal" pressure run on the dev Mac, so **task 0.5 (clean vs warn baseline) is still
  open**. A lab Mac without a daily workload can produce the clean baseline, and the dev Mac keeps producing the
  realistic "typical" one.
- Base M5 has **lower memory bandwidth than M1 Pro**, so decode (bandwidth-bound) may not be faster there; prefill
  (compute-bound) may be. Compare chips per stage, never assume "newer = faster".
- First lab data point [local, M5]: `summary_bench` with `qwen3:4b`: tasks 9/13, decisions 2/4, questions 4/4,
  5.0-33.7 s per case. No dev-Mac number exists to compare with yet.
- The target release hardware also includes fanless MacBook Air and 8 GB models, which we cannot test. Mark
  those tiers **unverified**; simulate memory with a RAM ballast on the lab Mac only (10.5, M9).

### 10.2 Method (applies to every experiment below)

1. **One question, one number.** Primary metric N1 = post-Stop wall time of a 1 h meeting on a 16 GB Mac
   (targets: section 1). Secondary: N2 time to first visible transcript after Stop, N3 peak RSS + swap + pressure,
   N4 energy and thermal state (macmon, `pmset -g therm`).
2. **Measure the untouched baseline first.** A rewrite or new runtime must first match the old one before it can
   replace it (same inputs, same flags).
3. **Ask what the hardware waits on before asking how to speed it up.** Per stage: host time vs GPU busy time,
   time blocked on swap, number of sync points. Unified memory means "GPU waiting" can be "waiting for RAM".
4. **Every cause needs countable evidence** (kernel/dispatch count, sync count, page-outs, tokens spent), not "probably".
5. **One change at a time, behind an off switch**, then an ablation table. New switches for experiments stay
   **bench-only** (env or `pipeline_bench.py --set`), not public `config.toml` keys (AGENTS rule 6; decision 7).
6. **Quality gate before speed claims:** identical text/JSON at temperature 0 where the change should not alter
   output; otherwise WER / DER / KLD within the thresholds of section 1. Also compare "alone vs under load"
   (ballast, heat) against a reference pass. Log wrong turns too.

Provenance of the method: the public write-ups of two serving projects, `vieneu-tts-lite` and
`zipformer-asr-lite` (github.com/dotieuthien), which use exactly this loop (baseline, profile, evidence, one change,
quality gate, ablation). They target NVIDIA servers with many users; take the method, not the numbers.

### 10.3 What is already covered (do not redo)

| Idea | Already in this plan |
|---|---|
| Harness, per-stage time, peak RSS, swap, pressure, run labels | 0.1, 0.4 (`pipeline/bench/pipeline_bench.py`) |
| Clean vs warn baseline | 0.5, open |
| Transcribe while the meeting is running; reuse partials at Stop | Phase 5 live A (`live_transcribe`, `live_reuse`), default off; T2 pending |
| Skip redundant mic diarization; one encoder pass per block | 1.1, 1.2 (built, measured) |
| Faster diarizer on the Neural Engine | 3.4 FluidAudio (default) |
| Unload under pressure, adaptive keep-warm | 2.2, Phase 4 |
| KV-cache size at `num_ctx` 12288 vs chunking; smaller summary models | 2.4, 2.5 (open) |
| Hallucination guard | `domain/hallucination.py` (W2) |

### 10.4 Experiment backlog (new)

Priority: **A** first (cheap, no behaviour change), **B** likely wins, **C** structural, **D** learning.

#### Measurement additions (A)

| ID | Experiment | How on macOS | Pass / output |
|---|---|---|---|
| X1 | GIL / Python-overhead probe: a thread sleeps 2 ms repeatedly, records lateness | thread in the bench process | Python overhead per stage; decides whether any rewrite is even worth discussing (R1) |
| X2 | Host time vs GPU time per region, with a verdict (waits on GPU / CPU-bound / GPU-bound) | `perf_counter` + `mx.eval` at stage edges, GPU busy from macmon | each stage labelled |
| X3 | Latency decomposition `t = a + b * audio_seconds` per stage | 5+ audio lengths, regression | `a` = load/compile cost, `b` = real throughput |
| X4 | Run gating: wait for GPU idle, normal pressure, nominal thermal; record thermal and power source per run | extend 0.4 with macmon, `pmset -g therm` | every row carries its conditions |
| X5 | Reference pass: each block decoded alone at idle with fp16 as the reference; later runs diffed against it | `asr_bench.py` | text identical or WER delta reported |
| X6 | Worker health snapshot (RSS, `mx.get_active/peak/cache_memory`, queue depth) and a stall watchdog that dumps all thread stacks | `faulthandler.dump_traceback_later`, extra `worker` event | a hang leaves a log |
| X7 | Sweep summary prompt length 1k to 12k tokens with the synthetic length distribution | Ollama `prompt_eval_duration` / `eval_duration`; try guidellm or llama-benchy before writing anything [?] | prefill speed vs context curve |
| X8 | Sleep guard so a long run is never cut by system sleep | `caffeinate -dims` | no aborted runs |

#### Transcribe (B)

| ID | Experiment | How on macOS | Pass |
|---|---|---|---|
| X9 | Cap decode tokens by block duration so a missed end-of-text cannot babble | `max_tokens ~ k * seconds` in the transcriber | less wasted time, WER unchanged; complements the phrase filter |
| X10 | VAD `min_silence` sweep (200-800 ms) | settings sweep | WER at block boundaries, number of blocks, total time |
| X11 | Overlapped windows, keep the middle of each, vs today's VAD blocks | live/offline chunker | WER at seams not worse |
| X12 | Batch several blocks per decode call (1/2/4/8) | `mlx_whisper` or a batched variant [?] | total time down, peak RSS inside budget, text unchanged |
| X13 | `mx.compile` on the decoder step | eager vs compiled | tok/s up, text identical [?] |
| X14 | Audit sync points per token (`.item()`, `np.array`, `mx.eval`), try `mx.async_eval` | code audit + counts | fewer syncs, same text |
| X15 | Bucket input lengths to avoid recompiling kernels | pad to fixed sizes | second call not slower than first |
| X16 | Encoder on the Neural Engine (Core ML, as WhisperKit already does for live captions) and decoder on GPU, overlapped across blocks | WhisperKit helper that exists in the app | total time, quality; whisper.cpp stays out of scope (section 6) [?] |

#### Summarize (B/C)

| ID | Experiment | How on macOS | Pass |
|---|---|---|---|
| X17 | KV memory math: `2 * layers * kv_heads * head_dim * 2 bytes` per token, from the model's real config | read config, compare with measured RSS at `num_ctx` 4096/8192/12288 | formula matches measurement (qwen3:4b: check the config, do not trust memory) |
| X18 | KV cache quantization (q8_0) | Ollama / llama.cpp setting [?] | RAM down, checklist (9/13, 2/4, 4/4) not worse |
| X19 | Identical prefix (system prompt + schema) across chunks so the server can reuse its prompt cache | measure `prompt_eval_count` on chunk 2+ [?] | later chunks prefill less |
| X20 | Cost of JSON-schema constrained decoding and rate of invalid JSON / retries | with and without `format` | tok/s, retries |
| X21 | Thinking tokens spent by qwen3 and the effect of disabling them | count tokens | fewer tokens, quality unchanged |
| X22 | Chunk at speaker-turn or topic boundaries instead of 9000 characters; summarize leaves then roll up | `summarize_meeting.py` experiment | checklist not worse, time not worse |
| X23 | Start summarizing the first chunks while later transcription runs | bench only | only kept if GPU contention does not erase the gain |
| X24 | Speculative decoding with a small draft model | llama.cpp [?] | gain depends on content; may be negative on Apple Silicon |
| X25 | Runtime comparison: Ollama vs llama.cpp vs MLX-LM | `llama-bench`, `mlx_lm` | **lab comparison only**: AGENTS rule 2 requires Ollama for summaries and section 6 rejects MLX-LM inside the worker; adopting anything else needs an explicit rule change |
| X26 | Quantization Pareto: Q4_K_M / imatrix, MLX 4/8-bit, AWQ/DWQ if the installed mlx-lm has them [?] | `llama-perplexity --kl-divergence` vs bf16 | one chart: quality vs speed vs RAM |

#### Orchestration and memory (C)

| ID | Experiment | How on macOS | Pass |
|---|---|---|---|
| X27 | Reservation-based admission: before loading a stage, reserve `weights + KV + activations`; defer if it does not fit | extend the existing memory gate | no unexpected swap on the 60 min fixture |
| X28 | Queue by audio seconds waiting (not job count); a short job is not blocked behind a long one | `JobQueue` experiment | short job latency with a long job ahead |
| X29 | Warm-up with the worst case at start (longest block, largest summary chunk) | bench | the real RAM ceiling is known before serving |
| X30 | Release cache above a threshold of real memory use | `mx.clear_cache`, `mx.set_cache_limit`; extends 2.3 | retained RAM close to needed RAM, speed unchanged |
| X31 | Cold vs warm model load (page cache) for whisper and the LLM | cold needs a way to evict file cache without sudo [?] | decides keep-alive and stage order with numbers |
| X32 | 8 GB simulation with a RAM ballast; reduced-mode behaviour | ballast script or `memory_pressure` options [?]; lab Mac only | reduced mode completes, output unchanged vs reference |
| X33 | Worker thread QoS / priority (avoid efficiency cores) | `taskpolicy`, `Process.qualityOfService` [?] | wall time, no UI impact |
| X34 | Overlap stages that use different units (diarize on ANE during transcribe on GPU) and measure contention | bench only | total time down without more swap |

#### Learning track (D)

| ID | Experiment | Why |
|---|---|---|
| L1 | Bandwidth roofline: measured tok/s divided by (bandwidth / model bytes) for both Macs | one number for "how far from the physical limit" |
| L2 | A tiny decode loop in C with Accelerate | see where Python/MLX overhead sits |
| L3 | Own whisper decode loop in MLX, compared with `mlx-whisper` | if equal, speed comes from design, not our code |
| L4 | One small kernel with `mx.fast.metal_kernel` [?] | understand Metal directly |
| L5 | Two-Mac model split (exo-style) | learning only; the shipped app cannot depend on a second Mac. Do not run any tool that raises `iogpu.wired_limit_mb` on a 16 GB machine |
| L6 | Power matrix: AC / battery / Low Power Mode | defaults for Air and battery users |

### 10.5 Suggested order (fits the W-plan in section 4)

| When | Work | Exit check |
|---|---|---|
| W1 | 0.5 baseline on lab Mac (clean) and dev Mac (typical); X1, X2, X3, X4 | stage table with host/GPU split and `a + b*s` |
| W2 | X17, X7, X29, X31, L1 | RAM and bandwidth explained with numbers |
| W3 | X9, X10, X11, X5 | transcribe seams and runaway decodes |
| W4 | X20, X21, X18, X19 | hidden costs of the summary stage |
| W5 | X12, X13, X14, X15 | decode efficiency, one change at a time |
| W6 | X27, X28, X32, X33 | 8 GB reduced mode and admission control |
| W7 | X26, X25 (lab only), X16 | quantization Pareto, runtime and ANE comparison |
| W8+ | X22, X23, X34, learning track, final Pareto of quality / speed / RAM | go/no-go on what ships |

Order will change with the W1 numbers: if a stage turns out to be swap-bound, memory items move first.

### 10.6 Not doing

W4A4 or hand-written CUDA-style kernels, self-quantizing models, forking whisper.cpp, any cloud service, and any
experiment that needs the lab Mac for the shipped app. Consistent with section 6.

### 10.7 Open questions and decisions

- Unknown: whether guidellm works against Ollama's OpenAI-compatible endpoint (X7); how to build a RAM ballast
  reliably without sudo (X32); how to evict file cache without sudo (X31); whether `mx.compile` helps the decode
  step (X13); whether the installed mlx-lm offers AWQ/DWQ (X26); the real qwen3:4b config for X17.
- Decisions for the user: (1) which real meetings go into the fixture set (decision 12, unchanged); (2) whether
  X25 may ever lead to a change of AGENTS rule 2 (default: no); (3) approve any new public config key that comes out
  of a winning experiment (decision 7).
