# Memory guard and low-memory mode

> Applies to DeNoir-Studio at 221048e (origin/main), checked 2026-12-25. If the code disagrees with this page, the code wins and the page needs fixing.

## Read this when

- You add or change a model, a `peak_gb`, a `low_plans` entry, a cache limit or a resolution/length range.
- You write or change an engine, or a job that loads more than one model.
- A job waits with "Waiting for memory", fails with "Not enough memory", or a model shows "Needs a Mac with N GB of memory".
- The app or the whole Mac freezes, dies without a traceback, or stays huge after Unload.
- You want to test low-memory mode or measure a figure.

## How it works

**Why a job can take the whole Mac down.** On Apple Silicon the GPU uses system RAM. PyTorch's own limit is 1.7 times the recommended working set, and an MLX memory limit is a guideline, not a wall (`docs/LOW_MEMORY.md`, "Method"). An overrun makes macOS run out of memory. So the protection is layered, and the early layers (refuse, plan, wait) matter most because they act before the weights load.

```
POST /api/jobs
  Queue.submit        memory.refusal(model)           400: cannot run on this Mac at all
  Queue._engine_run   memory.need(...)                bytes this job should find free
                      memory.over_own_cap -> engines.unload_idle     app stays under 50 % of RAM
                      Queue._wait_for_memory          only if the engine is not loaded (FaceFusion: always);
                                                      loops on memory.shortfall, max 600 s
  Engine.run          memory.low_plan(...)            full path, or one of model.low_plans
                      memory.cap_mlx / cap_torch      framework limit = memory.budget(...)
                      ... work ...
                      release_mlx / empty_torch_cache / free_torch_modules
```

All figures are GiB (`2**30`), measured as the process's physical footprint, the number Activity Monitor shows.

### Terms

| Term | Code (`atelier/engines/memory.py`) | Meaning |
|---|---|---|
| reserve | `reserve`, `RESERVE` | Left for macOS: `min(max(16 GB, 10 % of RAM), RAM // 4)` |
| usable | `usable` | What one job can hold on this Mac, a static figure: GPU working set (2/3 of RAM up to 36 GB, 3/4 above, or `iogpu.wired_limit_mb` when it is set above 0), at most RAM minus reserve. Picks plans and decides fit |
| budget | `budget` | What the engine may hold now: held + max(free + file cache, psutil `available`) - reserve, floor 8 GB (`MINIMUM`), ceiling the framework's working set. Becomes the MLX limit / torch fraction |
| need | `need` | What the queue waits for: full or plan peak (with size, length, LoRA, control), rounded up to whole GB, capped at RAM/2 - reserve from 64 GB, RAM - 2 x reserve below |
| shortfall | `shortfall` | `None` when `need` <= `available` - reserve, else the text the waiting job shows |
| fits | `fits` | Whether the model's smallest way of running fits `usable` (or is listed in `RUNS_ON_GB`). Only `image` and `video` kinds (`CHECKED_KINDS`) with a `peak_gb`; all others are `True` |
| refusal | `refusal` | `None`, or "<name> needs a Mac with N GB of memory or more" (`needs_gb`) |

| RAM GB | 8 | 16 | 24 | 32 | 36 | 48 | 64 | 128 | 256 |
|---|---|---|---|---|---|---|---|---|---|
| reserve | 2 | 4 | 6 | 8 | 9 | 12 | 16 | 16 | 25.6 |
| usable (default GPU limit) | 5.3 | 10.7 | 16 | 21.3 | 24 | 36 | 48 | 96 | 192 |

### The model's figures (`Model` in `atelier/models.py`)

| Field | Meaning |
|---|---|
| `peak_gb` | Full-path peak, load included: images up to 1 MP, video at its default length (LTX: 5 s, 1280x704) |
| `gb_per_mp` | Added per output megapixel above 1 (text to image, upscale) |
| `gb_per_s` | Added per second of clip above the default length (LTX: 2.8, from 72 GB at 5 s and 99.7 GB at 15 s) |
| `low_plans` | `(name, peak_gb, gb_per_mp[, gb_per_s])`, best quality first; measured like `peak_gb`. `()` = no low-memory path |
| `lora_peak_gb` | Measured peak at 1 MP with a LoRA baked in, when inside `peak_gb`'s margin. `full_need` then takes `max(peak_gb, lora_peak_gb)` and adds nothing; 0 = add the LoRA's GB |

`peak_gb = 0` means no wait figure worth the name and no fit check. Every figure is measured with a real GPU run (see Recipes), never estimated.

Plans in the catalogue today:

| Model | full `peak_gb` | `low_plans` |
|---|---|---|
| Qwen-Image 2.1, Turbo | 48 (+13/MP) | `q8` 14 (+0.3/MP), `stream` 7.5 (+0.1/MP) |
| LTX-2.5 | 72 (+2.8/s) | `mlx-q8` 7 (+0.6/s), `stream` 18 |
| SeedVR2 7B | 46 (+16/MP) | `q8` 17 (+5/MP), `q4` 13 (+5/MP), `tiled` 9 (+0.1/MP) |
| FLUX.2 klein 4B | 19 (+1.2/MP) | `q8` 16, `q4` 15 (+1.2/MP) |
| Z-Image | 24 (+0.8/MP) | `q8` 21 (+0.8/MP) |
| Z-Image Turbo, BiRefNet, FaceFusion | 38 (+0.7/MP), 10, 4 | none |

### How `low_plan` chooses

1. Drop plans named `mlx*` unless `mlx_video_ok()`.
2. No plans left, or Settings → Low-memory mode (`low_memory`) is `off`: full path (`None`).
3. `auto` and `full_need(...)` fits `usable()`: full path. `on` skips this test.
4. Otherwise the first plan whose `plan_gb + extra_gb + lora_gb` fits `usable()`.
5. None fits: the plan with the smallest figure. The job is not stopped here; `refusal`, the wait and the cap are what protect the Mac.
6. Upscale exceptions: if `tiled` was picked but does not fit either, return `q4` (it stops cleanly with "Not enough free memory"; `tiled` skips that check). If `q4` fits at `least_mp` (the output at x2), return `q4` and let the engine lower the factor.

`low_plan`'s `extra_gb` picks between plans only (an image edit: `mlx_image.EDIT_EXTRA_GB` = 3); `need` does not pass it. Naming trap: `need`'s own `extra_gb` is something else, the LoRA files, which it hands to `low_plan` as `lora_gb`.

### How each engine uses a plan

- `atelier/engines/mlx_image.py`: Qwen streams the text encoder for both plans, then `stream` streams the transformer, any other plan quantizes it (8-bit, or 4-bit when Settings → Image model precision is 4: the plan's name does not matter here); tiled VAE decode; cache `LOW_CACHE_GB` 1 instead of `CACHE_GB` 4. Non-Qwen models load with mflux `quantize=`: 4 for `q4` (or any plan when precision is 4), else 8, never below `Pipe.least_bits`. Their full path uses the precision setting.
- `atelier/engines/mlx_upscale.py`: `QUANTIZE` maps plan to bits; `tiled` also wraps the DiT and VAE and reports per tile. Full path holds the MLX cache to `need - WORKING_GB`.
- `atelier/engines/ltx_video.py`: a plan starting `mlx` runs `_mlx_start` / `_clip_mlx`; any other plan runs the torch streamed pipeline (`_streamed`). Engine internals: [mlx-video-low-memory-engine](./mlx-video-low-memory-engine.md).
- Turning the setting **On** is how to exercise the first plan on a large Mac. Every engine sets `params["low_memory"]` for a plan run; time estimates keep those runs apart.

### Block streaming (`atelier/engines/stream.py`)

A model is built without weights; a *unit* is one transformer block or text-encoder layer. `index` reads each safetensors header. Before a unit runs, `_Prefetch.fetch(i)` returns its raw bytes (read with `preadv` into page-aligned `mmap` buffers) and submits unit `i+1` (wrapping to 0) to one background thread, so drive and GPU work at once. After the unit runs its weights are dropped. Blocks run in the same order every step, the worst case for a least-recently-used cache, so none is used.

- MLX: `MLXUnits.check` (file tensors must equal module parameters), `load`, `drop` (1-element placeholders); `mlx_text_encoder` and `mlx_transformer` wrap the layers, and the latter turns off packed projections and `mx.compile`.
- Torch: `TorchModel` uses forward pre-hooks (`_load`) and hooks (`_free`, back to `meta`); everything not streamed, parameters **and buffers**, is loaded once.
- Close afterwards: `_Files.close()` shuts the prefetch pools down (waiting for a read in flight), then closes descriptors. Each engine does it in `unload`; then release the framework cache.

### What changes the figure

| Job | Effect |
|---|---|
| Text to image | `gb_per_mp` above 1 MP |
| Edit, extend | `megapixels` = 0; the engine adds `EDIT_EXTRA_GB` when picking a plan; the wait does not |
| LoRA | `loras.size_gb` = file sizes + `BAKE_GB` 2.5, counted in `need` and in the plan choice on both paths (`lora_peak_gb` rule on the full path). Qwen's low plans cannot take a LoRA: `loras.low_memory_refusal` at submit, `mlx_image` again at load |
| Pose/depth control | `need` adds `CONTROL_MODEL.peak_gb` (7) on top (still under `need`'s cap); the plan choice and `fits` ignore it |
| Upscale | Output size; the engine also lowers the factor to free memory (`GB_PER_MP` 5), except `tiled` |
| Long video | Each clip is its own engine run with its own `over_own_cap` check, but the wait runs only while the engine is not loaded, so normally only before clip 1. In a low plan a later clip (it has a `tail`) is counted as `CONDITION_S` = 7 s longer. `clip_cap(model)` shortens joined clips where the plan would not fit; `clip_cap(model, later=False)` is the longest single clip |

`fits` / `needs_gb` cover none of these: they test the baseline (1 MP, default length) only.

## Map

| Path | Responsibility | Touch it when |
|---|---|---|
| `atelier/engines/memory.py` | Reserve, usable, budget, caps, free/release, plan choice, need, shortfall, fit | Any memory rule changes |
| `atelier/models.py` | `Model` figures and `low_plans`; `status` adds `fits`, `needs_gb`, `clip_seconds`, `single_clip_seconds`, `low_memory`, `estimate_s` | Adding or changing a figure |
| `atelier/jobs.py` | `submit` refusal; `_engine_run` wait, own-footprint cap, one OOM retry; `_wait_for_memory` | Queue behaviour around memory |
| `atelier/engines/stream.py` | Block streaming, MLX and torch | A new streamed model, or mflux/diffusers changes layout |
| `atelier/engines/__init__.py` | `output_megapixels`, `clip_seconds`, `unload_idle`, `on_own_thread`, `read_ahead` | Inputs of `need`, engine lifetime ([job-queue-and-engine-lifecycle](./job-queue-and-engine-lifecycle.md)) |
| `atelier/engines/mlx_image.py`, `mlx_upscale.py`, `ltx_video.py`, `birefnet.py` | Per-engine caps, plans, cache limits, release | Engine changes |
| `atelier/loras.py` | `size_gb`, `BAKE_GB`, `low_memory_refusal` | LoRA memory |
| `atelier/long_video.py` | Clip lengths from `clip_cap` | Long video splitting |
| `atelier/ui/js/kit.js`, `ui/js/views/settings.js` | `tooBig` text; Low-memory mode control | What users see ([ui-screens](./ui-screens.md)) |
| `scripts/engine_probe.py`, `upscale_check.py`, `mlx_video_app_check.py` | Measure figures | Before writing a figure |
| `tests/test_fits.py`, `test_low_memory.py`, `test_video_plans.py`, `test_gil.py` | Tables of which Mac gets what | Any change here |
| `docs/LOW_MEMORY.md`, `docs/low-memory/` | Method, measurements, comparison sheets | New or changed plan |

## Invariants

1. **Every engine that loads a model into the app's process calls `cap_mlx` or `cap_torch` before loading and before each job** (FaceFusion is a subprocess with no cap; the queue's wait, checked before every FaceFusion job, covers it). Known gaps, do not copy them: `ltx_video._clip_mlx` calls `cap_mlx` only after the MLX text encoder has run, and `engines/control.py`'s pose/depth readers run on the CPU uncapped. Breaks: an uncapped video job ran a 256 GB Mac out of memory (2026-12-03); a display-firmware kernel panic followed heavy GPU testing (link inferred, not proven). The caps swallow errors and return `None` on purpose: a guard must never stop a job. Check: `grep -rn "cap_mlx()\|cap_torch()" atelier/engines`.
2. **Reserve stays `min(max(16 GB, 10 %), RAM // 4)`.** Breaks: without the quarter bound a 24 GB Mac keeps 8 GB for any job; without the floor macOS starves. The budget shrinks when other programs hold memory, so "Not enough memory" then is intended. Check: `tests/test_low_memory.py::test_the_reserve_is_a_quarter_of_a_small_mac_and_unchanged_from_64_gb`.
3. **Every engine run goes through the queue.** A multi-step job (avatar, long video) calls `step` / `clip`, which end in `Queue._engine_run`: the half-the-RAM check, the wait if that engine is not loaded, the engine's own thread and Cancel. Calling an engine directly skips all of them. (The history behind this, an avatar run that checked only at the start and ran out of memory, is unverified, from earlier sessions.) Check: `Queue._run`, `Queue._engine_run`.
4. **Declare `peak_gb` on every model.** With 0 the job waits for nothing (except extras) and `fits` is always `True`. A model the Mac cannot hold gets a 400 at once, never a wait. Check: `tests/test_fits.py`.
5. **Wait and cap measure free memory compatibly**: `budget` uses `max(free + file cache, available)`, never less than what `shortfall` let the job start with. Breaks: a 960x960 video waited for 72 GB, was capped at 62 by a second count and failed. Check: `budget`.
6. **The app stays under half the Mac's RAM with idle models** (`OWN_CAP`, `over_own_cap`): before every job, if footprint + `need` passes it, idle engines are unloaded, even when the target engine is already loaded. Breaks: kept-loaded models reached 138 GB. Check: `tests/test_api.py::test_idle_models_are_unloaded_when_the_app_would_pass_half_the_macs_memory`.
7. **Waiting frees idle models first, then fails after `MEMORY_WAIT` (600 s) with the reason; Cancel works within 0.25 s.** The text names GB needed and free, other copies of the app and swap above 8 GB. Check: `tests/test_api.py` memory-wait tests.
8. **An engine that rewrites an out-of-memory error keeps the words "out of memory" or "not enough memory".** `_engine_run` matches them to unload idle models and retry once; `ltx_video.NO_MEMORY` relies on it. Check: `tests/test_api.py::test_out_of_memory_next_to_an_idle_model_frees_it_and_retries`.
9. **`fits` / `needs_gb` use `mlx_installed`, not `mlx_video_ok`.** `mlx_video_ok` turns `False` after one failed MLX start in this process (the fallback is sticky until restart, by design). Using it for fit once made every later video read as "needs 32 GB" until restart (commit e7bc644). `low_plan` and `need` do use `mlx_video_ok`, so they follow what will really run. A full drive (`prequant.NoSpace`) falls back for that job only. Check: `tests/test_fits.py::test_ltx_fits_by_whether_mlx_is_installed_not_by_a_failed_start`.
10. **`RUNS_ON_GB` lists only plans measured to complete on that size although over `usable`**: today LTX `stream` on 24 GB (18 GB against 16). Breaks: an unmeasured entry lets a job swap the Mac to a halt.
11. **Video memory is a function of length.** Keep `gb_per_s` rounded up (2.1 to 2.5 would fall short of the measured 99.7 GB at 15 s; measured 1280x704 peaks 85 / 88 / 93 / 101 GB at 10 / 12 / 15 / 20 s). `clip_seconds` (joined clips) and `single_clip_seconds` (one clip) differ: 16 GB Mac 5 and 11, 24 GB 13 and 15, big Macs 15 and 15. A client reading only the first miscounts clips. Check: `tests/test_video_plans.py`.
12. **Streaming loads every buffer as well as every parameter, and fails loudly on a layout mismatch** (`MLXUnits.check`, the "weights missing" error in `TorchModel`). Breaks: Gemma's `layer_scalar` buffers left at init made videos ignore the prompt (2026-12-06).
13. **A figure belongs to the cache limit it was measured with** (`CACHE_GB` 4, `LOW_CACHE_GB` 1, `WORKING_GB` 30, `GB_PER_MP` 5, `decode.CACHE_GB` 2). Change the constant and measure again. Uncapped, a 2048² image peaked at 126 GB (about 87 capped), and SeedVR2 took 74 to 114 GB. 4 GB is the smallest image cache within about 10 % of full speed (comment on `mlx_image.CACHE_GB`). Qwen's 48 + 13/MP comes from those capped runs; keep it that way: the older 54 and 94 GB `peak_gb` values are obsolete. The video plan has its own constants in `ltx_video.py` (`DECODER_GB` 5.5, `ACTIVATIONS_GB` (4.5, 0.6)).
14. **SeedVR2 need grows with output size**: 46 + 16 per MP above the first, and the engine holds the cache to `need - 30`. A size limit alone (the 4096 px long side) does not bound memory.
15. **`tiled` runs only where 4-bit would give less than x2** (or nothing else fits). It is slow (about 1.5 times); widening it made 64 GB Macs' x4 several times slower. Check: `tests/test_low_memory.py::test_upscale_runs_tiled_only_where_4_bit_would_lower_the_factor_below_2`.
16. **Plans reflect pictures that were looked at.** Z-Image never goes below 8-bit (`least_bits` 8: 4-bit, 18.8 GB, looks like an illustration); klein is fine at 4-bit. Z-Image Turbo gets no q8/q4 plan: its peak is the float32 read at load (37.5 GB; 34.1 / 31.9 quantized), so quantizing saves almost nothing.
17. **LoRA files count in the need** unless `lora_peak_gb` covers them. Check: `tests/test_loras.py::test_the_memory_guard_counts_the_lora_files`.
18. **Tests fake the whole Mac.** Use the `big_mac` fixture (`tests/conftest.py`) for full-path tests and `mac(monkeypatch, ram, choice)` (`tests/test_low_memory.py`) for small ones; stubs of `memory.need` accept all its keywords. Breaks: tests passed only on Macs with 64 GB or more. Keep `conftest.py`'s `ATELIER_HOME` line above every `atelier` import.

## Recipes

### Add or change a low-memory plan

1. Measure it first (recipe "Measure a figure safely"). Look at the output against the full path.
2. `atelier/models.py`: add the tuple to `low_plans` in quality order, peak rounded up. Add `seconds[name]` (video: `{"best": …, "fast": …}`) and, if it reads the drive per run, `drive_gb[name]` (no `seconds` entry: `models.estimate` returns `None`).
3. Choose the name by what the engine does with it:
   - `mlx_image`, Qwen: only `stream` is special (streams the transformer); every other name quantizes it by the precision setting, so a Qwen plan called `q4` would still run 8-bit.
   - `mlx_image`, other models: `q4` loads 4-bit, every other name 8-bit.
   - `mlx_upscale`: the name needs a `QUANTIZE` entry, or the job silently runs bf16 while marked low-memory. `tiled` and `q4` are also special in `memory.low_plan`.
   - `ltx_video`: every `mlx*` name goes to the MLX path, every other name to torch streaming. The `mlx` prefix also makes the plan depend on `mlx_video_ok` / `mlx_installed`, so do not use it elsewhere.
   - A new behaviour needs engine code.
4. A new Qwen plan is covered by `loras.low_memory_refusal` (any plan refuses a LoRA); change it only if your plan can take one.
5. Update the expected values: `REFUSED` in `tests/test_fits.py`, `tests/test_low_memory.py`, `tests/test_video_plans.py`, and the pinned figures in `tests/test_api.py` (`test_memory_need_is_the_measured_peak_…`, `test_upscale_memory_need_grows_…`).
6. Update `docs/LOW_MEMORY.md` (table and measurements), the Fit paragraph of `docs/API.md` if which Mac runs what changed, and `docs/STATUS.md`.

Done when: `uv run pytest tests/test_fits.py tests/test_low_memory.py tests/test_video_plans.py tests/test_api.py` passes, and a job with Low-memory mode On runs the plan on a real GPU with a peak at or below the figure.

### Add a model's figures

1. Probe at 1 MP and at about 4 MP (video: default length and the longest); set `peak_gb`, `gb_per_mp` / `gb_per_s` rounded up, and `lora_peak_gb` only from a run with a LoRA.
2. Fill the tables named in step 5 above and the docs the fit tests read (`docs/API.md`, MCP docstrings; see [model-catalog-and-downloads](./model-catalog-and-downloads.md)). A new model fails many tests until this is done; fill them in rather than loosening the tests.

Done when: `uv run pytest tests/test_fits.py` passes and `GET /api/models` shows the expected `fits` / `needs_gb`.

### Measure a figure safely

1. Run one model process at a time. Quit other copies, test servers and GPU programs. Check free, wired and compressed memory (`vm_stat`, Activity Monitor; high compressed memory is the warning sign) and want available >= expected peak + 20 GB. GPU use: `ioreg -r -d 1 -w 0 -c IOAccelerator`. Do not use `memory_pressure`'s free percentage: it counts reclaimable cache as used.
2. Run `uv run python scripts/engine_probe.py <model id> '<params json>' [more json] [--out DIR] [--uploads DIR] [--floor 0.3] [--settings JSON]`. It runs the jobs in one child, kills it under 30 % available RAM, refuses to start under the floor + 10 % (40 %), and keeps results out of the app's history. It calls the engine directly, so the queue's wait and half-the-RAM check do not apply. The first job includes the load; later ones include the kept model.
3. Read `PEAK so far ... footprint` and open the pictures.
4. `--settings '{"low_memory": "on"}'` runs the **first plan that fits this Mac**, so on a big Mac always the best one. For later plans use `scripts/upscale_check.py --force PLAN` (upscale) or `scripts/mlx_video_app_check.py NAME --budget 16|24` (video). Pass `--out DIR` to both: their default output folder is a machine-specific temporary path. There is no committed switch for forcing a later image plan; fake `memory.usable` in a throwaway script, as those two do. `scripts/mlx_video_run.sh` is tied to one machine's paths (maintainer-local notes are kept outside this repository).
5. For drive-bound time on a big Mac (the page cache hides the drive): measured run + GB read x (1 / drive speed - 1 / measured read speed).
6. Loading LTX (about 71 GB) can trip a 30 % floor on a busy Mac. Free memory first; lower `--floor` only on an otherwise idle Mac (15 % with 100 GB free at start worked). (unverified, from session 2026-12-20)

Done when: you have a peak per size from the probe output, recorded in `docs/LOW_MEMORY.md` or `docs/STATUS.md` with the machine and date.

### Add a streamed component

1. Make one `stream._Files()` per loaded model and keep it on the engine (`self._files`).
2. Torch: build the model under `accelerate.init_empty_weights()`, then `stream.TorchModel(model, folder, [(block, "prefix.{i}."), …], files, rename=…)`; `ltx_video.Engine._streamed` is the example.
3. MLX: copy `stream.mlx_text_encoder`: a `stream.MLXUnits(folder, "prefix.{}.", count, files)`, then per layer `units.check`, `MLXUnits.drop`, and a wrapper that does `load`, run, `mx.eval`, `drop`.
4. In `unload`, call `files.close()`, then release the caches.

Done when: for one seed the low-memory output matches the full path (torch video: identical frames; images with tiled decode: about 44 dB PSNR), and Unload brings the footprint back.

### Write a new engine

1. Add `atelier/engines/<name>.py` with a class `Engine` (`run`, `unload`) and register it in `ENGINES` in `atelier/engines/__init__.py`.
2. Call `cap_mlx()` / `cap_torch()` before load and each job; declare `peak_gb` on its `Model`.
3. Release on unload and on every model swap with the functions under Gotchas "Freeing memory". A torch engine also sets `engines.MEMORY["<name>"]` for Monitor; an MLX engine is added to `engines.MLX`.
4. Report progress at least per step or tile (Cancel lands there).

Done when: Monitor → Unload returns the memory, and a second job after a cancel does not start higher.

## Gotchas

**Freeing memory**

- Symptom: the server and window freeze at the end of a job. Cause: `torch.mps.empty_cache()` holds the GIL while queued GPU work finishes (5.4 s in a synthetic test). Fix: call `memory.empty_torch_cache` (synchronizes first) and `memory.free_torch_modules` (about 2 GB at a time; modules are unusable afterwards). `mlx_video/text.py` `_release` still calls `empty_cache` directly; do not copy it. (code)
- Symptom: about 130 GB still held after Unload, or a silent death when the next model loads. Cause: MLX keeps freed buffers in its own cache (commit 7acb309). Fix: `memory.release_mlx()` (gc + `mx.clear_cache`) on unload and every swap; torch and MLX are released separately. (code)
- Symptom: several GB stay after Cancel. Cause: the traceback's frames hold the step's arrays. Fix: `traceback.clear_frames` before releasing, as `mlx_image.Engine.run` does. (code)
- Symptom: a freed model is still in the footprint when the next one loads. Cause: macOS takes Metal memory back about 3 s late. Fix: `ltx_video._settle`. The MLX clip order is: unload torch, encode the prompt, free the encoder, settle, load the transformer, decode into the MP4 in chunks; restore wired and cache limits in `finally`, or they stay on for the next job. (code)
- The original 5.3 s freeze was never reproduced and the fix is untested under memory pressure; time how long a 5 ms sleep on another thread takes (`tests/test_gil.py` `worst_stall`, limit 0.3 s). SeedVR2's unload peaked at 0.25 s; chunk it too if it passes 0.3 s. (unverified, from session 2026-12-05)

**Guard behaviour**

- Symptom: Off on a small Mac, then swapping or a crash. Cause: `fits` ignores the setting, so a model that only fits through a plan is accepted, and `off` runs its full path. Fix: use Auto; do not rely on refusal with Off. (code)
- Symptom: a 64 GB Mac starts a job with less free memory than a 48 GB one would need. Cause: the wait cap is RAM/2 - reserve from 64 GB (16 GB there, 24 on 48 GB); it applies to the full path too, so Qwen's 48 GB full path on 64 GB waits for only 16. Also the MLX-to-torch video fallback starts after waiting only for the MLX need. Both are open. (code)
- Symptom: a loaded engine swapping models is not waited for. Cause: `_wait_for_memory` runs only when the engine is not loaded (or is FaceFusion). This includes clips 2 onwards of a long video. Fix: nothing to do unless you add a bigger swap inside an engine; then check there. (code)
- Symptom: a step of an avatar job uses a model that was never fit-checked. Cause: `refusal` is called only in `Queue.submit`, for the job's own model. (code)
- Symptom: on a 64 GB Mac, Qwen-Image refuses a LoRA at 1024x1024, and a plain job there runs `q8`, although `GET /api/models` says `low_memory: false`. Cause: 1.05 MP needs 48.6 GB against 48 usable; the models list calls `low_plan` without a size. An edit or extend counts 0 MP, so it takes the full path and accepts a LoRA. (code)
- Symptom: two jobs both start and memory runs short. Cause: with Settings → parallel jobs above 1, each job's wait looks only at what is free now; nothing is reserved for the other running job. (code)
- Symptom: a video job holding about 182 GB instead of 66. Cause: diffusers 0.43 loads float32 with `torch_dtype=`, and `from_pipe` without `dtype` converts shared weights in place. Fix: `dtype=torch.bfloat16` on both; re-check on a diffusers upgrade. (code)
- Symptom: the first MLX video spends a minute or more "Preparing". Cause: `prequant.ensure` writes about 30 GB of 8-bit block files into `<models>/mlx-video/`; `.partial` then rename, rebuilt after a model update, removed with the model. Fix: none; keep the free space. (code)
- Symptom: memory looks far too low in a log. Cause: RSS misses Metal buffers (16 to 35 GB shown while holding 132). Fix: use `memory._footprint`. (code)
- Symptom: high idle memory. Cause: "Keep models loaded" (`docs/ARCHITECTURE.md`: Qwen holds about 30 GB in bf16). Fix: Monitor → Unload; it is refused while that engine runs. (code)
- Torch streamed LTX: keep it that way, although `mlx-q8` replaced it as the main low plan: it is what runs when MLX cannot start, and its frames match the full path. (code)

- Symptom: a small Mac's full path loads smaller than `peak_gb` says, or a plan is picked although quantized weights would fit. Cause: `config.TIERS` sets `image_precision` by RAM (bf16 from 96 GB, 8-bit from 48, 4-bit below), which the full path uses, while `low_plan` compares the bf16 `peak_gb`. Keep in mind when reading a peak: record the precision it was measured at. (code)

**Debugging a memory failure**

- Symptom: Metal timeout at load. Cause: another program or a second copy holds tens of GB. Fix: free it and retry before touching the engine. (unverified, from session 2026-12-03)
- Symptom: the whole Mac is out of application memory. Cause seen: several servers with models at once (the app holding 75 GB plus three test servers on a 256 GB Mac). Fix: one model-loading server at a time; stop test servers. (unverified, from session 2026-12-04)
- Symptom: the app vanishes with no traceback. Cause seen: a leftover test watchdog killed it, or unreleased MLX memory. Fix: a watchdog stops only the PID it started (check its command line); note that it also ends unprotected if that PID changes. (unverified, from session 2026-12-03)
- Symptom: the server looks dead while a video model loads. Cause (fixed): disk and GPU reads on the event loop. Fix: keep them off the loop, read weights with `read_ahead`, and have Monitor use cached `engines.MEMORY`, never torch counters. (code)
- A 2048² job once used far more than reserved and one took 723 s; neither was explained (both predate the capped figures or never repeated). Read the logs if it returns. (unverified, from session 2026-12-04)

**Tests**

- Symptom: monitor or long-video queue tests fail only in full runs. Cause: `mac()` and some `tests/test_api.py` mocks give `virtual_memory` without `used` / `percent`, and a leftover worker thread dies on it; the queue test also waits for earlier jobs. Fix (not applied): add those fields, as `big_mac` does. Rerun the test alone before calling it a regression. (unverified, from session 2026-12-24)

**Simulated, not measured on a small Mac**

Every 16 and 24 GB figure was produced on an M5 Ultra (256 GB) with `memory.usable` and the framework limits set to the small Mac's budget. No real 16, 24 or 32 GB Mac has run the low plans (`docs/STATUS.md`, "Open items"). Also unexercised: `video_cpu_offload`, image precision 8/4 on real smaller Macs.

Check on real hardware, in this order:

1. 16 GB: SeedVR2 `tiled` x2 and x4 (8.0 to 9.6 GB footprint, MLX peak 10.65 of 10.7 usable). The engine skips the free-memory check for `tiled` (a `shortcut` comment in `mlx_upscale._upscale`); add one if it goes over.
2. 24 GB: FLUX.2 klein `q8` (16 against 16 usable, no margin), Qwen `q8` (14), LTX torch `stream` (18.2 against 16, the `RUNS_ON_GB` entry) and `mlx-q8` (14.8 at 5 s measured with a 24 GB budget). The quiet-Mac wait is capped at 12 GB, below these peaks; macOS must give the rest from file cache.
3. 16 GB: LTX `mlx-q8` one clip up to 11 s (10.2 GB) and a long video's later 5 s clip (about 11 GB against 10.7), Qwen `stream` (7.1) and an edit (9.0).
4. 32 GB: Z-Image `q8` (21 against 21.3).
5. Times: base chips have 8 to 10 GPU cores against 64 (expect 6 to 8 times the compute) and slower drives; the drive-bound numbers are modelled. Do not publish them as expectations.

## Verify

```bash
uv run pytest tests/test_fits.py tests/test_low_memory.py tests/test_video_plans.py   # 58 passed, 5 s
uv run pytest tests/test_api.py tests/test_image_models.py tests/test_loras.py -k "memory or fit or wait or own_cap or idle or low or out_of"   # 25 passed, 16 s
uv run pytest tests/test_gil.py   # needs the Apple GPU (one test queues about a second of GPU work); skipped without one
```

Counts and times: run 2026-12-25 at 221048e with no model loaded. `test_gil.py` was not run. None of these proves a figure is right: only a probe on a real GPU does.

## Related

- [job-queue-and-engine-lifecycle](./job-queue-and-engine-lifecycle.md), [video-engine-and-long-video](./video-engine-and-long-video.md), [mlx-video-low-memory-engine](./mlx-video-low-memory-engine.md), [image-engine-and-loras](./image-engine-and-loras.md), [image-tools-extend-control-upscale-cutout](./image-tools-extend-control-upscale-cutout.md), [model-catalog-and-downloads](./model-catalog-and-downloads.md), [diagnostics-tools-and-troubleshooting](./diagnostics-tools-and-troubleshooting.md), [setup-testing-and-verify-loop](./setup-testing-and-verify-loop.md)
- `docs/LOW_MEMORY.md`: method and measurements. Stale or incomplete: its plan table lacks FLUX.2 klein, Z-Image and the other image models' fit limits, and "On 64 GB only video uses it" ignores Qwen above 1 MP.
- `docs/STATUS.md`: lessons on engines. Stale: lesson 1 gives the reserve as 10 % of RAM; "every model runs on a 24 GB Mac in simulation" is contradicted by `tests/test_fits.py` (Z-Image and Z-Image Turbo are refused).
- `docs/MLX_VIDEO.md`: the MLX video plan.
- `atelier/config.py`: the comment on `low_memory` names `engines/memory.low_memory`, which does not exist; the function is `low_plan`.
