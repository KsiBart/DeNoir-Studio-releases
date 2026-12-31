# Image engine, edits and LoRAs

> Applies to DeNoir-Studio at 221048e (origin/main), checked 2026-12-25. If the code disagrees with this page, the code wins and the page needs fixing.

## Read this when

- You add, remove or change an mflux image model, or what a model may be asked to do.
- You touch image to image, "How much changes" (`strength`), photo editing or avatar reference pictures.
- A picture is wrong without any error: strength reversed, LoRA ignored or wrong, washed-out quantized output, noisy preview.
- You change LoRA listing, detection, limits or loading.
- Memory stays at tens of GB after a job or a Cancel, or a model reloads when it should not (or does not when it should).
- You upgrade `mflux` (pinned `mflux==0.25.0` in `pyproject.toml`).

Extend, Pose and Depth, Upscale and Remove background belong to [image-tools-extend-control-upscale-cutout](./image-tools-extend-control-upscale-cutout.md).

## How it works

Three tables and one engine:

- `atelier/models.py` `Model` says what a model is: repo, measured memory, `low_plans`, `defaults` and `features` (what a job may ask of it).
- `atelier/engines/image_models.py` `PIPES[model_id]` is a `Pipe`: how mflux runs it. It imports no mlx or mflux, so the server and tests can read it.
- `atelier/loras.py` lists LoRA files and decides which models each fits. It also imports no mlx or mflux.
- `atelier/engines/mlx_image.py` `Engine` loads one pipeline and runs the job.

```
POST /api/jobs -> server.py (types, uploads, STRENGTH_MARK, shape)
  -> jobs.Queue.submit: models.unsupported -> memory.refusal -> loras.check
  -> jobs._run_current (unloads if a model update replaced the weights)
  -> mlx_image.Engine.run: low_plan -> set MLX cache limit
       _generate (text to image, image to image, control)
       _edit     (edit_image, extend, avatar _refs)
         -> _model(): key hit -> reuse; else unload, load, keep one copy
     finally: restore cache limit, release_mlx()
```

### What a `Pipe` row decides

| Field | Effect in the engine |
|---|---|
| `cls`, `config` | mflux class as `"module:Class"`, and the `ModelConfig.<config>()` factory |
| `edit` | class used for edit jobs on the same weights; `None` = `pipeline(id, edit=True)` raises |
| `qwen` | Qwen-Image 2.1 only extras: live preview, streamed/q8 low-memory loading, and `negative_prompt` / `output_resolution` / `mask_image` passed to the edit call |
| `negative_prompt` | whether text to image passes `negative_prompt` |
| `guidance` | whether the job's `guidance` is used; `False` = the model's `defaults["guidance"]` is passed whatever the client sent |
| `local` | pass `model_path=<installed snapshot>` and refuse to load without one |
| `lora` | LoRA family (a key of `loras.FAMILIES`), `None` = none |
| `least_bits` | floor for quantization (non-Qwen path only) |

`Model.features` decides what is allowed (`edit`, `extend`, `avatars`, `image_to_image`, `negative_prompt`, `guidance`, `lora`, `control`); `PIPES` decides how. Keep the two consistent: tests compare `edit`/`Pipe.edit` and `lora`/`Pipe.lora`.

### Per-model differences

| | Qwen-Image 2.1 / Turbo | FLUX.2 klein 4B | Z-Image Turbo | Z-Image |
|---|---|---|---|---|
| Edit | `QwenImage21Edit` (mask, so extend; avatars) | `Flux2KleinEdit` (no mask, edit only) | none | none |
| Negative prompt | yes; mflux applies it only when guidance > 1 (edits pass it only then) | no | no | yes |
| Guidance | job's value (Turbo: only 1, else mflux raises) | ignored, default 1.0 | ignored, default 0.0 | job's value, default 4.0 |
| Loading | mflux resolves the repo from the cache (`local=False`) | `model_path` = snapshot | `model_path` = snapshot | `model_path` = snapshot |
| Low memory | `q8` or `stream` (`engines/stream.py`) | mflux `q8` / `q4` | none | mflux `q8` only |
| Live preview | yes | no | no | no |

### Loaded-model key

`Engine._model` keys the one loaded copy on `(model_id, precision, edit, plan, adapters)`:

- `precision` is the `image_precision` setting (`bf16`, `8`, `4`); `plan` is this job's low-memory plan (`None`, `q8`, `q4`, `stream`).
- `adapters` is `(path, scale, mtime_ns, size)` per LoRA, in order (`_adapters`).

Any difference unloads first, then loads: two copies would double memory, and the edit pipeline is a second object over the same weights. So switching generate/edit reloads from disk. The key has no model revision; `jobs._run_current` unloads after a model update. The Pose/Depth control net is attached to the loaded `ZImage` by the first control job and stays with that copy.

### Strength

The app's `strength` is how much of the start picture changes. mflux's `image_strength` is the share of steps skipped, so the share kept (`Config.init_time_step = max(1, int(steps * image_strength))` when it is above 0; `0` or `None` starts at step 0, from noise). `image_models.image_strength(change, steps)` returns `1 - change`, rounded, capped at `(steps - 1) / steps` so at least one step runs. The server refuses `strength` below `MIN_STRENGTH` 0.05 with `image`.

Jobs made before 2026-12-20 stored the old meaning. The server now sets `strength_changes: true` (`server.STRENGTH_MARK`) on every image job with `image`, and drops whatever the client sent. A job without the mark is turned over on reuse by `studio.reusable`: `max(0.1, 1 - strength)`, rounded to two decimals.

### Edits and avatar references (`Engine._edit`)

- Edit (`edit_image`): output keeps the photo's aspect at `EDIT_RESOLUTION` 1024 (about 1 MP); the job's `width`/`height` are overwritten. `count` up to 8.
- Avatar (`_refs`, set only by `avatars.py`; the server refuses client keys starting with `_`): reference pictures go in as images 1..n at `AVATAR_REF_RESOLUTION` 512, output at the requested size, `_index` offsets file numbers. 512 is enough for the face and leaves the scene free. One reference per person: three views of one person drew duplicates of that person (`docs/AVATARS.md`, the option comparison). See [avatars-and-face-swap](./avatars-and-face-swap.md).
- Extend (`extend`): the Qwen edit pipeline with a mask; see the image tools page.
- HEIC: the server converts at upload (`server._heic_to_png`). The engine's `_readable` converts again only for edit, extend and Pose/Depth inputs; the image-to-image path in `_generate` passes `params.image` to mflux unconverted. Send new image inputs through the upload route.

### Live preview

`preview()` maps the 64 latent channels at each 1/16-scale position to a 4×4 RGB block with `qwen_preview.npz` (`weight`, `bias`, `block`), giving a blurry JPEG at 1/4 size with no VAE decode (a real decode cost 1 to 2 s; unverified, from session 2026-12-03). `_guess` first extrapolates the clean image, `latents - sigma_next * (latents - prev) / (sigma_next - sigma_now)`, from the scheduler's private `_sigmas`; raw half-noisy latents look like noise for most of the run. `_Progress.call_in_loop` writes `engines.PREVIEWS[job.id]` at most every 0.3 s, only when `Pipe.qwen`. `jobs.py` drops it at the end; `GET /api/jobs/{id}/preview` is 404 until one exists. Raising inside the callback (`jobs.Cancelled`) is how Cancel stops the loop.

### LoRAs

- Library: `.safetensors` files directly in `<data>/loras` (`config.LORAS`), hidden files and subfolders skipped. Header read once per `(name, mtime_ns, size)`, under `loras._lock`.
- Matching: `base()` trusts trainer metadata (`_said` over `_META_KEYS`) first, then unmistakable tensor names and widths. `fits` is a list of model ids, `[]` for a base this app does not run, or `None` when the file does not say (offered to every `lora` model; mflux decides at load).
- Limits: `MAX = 3` per job, `SCALE = (-2.0, 2.0)`, default 1, image jobs without avatars. A name is only ever a file from `listing()`, never a path.
- Loading: the engine passes `lora_paths` / `lora_scales`; mflux bakes them into the transformer (`bake_lora`, its default). Steps cost the same as without, and the loaded copy *is* that LoRA mix, hence the adapters in the key.
- Refused for Qwen-Image in low-memory mode (`loras.low_memory_refusal`): the bake needs the whole transformer in memory, which `q8` and `stream` exist to avoid, and a streamed block is read from the file without the LoRA. klein's and Z-Image's plans are mflux's own quantized load, which takes LoRAs. The engine refuses again for jobs queued before the plan changed. With the Low-memory setting On, Qwen always refuses LoRAs.
- Memory: `loras.size_gb` = file sizes + `BAKE_GB` 2.5. `memory.full_need` adds it, except where `Model.lora_peak_gb` is set, where the larger of the two peaks counts.
- On a 64 GB Mac Qwen-Image refuses a LoRA at 1024×1024 (needs 48.6 GB of 48 usable) but takes one at up to 1,000,000 pixels (for example 992×992; 1024×1024 is 1.05 MP and 1360×768 is 1.04 MP), and on edits. This is deliberate.
- Trigger words: `triggers()` reads trainer keys (`TRIGGER_KEYS`), then kohya tags only where unambiguous; the Image screen shows them as chips and `/api/loras` and MCP `list_loras` return them. `/api/loras` answers this Mac only; its fields, and how to open it to phones, are in [HTTP API](./http-api-and-lan-security.md#let-phones-reach-a-route-that-is-mac-only-today). "The LoRA does nothing" is usually a missing trigger phrase.

### Memory release

`Engine.run` sets `mx.set_cache_limit` to `CACHE_GB` 4 (`LOW_CACHE_GB` 1 with a low plan). In `finally` it restores the old limit and calls `memory.release_mlx()` (gc, then `mx.clear_cache()`). The model stays loaded; `unload()` drops it. On any exception, Cancel included, `traceback.clear_frames` runs first, because the traceback's frames hold the stopped step's arrays. `cap_mlx()` sets the memory ceiling before every load and job. See [memory-guard-and-low-memory-mode](./memory-guard-and-low-memory-mode.md).

## Map

| Path | Responsibility | Touch it when |
|---|---|---|
| `atelier/engines/mlx_image.py` | `Engine` (`run`, `_generate`, `_edit`, `_model`), preview, progress | load, run, preview, memory release |
| `atelier/engines/image_models.py` | `Pipe`, `PIPES`, `image_strength`, `pipeline` | adding a model or per-model behaviour |
| `atelier/models.py` | `CATALOG`, `features`, `unsupported`, memory figures | adding a model; feature changes |
| `atelier/loras.py` | listing, `base`, `check`, `files`, `size_gb`, `triggers` | anything LoRA |
| `atelier/engines/qwen_preview.npz`, `scripts/fit_preview.py` | preview fit and how it is made | Qwen model or VAE change |
| `atelier/server.py` `_create_job` | validation, `STRENGTH_MARK`, `shape: "original"` | API params |
| `atelier/mcp_server.py` `generate_image`, `list_loras` | agent-facing text and params | new model, feature or param |
| `atelier/ui/js/views/image.js`, `studio.js` (`reusable`, `fit`) | controls per feature, LoRA rows, reuse | see [ui-screens](./ui-screens.md) |
| `scripts/engine_probe.py` | real GPU run of a job under a memory watchdog | measuring or real-life checking |
| `tests/test_image_models.py`, `tests/test_loras.py` | engine with mflux classes faked; no weights | every change here |

## Invariants

1. **Every mflux image_to_image call goes through `image_models.image_strength(strength, steps)`.** Otherwise the slider works backwards, or a run does zero steps. Check: `uv run pytest tests/test_image_models.py -k "strength or changes"`.
2. **A client reusing a job without `strength_changes` sends `1 - strength`; only the server sets the mark.** Otherwise old jobs redraw by the opposite amount. Every reuse and retry path uses `studio.reusable` (`monitor.js` keeps its own copy of the `RETRY_DROP` list), and other API clients must convert too. Check: `tests/test_feature_gates.py::test_every_reuse_and_retry_turns_an_old_jobs_strength_over`.
3. **Everything that changes the loaded weights is in the `_model` key.** A missing part runs a job on the wrong model (another LoRA, precision or pipeline) with no error. Check: `tests/test_loras.py::test_one_model_in_memory_reloaded_only_when_the_loras_or_strengths_change`; on GPU, a plain job after a LoRA job is pixel-identical to one before with the same seed (`docs/STATUS.md` lesson 12).
4. **One pipeline loaded at a time**: `_model` calls `unload()` before loading. Two copies double memory.
5. **A `local=True` model loads only from the installed snapshot.** Keep the "not installed" refusal: mflux given only a repo id downloads it. Check: `test_engine_refuses_what_the_model_lacks_and_a_missing_snapshot`.
6. **Z-Image never runs below 8-bit** (`least_bits=8`, only `q8` in `low_plans`). At 4-bit it is oversaturated, looks like an illustration and composes differently from the same seed, with no error; 8-bit matches bf16 (`image_models.py` comment). Check: `test_z_image_base_takes_guidance_and_things_to_avoid_and_never_runs_in_4_bit`.
7. **List a quantized plan only after looking at its picture** and measuring its peak. 4-bit hurts some models and not others. Z-Image Turbo has no plan on purpose: its peak is the float32 weight read at load, so quantizing saves little.
8. **Keep `traceback.clear_frames` before `release_mlx()`** and let `Cancelled` propagate. Without it about 8 GB stayed cached on klein. Check: `test_a_cancelled_job_leaves_no_arrays_in_mlx_cache`.
9. **The cache limit is set per job and restored.** Uncapped, MLX kept up to 59 GB of freed buffers; a limit of 0 made edit steps 45% slower (`mlx_image.py` docstring and comment).
10. **LoRA names come from `loras.listing()` only.** Never accept a path. Check: `test_a_name_is_only_ever_a_listed_file_never_a_path`.
11. **LoRA size counts in the memory need and the plan** (`lora_gb` as its own argument of `low_plan`). Without it a 32 GB Mac runs klein plus a LoRA on the full path and swaps (21.6 GB needed, 21.3 usable). Check: `uv run pytest tests/test_loras.py -k "memory_guard or plan_counts or hand_the_lora"`.
12. **Refusal sentences start with a capital letter.** `kit.js` treats a lowercase start as technical and shows "Something went wrong". Check: `test_every_refusal_reads_as_a_sentence_the_screens_show`.
13. **Claim a feature only after a real GPU run** of it on that model. Then update `Model.features`, `Pipe`, the tests, the MCP docstring and `docs/API.md` together.
14. **`params.edit_image` is an upload name, image jobs only, never with `image`** (400 otherwise). MCP `edit_path` and other clients rely on it.
15. **The "Original" shape rule exists twice**: `engines.fit` / `GRID` and `fit` in `studio.js`. Change both. A start image sent without width and height gets `shape: "original"` on the server; an explicit other shape stretches the picture.
16. **A count > 1 run keeps finished images**: append each to `job.outputs` as it is saved, so Cancel keeps them.
17. **Run engine methods only through the queue / `engines.on_own_thread`**: MLX ties GPU streams to the loading thread. See [job-queue-and-engine-lifecycle](./job-queue-and-engine-lifecycle.md).

## Recipes

### 1. Add an mflux text-to-image model

1. Confirm the class and `ModelConfig` factory exist in the installed mflux, and that the printed repo is the Hugging Face repo you will use: `uv run python -c "from mflux.models.common.config import ModelConfig; print(ModelConfig.<factory>().model_name)"`.
2. Add `Model(...)` to `CATALOG` in `atelier/models.py`: `id`, `name`, `description`, `kind="image"`, `engine="mlx_image"`, `repo`, `size_gb`, `ignore` (duplicate weights), `defaults` (`steps`, `guidance`, `width`, `height`), `license_url`, and `features` limited to what you will run.
3. Add one `PIPES` row in `atelier/engines/image_models.py`, keyed by the same id. Use `local=True` for anything that is not Qwen 2.1. Set `qwen=True` only for Qwen-Image 2.1's latent layout and block structure. The snapshot lookup (`mlx_image._snapshot`) needs `model_index.json` or `config.json` in the repo; without one a `local` model reads as not installed.
4. Install the model (a large download: get the machine owner's go-ahead), then measure with `scripts/engine_probe.py` (see Verify). Fill `peak_gb`, `gb_per_mp`, `seconds`, and `low_plans` only for plans whose picture you looked at. With `peak_gb` 0 the model is never refused for memory. See [model-catalog-and-downloads](./model-catalog-and-downloads.md).
5. Update `REFUSED` in `tests/test_fits.py`, the class-name list in `_fake_engine` (`tests/test_image_models.py`), the MCP `generate_image` docstring in `atelier/mcp_server.py` and `docs/API.md` (both must name the id; for a model with fewer features than Qwen, the exact text `<id>: <feature> and <feature>`), `docs/LOW_MEMORY.md`, and `NOTICE.md` for the licence. Optional picture: `atelier/ui/assets/models/<id>.jpg`.
6. UI: no change is normally needed. `views/models.js` `USED_BY` falls back to the kind's label, and `MODEL_WORDS` / `FIRST_GUESS` in `views/image.js` only hold the Qwen entries. `tests/test_fits.py` forbids the klein and Z-Image Turbo ids in the `models`, `image`, `video` and `studio` screens: drive behaviour from `features`, not ids.
7. Parallel model branches conflict in `image_models.py`, `mlx_image.py`, `models.py`, `mcp_server.py` and the docs; in `docs/STATUS.md` avoid reusing a lesson number.

Done when: `uv run pytest` passes and one real `engine_probe.py` run per claimed feature produced a picture you inspected.

### 2. Give a model LoRAs, or change LoRA detection

1. Check the class takes `lora_paths`, `lora_scales`, `bake_lora` (`test_mflux_takes_loras_on_every_class_the_table_names`).
2. Set `Pipe.lora` and add `"lora"` to `features`. A new family also needs `loras.FAMILIES`, `_said` and `base()`.
3. Test detection with a header copied from a real file, not only a synthetic one: synthetic tests passed while a real klein LoRA was read as the wrong model (session 2026-12-20). Keep a bad header that file's own `error`, never a failed listing.
4. Re-check the past regressions: scale 0 stays 0 on reuse; NaN, infinite and huge scales are 400; concurrent listings; a deleted file is named in the 400 and in the UI toast (all missing files at once).
5. On GPU, with `engine_probe.py`, several jobs in one command and the same `seed`: a job with the LoRA at `scale` 0 is pixel-identical to the plain job; a repeated LoRA job prints no second "adding the LoRA" stage. A wrong-model LoRA's 400 sentence comes from `jobs.Queue.submit`, which the probe skips: see it through the app or `POST /api/jobs`.

Done when: `uv run pytest tests/test_loras.py` passes and step 5 was observed on a real model.

### 3. Refit the live preview

Refit when the Qwen-Image model or its VAE changes, or when an mflux upgrade changes the latent layout (64 channels, 1/16 grid). It is a heavy GPU job (about 2 min, about 46 GB per the script): get the machine owner's go-ahead.

1. Install Qwen-Image 2.1 Turbo in the app first, so the script does not make mflux download it.
2. `uv run python scripts/fit_preview.py` (8 steps, 7 prompts, the last held out; a watchdog stops it under 30% available memory).
3. Note the printed held-out PSNR and compare it by eye with real previews.

Done when: `atelier/engines/qwen_preview.npz` is rewritten, `uv run pytest tests/test_api.py -k preview` passes, and a real Qwen job shows a recognisable picture early and a near-final one late.

### 4. Upgrade mflux from 0.25.0

This is the whole procedure, for image models and for the tools (Extend, Pose and Depth, Upscale). Most unit tests fake mflux's pipeline classes, so most breakage passes them: a green suite is not enough.

**A. Find out what changes** (nothing in the repository changes yet)

1. Newest version: `curl -s https://pypi.org/pypi/mflux/json | python3 -c "import json, sys; print(json.load(sys.stdin)['info']['version'])"`. Release notes: `https://github.com/filipstrand/mflux/releases`. Since 0.25.0 mflux can load a ready-made quantized copy from `mflux-community` instead of the weights the app installed. It does so only for a model with `mflux_repo_stem` in `model_config.py`, no `model_path`, and `quantize` set: Qwen-Image 2.1, Turbo and SeedVR2 have no stem, and the others get a `model_path` (checked 2026-12-31). Look for a stem on those three at the next upgrade.
2. Get the new source without touching `.venv`: `uv pip install --target /tmp/mflux-new --no-deps "mflux==<new>"`, then `diff -ru .venv/lib/python3.13/site-packages/mflux /tmp/mflux-new/mflux`. (`uv pip` has no `index` or `download` command. Not run for this page.)
3. List every use: `git grep -nE "mflux" -- atelier scripts tests pyproject.toml`, and `git grep -ln "0\.25\.0" -- . ":!uv.lock"` for version notes. Compare each item in the checklist below with the diff.

**B. Take a baseline on the old pin.** Run the matrix in step E with fixed seeds and `--out <scratch>/before`. After the bump there is nothing left to compare with.

**C. Change the pin**

1. `pyproject.toml`: `mflux==<new>`, exact, never `>=`. No new dependency.
2. `uv lock`, then read `git diff uv.lock`: note what else moved (`mlx`, `transformers`, `huggingface_hub`, `torch`). `diffusers` stays at its own pin. A move of `mlx`, `torch` or `transformers` also touches video, face and cut-out engines: add their pages' checks.
3. `uv sync`, not in a checkout that a running app uses. Commit `uv.lock` with `pyproject.toml`.

**D. Checklist: what the app relies on**

| Where | Check in the new source |
|---|---|
| `image_models.py` | class paths in `PIPES`; each `ModelConfig` factory and its `model_name` (a changed name means other weights); klein still ignores guidance <= 1; Turbo still refuses guidance other than 1 (`NO_CFG`) |
| `image_models.image_strength` | `Config.init_time_step` still means "share of steps skipped" (invariant 1). Nothing in the tests reads mflux's formula |
| `mlx_image.py` | the imports at the top (`QwenImage21`, `QwenImage21Edit`, `QwenImage21LatentCreator`, `open_oriented`, `TilingConfig`); `generate_image` keywords per class (`output_resolution`, `mask_image`, `image_paths`); `callbacks.register`, `callbacks.in_loop.remove`, `call_in_loop` arguments, `time_steps.n` / `.total`; `scheduler._sigmas` (if it disappears, `_guess` silently returns noisy latents); `_quantize` (`transformer.transformer_blocks`) |
| Weight lookup | Qwen and SeedVR2 get no `model_path`: they must still find the installed snapshot, not another (for example pre-quantized) repo |
| `loras.py` and `_load` | `lora_paths` / `lora_scales` / `bake_lora` on every class, key mappings per family, metadata mflux's trainer writes (`_META_KEYS`) |
| `stream.py` | module layout of the Qwen transformer and text encoder (it raises on a mismatch) |
| `control.py`, `mlx_upscale.py`, `outpaint` use in `_edit` | [image tools, Recipe 5](./image-tools-extend-control-upscale-cutout.md#recipes) |
| `scripts/fit_preview.py`, `scripts/upscale_check.py` | their own mflux imports. No test imports them. Refit the preview only if the latent layout changed (Recipe 3) |

Then fix code and tests. Do not loosen a test to get it green. Run the narrow tests here and in the image tools page, then `uv run pytest -q -rs`: no skip may mention `mflux`. `test_mfluxs_control_loop_runs_on_a_plain_z_image`, `test_every_image_model_resolves_to_its_mflux_class_and_repo`, `test_mflux_takes_loras_on_every_class_the_table_names` and `test_vae_tile_count_matches_mflux_tiler` use mflux's real code; the rest mostly do not.

**E. Real runs.** One `engine_probe.py` at a time (it is the watchdog), no other GPU job beside it. Which models are installed: the Models screen, or `status.state` in `GET /api/models`; a missing one is a large download, so ask first. Set `HF_HUB_OFFLINE=1` for these runs, so a changed repo name fails instead of downloading.

| Model | Runs (same seed before and after) |
|---|---|
| `qwen-image-2.1`, `qwen-image-2.1-turbo` | plain; `image` + `strength` 0.2 and 0.8; `edit_image`; `image` + `extend`; an avatar-style run with `"_refs": ["<absolute picture path>"]`, `width`, `height` (the probe accepts it, the server does not); a LoRA; low memory with `--settings '{"low_memory": "on"}'` |
| `flux2-klein-4b` | plain; `image` + `strength`; `edit_image`; a LoRA; low memory; low memory with a LoRA |
| `z-image-turbo` | plain; `image` + `strength`; `control` `pose` and `depth` with `control_image`; a LoRA; a plain run after a control run |
| `z-image` | plain with guidance 4 and a `negative_prompt`; `image` + `strength`; a LoRA; low memory |
| `seedvr2-7b` | `{"image": "photo.png", "scale": 2}` with `--uploads`; then the `q8`, `q4` and `tiled` plans with `scripts/upscale_check.py <name> --image photo.png --force <plan> --out <dir>` (setup and warnings: [image tools, Recipe 6](./image-tools-extend-control-upscale-cutout.md#recipes)). In the probe the engine picks a random seed, so compare by eye; `upscale_check.py` uses a fixed one |

- `--settings '{"low_memory": "on"}'` runs only the first plan that fits, on a large Mac `q8`. Reaching `stream` or `q4` needs `memory.usable` faked in a throwaway script ([memory guard, "Measure a figure safely"](./memory-guard-and-low-memory-mode.md#recipes)).
- Compare two pictures: `uv run python -c "import sys; from PIL import Image, ImageChops; a, b = [Image.open(p).convert('RGB') for p in sys.argv[1:]]; print(a.size == b.size, ImageChops.difference(a, b).getbbox())" before.png after.png`. `True None` means identical.
- Between two mflux versions small pixel differences can be legitimate: open both pictures and judge. Within the new version these must be identical: plain before and after a LoRA job, plain against LoRA `scale` 0, plain Z-Image Turbo before and after a control job.
- `loras.check` lives in the queue, not the probe: a Qwen LoRA with low memory must still be a 400 through `POST /api/jobs`.
- Cancel one running job in the app: it stops, and memory goes back down (invariant 8).

**F. Figures and notes.** Compare each `PEAK so far` with `peak_gb`, `gb_per_mp`, `low_plans`, `seconds`, `lora_peak_gb` in `atelier/models.py`, and check `CACHE_GB` and `loras.BAKE_GB`. A changed figure can flip which Mac is refused: update `tests/test_fits.py` on purpose, never to get it green. Update the version notes found in A3 (`docs/STATUS.md` lessons 11 and 12 and its measurements, `docs/ARCHITECTURE.md`, `docs/MODELS_RESEARCH.md`, the comment in `image_models.py`) and this page. Leave `0.24.0` where it is sample LoRA metadata (`tests/test_loras.py`) or a dated finding (`docs/AVATARS.md`). Whether LoRA training for Qwen-Image 2.1 works is a separate question (`docs/AVATARS.md`).

Done when: the pin is exact, `uv lock --check` and `uv run pytest -q -rs` pass with no mflux skip, every row of the matrix was run and looked at, and the PR lists what was generated and what was not run. Merging does not ship it: installed copies get the new mflux only with a release ([releases](./build-release-and-app-updates.md)), which first needs one real update rehearsed on a spare copy because dependencies changed.

## Gotchas

- "Start image is ignored" -> an API job with `image` and no `strength` passes `image_strength=None`, and mflux draws from noise (code) -> send `strength`; MCP defaults it to 0.6, the Image screen always sends it.
- 20% redraws everything and 80% returns the original -> the conversion was bypassed (code; session 2026-12-20) -> invariant 1. On few-step models the middle is weak (0.5 stays close, 0.8 is clearly new; klein has 4 levels).
- Early previews are noise -> someone simplified `_guess` (code docstring) -> restore the sigma extrapolation.
- No preview on klein or Z-Image -> expected: the fit is Qwen's (code; session 2026-12-24). The UI still adds a live slide, with no picture in it; a Pose/Depth job shows only its skeleton or depth map.
- "There is no Stream(gpu, 0) in current thread" -> engine called off its own thread (`engines.on_own_thread` docstring) -> invariant 17.
- A job fails with "Qwen-Image-2.1-Turbo runs without CFG" -> guidance other than 1 reached Turbo (from the API or the Guidance slider; the server accepts 0 to 30) -> send `guidance` 1. On a second Extend try it means the model fell out of `NO_CFG`, which stops the retry from raising guidance.
- Qwen LoRA refused on a 64 GB Mac at the default size -> low-memory plan above 1 MP (code) -> smaller size, or FLUX.2 klein / Z-Image.
- "The LoRA didn't load (...)" -> mflux could not match the layers; `_load` released the half-built model (code) -> use a file made for that model.
- LoRA has no visible effect -> missing trigger phrase (`docs/API.md`, LoRA) -> start the prompt with one of the listed triggers. With Pose/Depth, LoRA scale 1 can look muddy; try about 0.6.
- "Things to avoid" ignored on Z-Image -> guidance left at off from another model (comment in `image.js` `useModel`) -> `useModel` in `image.js` gives each model its own guidance; keep that. The screen keeps hidden text and never drops a user's photo or text without a toast.
- Refine vs Edit confusion -> Refine reuses the result as `image` at 0.55 and redraws (`studio.useIn`); Edit keeps what is not named and needs the `edit` feature (code).
- A style chip draws unwanted objects (a studio lamp) -> style suffixes in `atelier/prompts.json` are literal prompt text (`_styles` note in that file) -> try wording on real pictures.
- One 2048² image once took 723 s instead of about 193 s; never reproduced, before the cache limit (unverified, from session 2026-12-04) -> check logs if it returns.
- Rough warm times at 1024² on an M5 Ultra, for spotting regressions: klein 3 s, Z-Image Turbo 8 s, Qwen Turbo 9 s, Qwen-Image 34 s, Z-Image 44 s (`Model.seconds` in `atelier/models.py`; `docs/STATUS.md` has more measurements).

## Verify

```bash
uv run pytest tests/test_image_models.py tests/test_loras.py tests/test_feature_gates.py tests/test_fits.py
# all must pass; no weights, no GPU needed
uv run pytest tests/test_api.py -k "preview or heic or strength"
uv run pytest                                                      # before a PR
```

These fake mflux, so they prove wiring, not pictures. For any load, run, LoRA or model change also run the real engine (needs installed weights and free GPU memory):

```bash
uv run python scripts/engine_probe.py z-image-turbo '{"prompt": "a red fox", "width": 1024, "height": 1024}'
```

Expected: `JOB 0 done`, a picture under `<data>/probes/<date>` that you open and look at.

```bash
# edit (image to image: "image" + "strength", and give width and height): upload names resolve in --uploads
uv run python scripts/engine_probe.py flux2-klein-4b '{"prompt": "make it night", "edit_image": "photo.png"}' --uploads <folder with photo.png>
# LoRA: the name is a file in <data>/loras; two params objects = two jobs on one loaded engine
uv run python scripts/engine_probe.py flux2-klein-4b '{"prompt": "a red fox", "seed": 1}' '{"prompt": "a red fox", "seed": 1, "loras": [{"name": "<file>.safetensors", "scale": 1}]}'
```

The probe calls the engine directly: it skips the server's checks and the queue (no `shape: "original"`, no `loras.check`). It refuses to start with less than 40% of RAM available and kills the run below 30% (`--floor` changes it). `--settings '{"image_precision": "8"}'` overrides for that run only. If it was not run, say "real-life verification pending". Where models are stored on the owner's Mac: maintainer-local notes are kept outside this repository.

## Related

- [image-tools-extend-control-upscale-cutout](./image-tools-extend-control-upscale-cutout.md), [memory-guard-and-low-memory-mode](./memory-guard-and-low-memory-mode.md), [model-catalog-and-downloads](./model-catalog-and-downloads.md), [job-queue-and-engine-lifecycle](./job-queue-and-engine-lifecycle.md), [avatars-and-face-swap](./avatars-and-face-swap.md), [http-api-and-lan-security](./http-api-and-lan-security.md), [mcp-server-and-prompt-helper](./mcp-server-and-prompt-helper.md), [data-storage-and-migrations](./data-storage-and-migrations.md)
- `docs/API.md` (image params, LoRA), `docs/STATUS.md` (lessons 10 to 13), `docs/LOW_MEMORY.md`, `docs/AVATARS.md`.
- Stale: `docs/ARCHITECTURE.md` says the edit class is Qwen-Image 2.1 only (file table) and describes photo edit as Qwen only; FLUX.2 klein edits too. The roadmap line in `docs/STATUS.md` "Open items" lists features that have shipped.
