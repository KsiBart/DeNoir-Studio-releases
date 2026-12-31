# Image tools: Extend, Edit area, Pose and Depth, Upscale, Remove background

> Applies to DeNoir-Studio at 221048e (origin/main), checked 2026-12-25. If the code disagrees with this page, the code wins and the page needs fixing.

## Read this when

- Extend leaves white borders, a seam, a copy of the picture or a second face, or changes the original's pixels.
- A pose or depth job fails, ignores the photo, paints white areas, or uses too much memory.
- Upscale returns a smaller factor than asked, fails with "Not enough free memory", or swaps on a small Mac.
- A cut-out gets its removed background back after another tool.
- You upgrade `mflux` or `transformers`, or change the control weights or the BiRefNet weights or code.
- You add a frame shape, a control type, or an upscale plan.

## How it works

All five are ordinary queue jobs on an uploaded file. A result is first copied to uploads with `POST /api/jobs/{id}/use`, then submitted as `params.image` (`upscale` and `removeBg` in `atelier/ui/js/views/studio.js`, `start` in `extend.js`). Checks run in `server._create_job`; the queue waits for memory in `jobs.Queue._engine_run`.

| Tool | Job | Engine | Model |
|---|---|---|---|
| Extend | `image` + `params.extend` | `mlx_image` | a Qwen-Image model with feature `extend` |
| Edit area | `image` + `params.area` | `mlx_image` + `area.py` | features `area` (changes) and `area_remove` (removals without a name) |
| Pose / Depth | `image` + `control`, `control_image` | `mlx_image` + `control.py` | `z-image-turbo` + add-on `z-image-turbo-control` |
| Upscale | `upscale` + `scale` 2 or 4 | `mlx_upscale` | `seedvr2-7b` (MLX) |
| Remove background | `remove_background` | `birefnet` | `birefnet` (PyTorch, MPS) |

### Extend

No separate model: it is the Qwen-Image edit pipeline with mflux's `mask_image` (`mlx_image.Engine._edit`).

```
upload -> outpaint.canvas(w, h, shape)  full-size canvas, original centred
       -> work size ~1 MP (QwenImage21LatentCreator.dimensions, EDIT_RESOLUTION)
       -> outpaint.work_canvas          white canvas + mask (white = paint)
       -> per try k: generate(seed + k) -> outpaint.composite -> outpaint.check
       -> first passing try, else the lowest score + params.extend_note
```

- **Canvas.** The original keeps its own pixel size; the canvas grows around it. `shape` is one of `outpaint.CHOICES`; `margin` adds `MARGIN` (1/8) of width or height on each side. A canvas less than 1.02x larger raises "The picture is already <shape>"; `server._check_extend` runs the same function so this is a 400.
- **Mask.** The paint area is widened inward to whole `TILE` (16 px) latent tiles on grown sides, because the model pins unpainted tiles to the canvas and a mixed tile keeps some white (a white line). `seam_mask` then fades it into the picture over at least one tile.
- **Putting the original back.** `composite` scales the painted canvas up to full size and pastes the original's own pixels over the centre. Only a band of `SEAM` (2 % of the shorter side) inside each grown edge is blended.
- **Why up to three seeds (`outpaint.TRIES`).** The edit model often keeps the white border, mostly on a plain studio backdrop. Try 1 runs at the job's guidance (default 1: unguided). Tries 2 and 3 change the seed and, when that guidance is <= 1 and the model is not in `NO_CFG` (Turbo), add `RETRY_GUIDANCE` 4.0 and `RETRY_NEGATIVE` (about twice the time).
- **What `check` rejects** (at `CHECK_SIZE` 512 px): more near-white pixels in the new area than in the original (`WHITE`), more textureless blocks (`FLAT`), a strip that correlates with any window of the original or its mirror (`COPY`), a colour step across the seam larger than inside the picture (`BREAK`, catches off-white borders), and more faces than the original had. The face rule needs FaceFusion (`mlx_image._faces` calls `avatars.embed`) and an original with faces.
- One result per job (`count` is ignored). `seed`, `extend_tries`, `extend_note`, `width`, `height` are written to the job. Cancel works at each step and between tries. `source_prompt` is stored for the caption only.

### Edit area

`mlx_image.Engine._area` → per area `_paint`; the geometry is `area.py`. How it works: `docs/ARCHITECTURE.md`, Edit area. Keep these:

- **Working sizes are multiples of 32** (`area.STEP`): Qwen refuses others, klein takes both. Check: `tests/test_area.py`.
- **A mask PNG from a browser canvas has an alpha channel that is opaque everywhere.** `area.marked` reads alpha only when something is see-through; reading it always marked the whole picture (2026-12-31).
- **`_Pin` is registered before `_Progress` and removed after each try**; it writes into the latents array mflux hands to callbacks. Recheck on an mflux upgrade, with one klein change on a real picture.
- **The outside comes from the upload, never from the model.** Keep `composite`.
- **Background** is `birefnet.behind`: the inverted subject mask with 1.2 % of the picture's longer side of the subject's edge in it, so the model redraws loose hair against the new background. Compared 2026-12-31 on curly hair: with the exact outline the strands keep a rim of the old light; with 3 % the hair's outline changes.
- The Object tool's click runs on its own engine thread on the CPU and unloads nothing. Under a score of 0.6 it takes the largest outline that is not most of the picture (the plant, not the leaf).

### Pose and depth

- `control.guide` flattens transparency (`engines.opaque`), applies EXIF rotation, centre-crops to the output shape (never stretches: a stretched body is another pose), then makes the control picture.
- **Depth:** Depth Anything V2 Small, near = white. **Pose:** RT-DETR finds people, ViTPose finds 17 joints, `draw_pose` draws them as an OpenPose skeleton. No person: `ValueError(NO_PERSON)`.
- The three helpers are `CONTROL_MODEL.parts` in `atelier/models.py`, each pinned to a commit, installed and removed with the add-on. They run on the CPU in float32 and are dropped after use. mflux's preprocessors are not used because their weights are non-commercial only.
- The guide is made **before** the image model loads (`Engine._generate`), so a bad photo costs no load. It is also the job's only preview.
- **Why 2601, not 2602** (`models.CONTROL_VERSION`, `ignore` of the catalog entry): 2602 also takes grey photos and copies the light areas of a depth map into the picture. mflux's own lookup would fetch a file not distilled for 8 steps, so `control.attach` loads the installed file itself.
- **Attach.** `attach` builds a `ZImageControlNet` from the loaded transformer, quantizes it like the base (`qwen.bits`) and sets `zimage.controlnet`. `generate` runs mflux's `ZImageTurboControlnet.generate_image` on that same `ZImage`, so the base is never loaded twice and plain jobs keep their own path.
- **Freed** only when the loaded pipeline is dropped: `mlx_image.Engine.unload`, called on a change of model, precision, plan, edit mode or LoRA set, or when the engine is unloaded. It stays attached after a control job.
- Strength: screen 0.5 to 1.0, API 0.1 to 1, default `CONTROL_STRENGTH` 0.8.

### Upscale

- SeedVR2 7B, one diffusion step. Asked factor is 2 or 4.
- `engines.upscale_factor` first caps the long side at `UPSCALE_MAX_SIDE` 4096 px. `mlx_upscale.factor` then lowers it to the free MLX memory at `GB_PER_MP` 5 per output megapixel. Below `MIN_FACTOR` 1.25 the job fails in words. `scale_used` records the result; the model rounds output size slightly.
- The size limit is checked before the model loads, so a picture near 4096 px is not reported as out of memory.
- MLX's buffer cache is held to `memory.need(...) - WORKING_GB` (1 GB in any low-memory plan). Uncapped it grows far past the job's need.
- Plans (`low_plans` of `seedvr2-7b`): full, `q8`, `q4`, `tiled` (`memory.low_plan`, see [memory guard](./memory-guard-and-low-memory-mode.md)). `tiled` is about 1.5x slower, so it is picked only where `q4` lowered to the memory would give less than x2 (`least_mp`). Where nothing fits, `q4` is used and stops cleanly.
- **The tiled plan** swaps, for one job: `m.transformer` for `TiledDiT` (4-bit DiT on overlapping 128-latent tiles, 32 shared, blended with `ramp`), `m.tiling_config` for `TILED_VAE` (256 px VAE tiles), and wraps `m.vae.encode`/`decode` with `counting` for progress per tile. It does not lower the factor and skips the free-memory check.
- **Why remove the wrappers:** the engine keeps `_model` and reuses it while `bits` match, and `q4` and `tiled` both use 4-bit. A wrapper left behind would tile, or report progress for, another job. The `finally` block restores transformer and tiling config and `del`s the two instance attributes.

### Transparency

- **Upscale keeps it:** the engine saves the alpha channel before SeedVR2 (which converts to RGB), resizes it and puts it back.
- **Engines that drop alpha** must be given `engines.opaque(path)`: it composites on white, so colours hidden under alpha do not return. Callers today: `control.guide` and `ltx_video`.
- **Extend does not call it** (see Gotchas).

### Remove background

- BiRefNet sees the picture at 1024x1024 (`birefnet.SIZE`); the mask is scaled back and becomes the alpha of a full-resolution PNG. EXIF rotation is applied first. No MCP tool (none for Extend or Upscale either).
- **Why the network code is vendored** (`birefnet_arch.py`): the published model needs downloaded remote code (`trust_remote_code`) plus timm, kornia and einops. The copy is trimmed to what the released weights use, imports only torch and torchvision, and keeps the checkpoint's module names, so the strict `load_state_dict` checks the port. The installer skips `*.py` (`ignore`).

## Map

| Path | Responsibility | Touch it when |
|---|---|---|
| `atelier/server.py` `_create_job`, `_check_extend`, `_check_control`, `_check_picture` | 400/409 checks | new params or limits |
| `atelier/engines/mlx_image.py` `_edit`, `_generate`, `_follow`, `_faces` | Extend tries, control run | try logic, attach order |
| `atelier/engines/outpaint.py` | geometry, mask, composite, check | frames, seams, check rules |
| `atelier/engines/control.py` | guide pictures, attach, generate | control types, mflux upgrade |
| `atelier/engines/mlx_upscale.py` | factor, plans, tiling | limits, memory, mflux upgrade |
| `atelier/engines/__init__.py` `upscale_factor`, `output_megapixels`, `opaque` | shared rules | size limit, alpha |
| `atelier/engines/birefnet.py`, `birefnet_arch.py` | cut-out, network | weights or code update |
| `atelier/models.py` `seedvr2-7b`, `birefnet`, `z-image-turbo-control`, `CONTROL_VERSION` | files, pins, peaks, plans | weights, memory figures |
| `atelier/engines/memory.py` `low_plan`, `need` | plan choice | tiled reach |
| `atelier/ui/js/views/extend.js` | frame picker and preview | any Extend geometry change |
| `atelier/ui/js/views/studio.js`, `image.js` | Upscale and Remove background buttons; Pose/Depth controls | UI behaviour |
| `scripts/upscale_check.py`, `upscale_compare.py` | real memory and quality checks | upscale changes |

## Invariants

1. **The original's pixels come from the upload, not the model.** Keep `composite` after every Extend try; without it the centre is a resampled repaint. Check: `tests/test_outpaint.py`.
2. **The Extend mask starts on whole 16 px tiles.** Otherwise a white line runs along the seam. Check: `test_mask_paints_every_latent_tile_that_holds_border`.
3. **Each `check` rule stands for a real failure** (white, flat, copy, seam break, extra face). Loosen a limit only with pictures that justify it; the tests in `tests/test_outpaint.py` must keep rejecting each case.
4. **Retry guidance only where the model takes it.** Turbo refuses guidance other than 1; keep `NO_CFG`. Check: `tests/test_api.py -k extend`.
5. **Extend geometry exists twice.** Change together:

   | `outpaint.py` | `atelier/ui/js/views/extend.js` |
   |---|---|
   | `SHAPES` + `"margin"` (`CHOICES`) | `FRAMES` |
   | `MARGIN = 0.125` | `MARGIN` (and the "+⅛ each" and "an eighth larger" texts) |
   | `1.02` "already that shape" limit in `canvas` | `1.02` in `frameOf` |
   | centring and rounding in `canvas` | `frameOf` |

   `FIRST_GUESS` (50 s) in `extend.js` is a UI estimate only. `server._check_extend` imports `outpaint`, so it needs no copy.
6. **Control weights stay at 2601** until a newer file passes the depth test (Recipe 3). Check: `test_the_add_on_fetches_one_weight_file_and_its_pinned_parts_and_removes_them`.
7. **A plain Z-Image Turbo job stays pixel-identical** (same seed) after any control change (measured so in `docs/STATUS.md`). No test covers it: compare the pixels of two real runs by hand.
8. **Tiled leaves the model as it found it**, on success, error and Cancel. Keep every patch inside the `tiled` branch, right before the `try` whose `finally` undoes it; the test fakes of the other plans have no `transformer`, so reading it there fails them (unverified history, from session notes). Check: `test_the_tiled_upscale_swaps_the_model_only_for_its_job_reports_each_tile_and_never_lowers_the_factor`.
9. **Tiled stays limited to where `q4` gives under x2.** A wider rule would tile x4 of 1024² on 48 to 96 GB Macs too, several times slower than `q4` lowered; 16 to 36 GB Macs already run `tiled`. Check: `tests/test_low_memory.py -k tiled`.
10. **In the tiled plan every long stage reports progress per tile**, because Cancel is only noticed inside `progress`. The colour correction after decode reports nothing. The `full`, `q8` and `q4` plans report nothing while `generate_image` runs.
11. **SeedVR2's MLX cache stays bounded** and its need grows with output size (`peak_gb` 46, `gb_per_mp` 16). Check: `test_upscale_memory_need_grows_with_the_output_size`.
12. **The 4096 px cap is an upper limit, not a memory guard.** Keep both the cap and the free-memory factor. Check: `test_upscale_factor_keeps_the_output_within_4096`.
13. **Transparency survives Upscale, and alpha-dropping engines get `opaque()`.** Check: `test_upscaling_a_transparent_picture_keeps_its_transparency`, `tests/test_remove_bg.py`.
14. **Never switch BiRefNet to `trust_remote_code`.** Update the vendored file instead (Recipe 4).
15. **A new job kind that lives with images goes into `screenOf`** (`atelier/ui/js/store.js`), not into each view; upscale and cut-out results are their own tiles with badges.

## Recipes

### 1. Add or change an Extend frame
1. Edit `SHAPES` (or `MARGIN`, the 1.02 limit) in `atelier/engines/outpaint.py`.
2. Make the matching change in `atelier/ui/js/views/extend.js` (invariant 5).
3. Update the shape list in the `server.py` header comment and `docs/API.md`.
4. Follow the UI rule in `AGENTS.md` about design boards.

Done when: `uv run pytest tests/test_outpaint.py` and `uv run pytest tests/test_api.py -k extend` pass, and in the running app the size in the dashed preview's badge equals the result's size.

### 2. Change the Extend check or retries
1. Edit limits or rules in `outpaint.check`, or the retry branch in `Engine._edit`.
2. Add a synthetic case to `tests/test_outpaint.py`.
3. With a model installed, extend a landscape to 9:16 and a plain-backdrop portrait to 16:9; read the app log lines `job <id>: extend try N passed|failed, score ...` (see [diagnostics](./diagnostics-tools-and-troubleshooting.md) for where the log is).

Done when: tests pass and both real pictures show no border, copy or extra person.

Keep it this way: white fill plus check and retry. The message of commit `cb51f42` records that grey fill, a blurred edge stretch and a stronger instruction all copied the border, and that guidance on every run took twice the time and left panel-like seams.

### 3. Move to newer control weights
1. Change `CONTROL_VERSION` and the `ignore` patterns of `z-image-turbo-control` in `atelier/models.py` so exactly one weight file downloads.
2. If the config changed, change `ZImageControlNetConfig.defaults_union_2_1()` in `control.attach`.
3. Update the file list and expected file name in `tests/test_control.py`.
4. On the GPU, run the same depth photo, seed and strength on old and new weights, at several strengths; look for white areas copied from the depth map. Repeat for pose.
5. Plan for existing installs before shipping. Their snapshot holds only the old file, so `control_weights()` returns None and control jobs fail with "Pose & depth control is not installed" while the model still shows as installed. The update check compares only the repo's commit (`models.check_updates`), so a change of `CONTROL_VERSION` alone offers no update: remove the add-on and install it again, or add code that handles it. See [model catalogue](./model-catalog-and-downloads.md).

Done when: tests pass, depth and pose pictures are clean, and a plain job is pixel-identical.

Keep it this way: use the 2601 weights (scaling the depth map or lowering strength did not fix 2602).

### 4. Update BiRefNet
1. Weights only: the weights are not pinned (an install or update takes the repo's latest commit). A new revision loads if the architecture is the same; otherwise `load_state_dict` fails with missing or unexpected keys.
2. Code: take `birefnet.py` from the model repo `ZhengPeng7/BiRefNet` (the current copy is from commit `e2bf8e4`), port the changes into `birefnet_arch.py`, keep module names, keep only the configuration the weights use, keep the licence notes.
3. Update the commit hash in the module docstring. There is no import script.

Done when: `uv run pytest tests/test_remove_bg.py` passes and a real Remove background job on a hair-edged photo loads and looks right.

### 5. Upgrade `mflux` (pinned `==0.25.0` in `pyproject.toml`)

The order of work, the baseline, the pin and the matrix of real runs are in [image engine, Recipe 4](./image-engine-and-loras.md#recipes). This recipe is its part for the tools.

1. Recheck what Upscale wraps: `SeedVR2.transformer` call signature, `tiling_config`, `vae.encode`/`decode` called once per tile, `VAETiler` stepping (mirrored by `vae_tiles`), `SeedVR2Util.preprocess_image` padding (mirrored by `padded`), `ModelConfig.seedvr2_7b()` and the repo it names (no `model_path` is passed). Tests: `test_vae_tile_count_matches_mflux_tiler` covers the tiler and the padding with mflux's own code, and the module's imports fail loudly if a class path moved; the other upscale tests replace `SeedVR2` with a fake, so its constructor, `generate_image` and weights are covered only by a real run.
2. Recheck what Control uses: the class paths imported in `attach` and `generate`, `ControlSpec(type="ready")`, `WeightLoader.load_single_local`, `WeightApplier.apply_and_quantize_single`, `defaults_union_2_1`. Keep `attach` loading the installed 2601 file (invariant 6): mflux's own lookup fetches another one. `test_mfluxs_control_loop_runs_on_a_plain_z_image` is the tripwire: it runs mflux's real loop at toy size.
3. Recheck Extend: `mask_image`, `output_resolution`, `QwenImage21LatentCreator.dimensions`.
4. Run `uv run pytest tests/test_control.py tests/test_low_memory.py tests/test_upscale_progress.py tests/test_long_video_edges.py` and `uv run pytest tests/test_api.py -k "extend or upscal"`.
5. On the GPU: one Extend, one pose and one depth job, a plain Z-Image Turbo job (invariant 7), and an upscale. The upscale through the probe, which has its own watchdog: `uv run python scripts/engine_probe.py seedvr2-7b '{"image": "photo.png", "scale": 2}' --uploads <folder with photo.png>`; its low-memory plans with Recipe 6.

Done when: tests pass with no skips on the Mac and the real jobs look the same as the baseline made on the old version.

### 6. Measure an upscale change on the GPU
1. Run `ATELIER_HOME=<scratch data folder with SeedVR2> uv run python scripts/upscale_check.py tiled --image start-4.jpg --size 1024x1024 --scale 2 --budget 16 --out <dir>`. Always pass `--out`: its default is a machine-specific path. The script writes into that data folder's uploads and outputs and prints a `RESULT {...}` JSON line with `plan`, `peak_gb` and `scale_used`.
   - Quality reference: same `--image`, `--size`, `--scale`, with NAME `ref` and `--force full --ref` instead of `--budget 16`.
   - Cancel test: add `--cancel-after 20`. It counts from the first "Decoding" progress call, so it only works in the `tiled` plan.
2. It is meant to run through `scripts/mlx_video_run.sh` (GPU lock, watchdog), which holds machine-local paths; maintainer-local notes are kept outside this repository. Without that wrapper `upscale_check.py` has no watchdog: run it only with no other GPU job, watch available memory, and stop it yourself.
3. Compare with `uv run python scripts/upscale_compare.py --sheet sheet.jpg <dir>/ref.png:<dir>/tiled.png`.

Done when: peak memory fits the simulated Mac, the error inside tile overlaps is close to the rest, and after Cancel `restored` shows the model's own transformer and no VAE wrappers.

## Gotchas

- Extend on a cut-out brings back the removed background -> `_edit` does `im.convert("RGB")` without `engines.opaque` (nothing in `mlx_image.py` calls it) while the Extend button is offered on every image result -> for a fix, open through `opaque()` for both the model canvas and `composite`'s source, and add a test. (code; not run on a model)
- A faint line can remain along an Extend seam -> known and open. (`docs/ARCHITECTURE.md`, Extend)
- Second Extend try fails with "Turbo runs without CFG" -> guidance sent to Turbo -> keep `NO_CFG`. (code)
- Upscale click gives "source: upload not found" -> a job id was sent as `params.source`, which the server checks as an upload -> send `image` only, and test through the button, not only the API. (session 2026-12-04)
- x2 gives much less than x2 on a small Mac -> the factor was lowered to free memory; check `scale_used` and which plan `low_plan` chose. (code)
- Code calling `birefnet.Engine.mask` gets a 1024x1024 mask -> resize it before compositing, or use `cut_out`. (code)
- Loading SeedVR2 looks free in a memory measurement -> building the model object loads nothing -> measure a whole upscale. (unverified, from session 2026-12-04)
- First x4 upscale shows about 2 min in the queue but takes much longer -> `TYPICAL` in `atelier/ui/js/views/queue.js` is flat until history exists and ignores the server estimate. Open. (code)
- Cancel does nothing for a while during an upscale -> outside the `tiled` plan no progress is reported while SeedVR2 runs, so Cancel lands only when `generate_image` returns. (code)
- No live preview on Z-Image, or a control job shows one static picture labelled as preview -> only Qwen models send step previews -> not a bug. (code)
- Pose lost at low strength -> it is lost at 0.65 and under (`docs/STATUS.md`), although the screen slider goes down to 0.5; raise it towards the default 0.8.
- Muddy pictures with Pose or Depth plus a LoRA -> lower the LoRA to about 0.6 (the screen hints above 0.6). (code)
- Depth moves faint distant objects, and many control pictures come out nearly black and white -> seen on the 2601 weights, open. (`docs/STATUS.md`)
- A warm Z-Image with control attached holds about 8 GB more until unload -> by design; the queue's memory wait runs only when the engine is not loaded. (code; size from `docs/STATUS.md`, ~8.4 GB)
- `tiled` has only run on simulated 16 and 24 GB Macs and skips the free-memory check -> run once on a real 16 GB Mac; add a check if it goes over (`shortcut:` comment in `mlx_upscale.py`). (code)
- Add-on Install button, native window and reuse of a control job's settings were not clicked through. (unverified, from session 2026-12-24)
- HEIC or broken uploads -> the upload route converts HEIC with `sips`, job creation refuses unreadable pictures; `_readable` covers HEIC files already stored for the image engine. (code)
- Extend picker wider than the picture -> in `atelier/ui/style.css`, `.extend-pop` (floating) is capped to the window and `.extend-pop.docked` follows the toolbar's width; check both. (unverified history, from session 2026-12-05)

## Verify

No models needed (run `uv sync` first; `tests/conftest.py` sets a temporary data folder):

```bash
uv run pytest tests/test_outpaint.py tests/test_control.py tests/test_upscale_progress.py tests/test_remove_bg.py tests/test_long_video_edges.py
# expected: 38 passed
uv run pytest tests/test_api.py tests/test_low_memory.py -k "extend or upscal or tiled or tiles or vae_tile or remove_background"
# expected: 13 passed
```

The counts are for an Apple Silicon Mac; where `mflux` or MLX cannot be imported, the tests that need them are skipped.

`tests/test_long_video_edges.py` is here for its upscale size-limit case. These tests use fakes (and a toy random model for the control loop); they do not show that a model produces a good picture. After an engine change, run one real job per touched tool and say so in the PR (`AGENTS.md`).

## Related

- [Image engine, edits and LoRAs](./image-engine-and-loras.md), [memory guard](./memory-guard-and-low-memory-mode.md), [model catalogue](./model-catalog-and-downloads.md), [job queue](./job-queue-and-engine-lifecycle.md), [HTTP API](./http-api-and-lan-security.md), [avatars](./avatars-and-face-swap.md) (uses the cut-out), [UI screens](./ui-screens.md)
- `docs/ARCHITECTURE.md` (Pose and depth, Extend, Upscale, Remove background), `docs/API.md`, `docs/LOW_MEMORY.md` ("SeedVR2 on 16 GB", "Progress and Cancel"), `docs/STATUS.md` (measurements)
- Stale: `docs/BACKLOG.md` still says Extend is "to merge" and pose and depth "In progress"; both are in main.
