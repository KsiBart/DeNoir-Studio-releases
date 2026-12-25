# MLX video engine (plan mlx-q8)

> Applies to DeNoir-Studio at 221048e (origin/main), checked 2026-12-24. If the code disagrees with this page, the code wins and the page needs fixing.

## Read this when

- You change anything under `atelier/engines/mlx_video/`, or `_mlx_start`, `_mlx_pipes`, `_clip_mlx` in `atelier/engines/ltx_video.py`.
- A low-memory video looks or sounds wrong, ignores the prompt, or differs from the full path.
- A video shows "Loading model · using the slower low-memory engine".
- "Preparing the video model for this Mac (first time only)" appears again, or fails for lack of disk space.
- You upgrade `diffusers`, `transformers`, `torch` or `mflux` (which brings `mlx`).
- You update the vendored `ltx-core-mlx` code.
- You want to run one of the `scripts/mlx_video_*` benchmarks.

Which plan a job gets (`memory.low_plan`, `plan_gb`, `clip_cap`) belongs to [memory guard and low-memory mode](./memory-guard-and-low-memory-mode.md). Joining clips belongs to [video engine and long video](./video-engine-and-long-video.md).

## How it works

`ltx_video.Engine.run` uses this path when the plan name starts with `mlx` and `_mlx_start` succeeds. Otherwise the same job runs on PyTorch (`_pipes`, with block streaming when a low-memory plan applies).

| Step of one clip | Runs on |
|---|---|
| Prompt: Gemma-4 text encoder and text connectors | MLX (`text.encode`) |
| Schedule, conditioning, latent packing, RoPE coordinates, long-video sound tail (`SoundScheduler`) | diffusers |
| Start image, long-video tail and anchor into latents (video VAE **encoder**) | torch, `_vae_encoder`, loaded only for such clips |
| Denoising transformer | MLX, called through diffusers as `pipe.transformer.forward` |
| x2 latent upsample, draft preview, video and audio decode | MLX (`decode.py`) |
| Writing the MP4 | `diffusers.utils.encode_video` |

`_mlx_pipes` builds the diffusers pipelines around models on the meta device (no weights, only configs; the VAEs hold their latent statistics). `_on_mps` pins `_execution_device`, because diffusers would otherwise read the device off the empty modules.

```
prepare files (first use) -> weightless pipelines
text.encode (encoder streams, is freed; connectors load, run, are freed)
_settle: wait for macOS to take the memory back (about 3 s late)
Streamer: N blocks resident, the rest read per step
draft -> preview -> upsample -> refine          (fast=True: one stage, no preview or upsample)
finally: remove stand-ins, free streamer and prompt, restore MLX limits
sound decode -> picture decode in chunks -> MP4
```

The order is the memory design: the text encoder is gone before the transformer loads, and the full decode (sound, then picture) starts only after the streamer is freed. The one overlap is between the draft and refine stages: the preview's video decoder, then the upsampler, are each loaded beside the streamer's resident blocks and freed again. Keep this order.

What each module does:

- `transformer.py`: fills ltx-core-mlx's `LTXModel` from the installed diffusers files. `rename` (tables `TOP`, `INNER`) maps keys, `skeleton` demands an exact key set, `forward` reproduces diffusers' semantics (timestep scaling, cross-modality timesteps, coordinates, per-token timesteps for image to video), `TorchShim` + `install` make it callable from the pipeline, `predicate` says which layers are quantized. `load` (whole model resident) is used by tests and the bench script, not by the app. Guided and masked paths raise `NotImplementedError`.
- `blocks.py`: `export` writes `top.safetensors` plus one quantized file per block. `Streamer` keeps blocks `[0, resident)` loaded and reads the others two ahead with `mx.async_eval`. The set is fixed because every step reads all blocks in the same order, the worst case for a least-recently-used cache. `resident_for` sizes the set.
- `prequant.py`: `ensure` writes and validates the prepared folders for two `Part`s, `TRANSFORMER` and `TEXT`. It imports no framework at module level, so `models.prepared` can read `MODEL_PARTS` cheaply.
- `text.py`: `Gemma` streams the text tower layer by layer, on the prompt's tokens only (left padding is never seen by real tokens). `connectors` + `connect` port `LTX2TextConnectors`. `encode` is the app's entry. `prompt_embeds` serves the text bench script; `ConnectorsShim` serves that script and the tests.
- `decode.py`: builds the decoders from the installed `config.json` files (an unsupported config raises), maps names and conv layouts in `_load` / `_layout`, and reproduces diffusers' tiled, framewise decode. It also **overrides** parts of the vendored code: `UpSample1d`, `Vocoder`, `BigVGAN`, and `_forward` in place of `VideoDecoder.decode`.
- `vendor/`: third-party model code (see the update recipe).
- `atelier/engines/stream.py`: `index` (safetensors header reader) and `_Files` are shared with this engine, and `text.Gemma` reads the installed bf16 layers through `MLXUnits` when it has no prepared folder (export, tests, benchmarks). `MLXUnits` also serves Qwen-Image low-memory mode. `TorchModel` is the torch `stream` fallback.

Weights come from the files the app already installs; nothing extra is downloaded and no conversion ships with the app.

### Prepared files

- Location: `<models folder>/mlx-video/ltx-2.5-transformer-q8/` and `.../ltx-2.5-text-encoder-q8/`, each with `manifest.json`.
- Size: about 18.8 GB and 10.8 GB (measured, `docs/MLX_VIDEO.md`). Before writing, `ensure` wants `source bytes x Part.size[quant] + 2 GB` free.
- Writing goes to `.<name>.partial`, then one rename. Any exception, Cancel included, removes the partial folder.
- Rebuilt when `current` is false: the manifest is missing or differs in `format`, `source`, `quant`, `bits` or `blocks`, the file set differs, or a file size differs. File contents are not hashed.
- `source_hash` covers the part's `*.safetensors` and `config.json` by name, size, and the Hugging Face blob name for a symlink (else the modified time).
- They count in the model's shown size and are deleted with it (`models.prepared`, `models.remove`).

### How many blocks stay in memory

`resident = (budget - other - activations - 3 x block) // block`, clamped to `0..layers` (`blocks.resident_for`, called in `_clip_mlx`):

- `budget` = `memory.cap_mlx()`, or `memory.usable()` if that returns None.
- `other` = the process footprint now plus the size of `top.safetensors`.
- `activations` = `(4.5 + 0.6 x max(0, seconds - 5)) GB x width x height / (1280 x 704)` (`ACTIVATIONS_GB`); a clip with a `tail` adds `memory.CONDITION_S` (7) to `seconds`.
- `block` = the size of `block00.safetensors` (about 0.39 GB); `layers` = the number of `block*.safetensors`.

The MLX cache is limited to 1 GB during the steps and the resident set is wired. The count changes speed, not the result. The app log prints `video on MLX: N of M blocks resident, ...`.

The decoder gets `max(0.5, (budget - footprint - DECODER_GB) / GB)` GB of MLX cache (`DECODER_GB` = 5.5). Less cache means lower memory and a much slower decode.

### Which failures fall back

| Where it fails | Result |
|---|---|
| Importing `blocks`, `decode`, `prequant`, `text` in `_mlx_start` | torch, and `memory.MLX_VIDEO = False` until the app restarts |
| `prequant.NoSpace` | torch for **this video only** |
| Any other exception while preparing files or building the pipelines | torch, and `MLX_VIDEO = False` |
| `jobs.Cancelled` | the job stops, no fallback |
| Anything inside `_clip_mlx` (prompt, steps, upsample, decode) | the job fails, no fallback. A `RuntimeError` containing "out of memory", "malloc" or "resource limit" becomes `NO_MEMORY` only inside its `try` block (transformer load to refine); `text.encode` runs before that block and the decode after it |
| Draft preview | logged and ignored |

`memory.mlx_installed` (not `MLX_VIDEO`) decides whether a Mac fits the model at all. Keep it so: one failed start must not make later videos "too big".

## Map

| Path | Responsibility | Touch it when |
|---|---|---|
| `atelier/engines/ltx_video.py` | Entry: `run`, `_mlx_start`, `_mlx_pipes`, `_vae_encoder`, `_clip_mlx`, `draft_preview_mlx`; `QUANT`, `DECODER_GB`, `ACTIVATIONS_GB`, `PREPARE` | wiring, order, memory figures, fallback |
| `atelier/engines/mlx_video/prequant.py` | Prepared folders, `FORMAT`, manifest, disk check | the file layout or quantization changes |
| `atelier/engines/mlx_video/transformer.py` | Key map, forward semantics, shim | diffusers' transformer changes |
| `atelier/engines/mlx_video/blocks.py` | Export and streaming | speed or memory of the denoise steps |
| `atelier/engines/mlx_video/text.py` | Text encoder and connectors | prompt handling, `transformers` upgrades |
| `atelier/engines/mlx_video/decode.py` | Decoders, vocoder, upsampler, tiling | picture or sound differences |
| `atelier/engines/mlx_video/vendor/` | Copied `ltx-core-mlx` and `mlx-arsenal` code | updating upstream only |
| `atelier/engines/stream.py` | Weight reading; torch fallback | also affects Qwen-Image low-memory mode |
| `atelier/models.py` | `low_plans`, `seconds`, `drive_gb` of `ltx-2.5`; `prepared`, `remove` | measured figures change, a new prepared folder |
| `atelier/engines/memory.py` | `low_plan`, `plan_gb`, `CONDITION_S`, `MLX_VIDEO` | see the memory page |
| `tests/test_mlx_video*.py`, `tests/test_video_plans.py` | Parity, prepared files, fallback | every change here |
| `scripts/mlx_video_*` | Benchmarks, not part of the app | measuring |

## Invariants

1. **A change to what the prepared files hold raises `prequant.FORMAT`.** That includes: `transformer.rename` / `TOP` / `INNER`, either `predicate` (bits, group size, which layers), `blocks.export` / `text.export`, and vendored module names. The manifest probes `bits` for one 64-wide layer (and hard-codes them for the text encoder), so it misses most of these. `Streamer` applies the files with `model.update`, which in MLX rejects unknown names but does not notice a missing tensor or a changed shape, and `Streamer` adds no check of its own, so stale files can give wrong video without an error. `FORMAT` is shared: raising it rewrites both folders (about 30 GB) for every user. Check: `tests/test_mlx_video.py::test_prequant_rebuilds_only_when_needed` covers the mechanism only; the decision is yours.
2. **Weight maps stay strict.** `skeleton` and `connectors` compare the whole key set, `_load` checks every shape and every missing key, `MLXUnits.check` checks each on-the-fly Gemma layer. Do not loosen one to make a new model load; fix the map.
3. **The app runs q8 (`QUANT`), and the text encoder is never 4-bit.** A 4-bit encoder puts single tokens far off on long prompts (video-connector cosine 0.37 and 0.68, `docs/MLX_VIDEO.md`, "Step 2 · text"), so the prompt is followed badly. A 4-bit transformer moves faces and head motion further from torch (`docs/MLX_VIDEO.md`, step 1 table). `q4` and `mixed` exist for benchmarks. Save memory with fewer resident blocks, not fewer bits.
4. **Pass the start-picture CRF explicitly on MLX** (`image_crf` and `crf` = `LTX2_5_IMAGE_CRF`). With no torch text encoder diffusers would use 33. Check the `crf` and `start` lines in `run`.
5. **The `finally` of `_clip_mlx` must stay complete:** remove the `forward` stand-ins on `pipe.transformer` and `pipe.connectors`, drop the streamer and prompt, `mx.set_wired_limit(0)`, restore the cache limit, clear both caches. Otherwise the next job (also an image job) runs under these limits.
6. **Draft and refine both use `output_type="latent"`; nothing is decoded in full while the streamer is alive.** Free the preview decoder, upsampler and streamer where the code does now.
7. **A failed or cancelled MP4 is deleted** (`_removed_on_failure`). Keep `progress` inside the chunk loop: that is where Cancel works during decode.
8. **A new prepared folder is a `Part` listed in `MODEL_PARTS`.** `models.prepared` matches exact names from `Part.name` and `Part.quants` (plus `.partial`), so deletion can never take other files. Renaming a `Part` leaves the old folders on users' drives.
9. **Vendored code imports nothing by its original package name.** `tests/test_mlx_video.py::test_vendored_code_imports_without_the_git_packages` scans `vendor/`, `mlx_video/*.py` and `scripts/mlx_video_*.py`. `GemmaLanguageModel.load` / `.generate` raise on purpose: `mlx-lm` is not a dependency.
10. **Both licence files stay beside the vendored code** (`vendor/ltx_core_mlx/LICENSE`, MIT; `vendor/mlx_arsenal/LICENSE`, Apache-2.0) and `NOTICE.md` names the directory. The same test checks this.
11. **Sound decodes in float32** (`load_audio_decoder`, `load_vocoder` defaults). bfloat16 was measurably worse (docstrings of those two functions, `docs/MLX_VIDEO.md`, "Step 2 · decode").
12. **Tests never see the real models folder.** `tests/conftest.py` sets a temporary `ATELIER_HOME` before `atelier.config` is imported. A script of your own that deletes or writes models must set it too.

## Recipes

### Change the key map, quantization or export layout

1. Edit `transformer.py`, `text.py` or `blocks.py`.
2. Raise `FORMAT` in `prequant.py` (invariant 1).
3. If a part's size on disk changed, update its `size` factors in `prequant.py`, and `PREPARE` in `ltx_video.py` (the progress shares).
4. Run the tests in Verify, then a real clip.

The real clip: run the app from your checkout (`uv run atelier`), set Settings → Low-memory mode to **On**, generate a video.

Done when: tests pass, the next MLX job shows "Preparing the video model" once, the job after it does not, the log has no `the MLX video engine could not start`, and the clip matches the prompt.

### Change the memory figures

1. Measure with `scripts/mlx_video_app_check.py` (benchmark recipe below).
2. Change `ACTIVATIONS_GB` / `DECODER_GB` in `ltx_video.py` together with `low_plans` for `ltx-2.5` in `atelier/models.py` (and `CONDITION_S` in `memory.py` for later clips). The per-second 0.6 appears in both places.
3. Run `tests/test_video_plans.py`, `tests/test_low_memory.py`, `tests/test_fits.py`.

Done when: the tests pass and the measured peak per budget is at or under what you claim. Small Macs have only been simulated by capping budgets; say so.

### Update the vendored code

1. Note the pinned source in `vendor/__init__.py`: `ltx-core-mlx` 0.18.0, `packages/ltx-core-mlx` of `github.com/dgrauet/ltx-2-mlx` at commit `fb838fbdde30b8f93b6bdf27099528946181c524`; `mlx-arsenal` 0.19.0, `diffusion/timestep.py` only, unmodified.
2. Copy the same modules from the newer commit. Keep the licence files.
3. Redo local change 1: point absolute `ltx_core_mlx.` and `mlx_arsenal.diffusion` imports into `vendor/`.
4. Redo local change 2: `GemmaLanguageModel.load` and `.generate` in `text_encoders/gemma/encoders/base_encoder.py` raise `RuntimeError` instead of importing `mlx-lm`.
5. Re-read the overrides in `decode.py` (`UpSample1d`, `Vocoder`, `BigVGAN`, `_forward`) and `text.py` (`_Attention`): an upstream change to `VideoDecoder.decode` does not reach the app. Then grep for the vendored internals the port relies on: `_upsample_config`, `_resampler`, `_run_base_vocoder` (`decode.py`), `_output_block` (`transformer.py`), `_rotary_by_type` (`text.py`).
6. Update the commit and version in `vendor/__init__.py` and `NOTICE.md`; raise `FORMAT` if module names or quantized layers changed.

Done when: `tests/test_mlx_video*.py` pass with 0 skipped and a real clip looks and sounds right.

### Upgrade diffusers, transformers, torch or mflux

1. `diffusers` and `mflux` are pinned in `pyproject.toml`; `uv.lock` pins the rest, `mlx` included.
2. The MLX path leans on diffusers internals the tests do not run: pipelines with `text_encoder=None` and meta-device modules, `_execution_device`, replacing `.forward`, the arguments the pipelines pass to the transformer and connectors, `output_type="latent"`. (`encode_video` taking an iterator is covered, in `tests/test_video_plans.py`.)
3. Run Verify, then a real run with Low-memory mode **On**, text to video and image to video, Best and Fast.

Done when: all four clips finish and the log has `video on MLX:` lines with no `the MLX video engine could not start`.

### Run a benchmark script

Fix these machine-specific defaults first (edit the file for `mlx_video_run.sh`; for the Python scripts, pass the flag):

| Script | Replace |
|---|---|
| `scripts/mlx_video_run.sh` | `S=` (an old session scratch folder, also holds the GPU lock), `LOG=` (a fixed path to the app log; not the `LOG_NAME` variable), the `mem-ok.sh` line (a helper outside this repository; the run exits 3 without it, so delete the line) |
| `scripts/mlx_video_app_check.py` | `--out` |
| `scripts/mlx_video_bench.py` | `--out`; `--image` (default `ferry.png`) must exist in the run's uploads folder, `$D/home/uploads` under the runner |
| `scripts/mlx_video_decode_check.py` | `--dir` and `--clip`; needs `ffmpeg` |
| `scripts/mlx_video_text_bench.py` | `--out` |
| `scripts/mlx_video_compare.py` | nothing; all paths are arguments |

The steps below run the app check. `D` is any scratch folder you choose (`export D=<folder>`).

1. `uv sync` (the runner calls `.venv/bin/python` of its checkout).
2. Edit `mlx_video_run.sh` as above. `S` and `D` must exist before the run: the `mkdir` of the lock loops for ever without `S`, and the log redirect fails without `D`.
3. Point `LOG=` at today's log of your running app (the `logs` folder of its data folder). A wrong path silently disables the "owner busy" wait and the kill when the app starts a job.
4. The runner sets `ATELIER_HOME=$D/home`, so `mkdir -p "$D/home/models"` and link the installed Hugging Face cache (`<models folder>/hf`) to `$D/home/models/hf`. Link `hf` only, so prepared files land in the scratch home.
5. `D="$D" SCRIPT=mlx_video_app_check.py scripts/mlx_video_run.sh <name> <peak_gb> --budget 16 --out "$D/out"`

Done when: the runner prints `exit 0` and `available now ... GB`, and `$D/<name>.log` has a `RESULT` line.

Maintainer-local notes are kept outside this repository.

## Gotchas

- **Your change "works" but nothing changed** -> an import or setup error in `_mlx_start` fell back to torch without failing the job -> search the log for `the MLX video engine could not start`; restart the app, since `MLX_VIDEO` stays False. (code)
- **Green test run, MLX tests never ran** -> the three `test_mlx_video*.py` files and two tests in `test_video_plans.py` skip without `mlx.core` -> run with `-rs` and require 0 skipped. (code)
- **Wrong conv transpose after renaming a module** -> `_layout` recognizes `ConvTranspose1d` by `.ups.` in the MLX name -> keep the name or extend `_layout`. (code)
- **MLX and torch clips differ pixel by pixel** -> small rounding differences grow over the steps (q8 against torch: PSNR about 23 to 32 dB depending on the scene, `docs/MLX_VIDEO.md`) -> compare single steps by cosine (`mlx_video_bench.py --engine torch --capture <dir>`, then `--onestep <dir>`), judge clips by eye and sheet. (code)
- **Out of memory just after the prompt** -> freed Metal memory returns to macOS late -> keep `_settle(before)` between `text.encode` and the `Streamer`. (code)
- **Videos ignore the prompt on the torch fallback** -> buffers such as Gemma's `layer_scalar` were not loaded -> `TorchModel` must load buffers as well as parameters. (code)
- **Full drive, then the fallback runs short of memory** -> after `NoSpace` the job's memory wait was computed for the 7 GB MLX plan, while torch `stream` takes 18 GB -> free disk space; this gap is open in the code. (code)
- **Streaming looks free on a big Mac** -> macOS keeps the files cached -> estimate from bytes read per clip (`Model.drive_gb`) divided by drive speed, as `models.estimate` does with `DRIVE_GBPS`. (code)
- **Decode several times slower than torch** -> the MLX cache is capped to the budget -> expected; `decode_video`'s docstring has the figures. Set the cache from the job's budget, never from total RAM. (code)
- **The torch `stream` plan looks redundant** -> it is the fallback for when MLX cannot start -> do not remove it. (code)

## Verify

```sh
uv run pytest -rs tests/test_mlx_video.py tests/test_mlx_video_decode.py tests/test_mlx_video_text.py tests/test_video_plans.py
```

Expected at 221048e: 24 passed, 0 skipped, a few seconds, no model weights and no GPU.

How they compare with torch without real weights: each parity test builds a tiny random model with the diffusers or transformers class, saves it in the installed folder layout, loads it into the MLX port, and runs both on the CPU.

| Part | Criterion |
|---|---|
| Transformer (text and per-token image timesteps) | cosine > 0.999 |
| Streamed from prepared files vs resident q8 | identical arrays |
| Video decoder with tiling | pixels within 1 |
| Audio decoder + vocoder | mel cosine > 0.9999, waveform SNR > 90 dB |
| Latent upsampler | cosine > 0.9999 |
| Text encoder + connectors | cosine > 0.999 (bf16), > 0.97 (q8 smoke check) |

**What they do not cover:** `_mlx_pipes`, `_clip_mlx`, the sizing of resident blocks, real weights. A change there is verified only by a real clip: Settings → Low-memory mode **On** forces this plan on any Mac with `mlx` installed. Tell the user if you did not run one.

## Related

- [Memory guard and low-memory mode](./memory-guard-and-low-memory-mode.md): plan choice and budgets.
- [Video engine and long video](./video-engine-and-long-video.md): the torch path, clip joining.
- [Model catalogue and downloads](./model-catalog-and-downloads.md): install, size, removal.
- [Job queue and engine lifecycle](./job-queue-and-engine-lifecycle.md): progress, Cancel, unload.
- [Setup, tests and the verify loop](./setup-testing-and-verify-loop.md).
- [`docs/MLX_VIDEO.md`](../MLX_VIDEO.md): a lab record. **"Step 2 · wiring (2026-12-07)" describes the code as built** and holds the measured tables. Earlier sections are history: the plan table under "Step 2: what is left..." (`q8` / `q8-stream` / `q4-stream` names) and every "Left for wiring" list are stale.
- [`docs/ARCHITECTURE.md`](../ARCHITECTURE.md): the `atelier/engines/mlx_video/` row. [`docs/LOW_MEMORY.md`](../LOW_MEMORY.md): the torch `stream` plan.
- [`NOTICE.md`](../../NOTICE.md): licences.
