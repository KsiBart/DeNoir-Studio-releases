# Video engine and long video

> Applies to DeNoir-Studio at 221048e (origin/main), checked 2026-12-25. If the code disagrees with this page, the code wins and the page needs fixing.

## Read this when

- You change `atelier/engines/ltx_video.py`, `atelier/long_video.py` or `atelier/posters.py`.
- You bump `diffusers` (pinned in `pyproject.toml`), `torch` or `av`.
- A video needs about three times the usual memory, or fails at the very end.
- Clips come back dark or blocky, ignore the prompt, drift, jump at a join or lose sound sync.
- A long video ends shorter than asked, or its clip count in the UI is wrong.
- Progress races ahead of the GPU, Cancel reacts late, or loading looks frozen.
- You add another video engine or change what a video job writes on `params`.

## How it works

LTX-2.5 runs through diffusers on PyTorch MPS. `Engine.run` in `ltx_video.py` makes **one clip**. A video longer than one clip is **one job** that calls the engine once per clip and joins the results (`long_video.run`).

```
jobs.Queue._run ── long_video.is_long? ── no ──> _engine_run ──> ltx_video.Engine.run ──> MP4
                          │ yes
                          v
                 Queue._long ──> long_video.run
                     for each clip: _engine_run (memory check) ──> Engine.run ──> MP4 + tail .npz
                     clip 1 only: its first frame becomes the anchor (when there is no start image);
                     later clips are shown only the faces in it
                     join(parts) ──> one MP4 (picture re-encoded, sound crossfaded and levelled)
```

An avatar video reaches the same two branches through `avatars.run`, whose `ltx_video` step also tests `is_long`.

`_engine_run` waits for free memory only when the engine is not loaded yet (`name not in engines._loaded`), so in a long video that is normally the first clip; later clips reuse the loaded engine and rely on the engine's own cap and plan.

**Loading** (`Engine._pipes`): find the snapshot folder (`_snapshot`), read the weight files ahead (`engines.read_ahead` over `PARTS`), load `LTX2Pipeline` in bfloat16, switch `double_precision` off, turn on tiled decoding, load the latent upsampler, then derive the image-to-video and condition pipelines with `from_pipe`. The three pipelines share one set of weights. The setting `video_cpu_offload` swaps `pipe.to("mps")` for diffusers' model CPU offload.

**Three engine paths**, chosen by `memory.low_plan` (see [memory guard](./memory-guard-and-low-memory-mode.md)):

| Path | When | Code |
|---|---|---|
| full torch | the model fits, or Low-memory mode is Off | `_pipes(low=False)` |
| `mlx-q8` | first low-memory plan where `mlx` is installed | `_mlx_start`, `_mlx_pipes`, `_clip_mlx` ([MLX engine](./mlx-video-low-memory-engine.md)) |
| `stream` | torch fallback when MLX is missing or cannot start | `_pipes(low=True)`, `_streamed` |

**Two modes**, one distilled transformer, fixed sigma schedules, no guidance (`UNGUIDED`):

| Mode | `params.fast` | Stages |
|---|---|---|
| Best (default) | false | "Draft": `DISTILLED_SIGMA_VALUES` at half width and height, then latent upsample x2, then "Refine": `STAGE_2_DISTILLED_SIGMA_VALUES` at full size |
| Fast | true | one `DISTILLED_SIGMA_VALUES` pass at full size |

In Best both stages use one `torch.Generator`, so stage 2 continues the noise stream. Stage 2 must be given `width` and `height`: the condition pipeline sizes its mask from them.

**Draft preview**: Best only, after the draft stage and before "Upscaling". `draft_preview` (or `draft_preview_mlx`) decodes one latent frame to JPEG into `engines.PREVIEWS`; `GET /api/jobs/{id}/preview` serves it. It swallows every error.

**Start image**: `params.image` is an upload name. `engines.opaque` flattens transparency onto white. A plain clip uses the image-to-video pipeline; a clip of a long video uses the condition pipeline. With a start image the prompt may be empty (`engines.video_prompt` returns `STILL_MOTION`).

**End photo** (`params.end_image`): the clip goes through the condition pipeline with the end picture as a keyframe at latent index -1 (and `image` at 0). diffusers dates a keyframe at the first of the 8 frames its latent stands for; `ContinuePipeline.last` moves it to the clip's very last frame. One clip only: the server refuses a length that `is_long`, and the screen says so under the button.

**Sound** is generated with the picture. The torch path passes `audio[0]` to diffusers' `encode_video`. The MLX path decodes sound first (`_sound_mlx`), then streams frames into the MP4 a chunk at a time.

**Sizes, frames, fps, length**:

- Width and height snap to 64 px in 256-1920 (`ltx_video._snap`, `engines.GRID`). "Original" shape is `engines.fit`.
- LTX needs `8n+1` frames. The engine rounds the request **down** (`(frames - 1) // 8 * 8 + 1`); the recorded `params.frames` is not rewritten.
- `params.frames` of a long video is the whole length, `seconds x fps + 1`.
- Defaults are 1280x704, 121 frames, 24 fps (`Model.defaults` of `ltx-2.5` in `atelier/models.py`).
- The limit is `long_video.LONGEST_SECONDS = 90`. `atelier/server.py` refuses fps outside 8-60 and frames outside `9 .. 90*fps+1`. The UI offers `LENGTHS = [3, 5, 10, 15, 30, 60, 90]` (`ui/js/views/video.js`). The MCP tool `generate_video` clamps seconds to 2-90 (`atelier/mcp_server.py`).

**When a video becomes joined clips**: only above the longest **single** clip on this Mac, `memory.clip_cap(model, later=False)`. The clips are then at most `memory.clip_cap(model)` long. That is shorter on small Macs, because a later clip is budgeted as one `CONDITION_S = 7` s longer (it carries the previous second and the anchor).

| Mac memory (with `mlx` installed, mode Auto) | `single_clip_seconds` | `clip_seconds` |
|---|---|---|
| 16 GB | 11 | 5 |
| 24 GB | 15 | 13 |
| 32 GB and up | 15 | 15 |

`long_video.plan` makes the fewest clips on the 8n+1 grid. Each clip after the first repeats `engines.overlap(fps)` frames (25 at 24 fps), so `clips = ceil((frames - overlap) / (longest - overlap))`. At 15 s clips and 24 fps: 20 s = 2, 30 s = 3, 45 s = 4, 60 s = 5, 90 s = 7. The 15 s ceiling is `Model.clip_seconds`: longer single clips stalled in their second half ([LONG_VIDEO.md](../LONG_VIDEO.md)).

**What keeps clips continuous**:

| Mechanism | Where | What it does |
|---|---|---|
| Tail | `params.last_frame` -> `_tail` -> `params.tail` | The clip's last 25 frames and its sound latents go into an `.npz` in the uploads folder. The next clip takes the frames as a video condition at index 0. No video codec in between |
| Sound prefix | `SoundScheduler.prefix` / `noise` | LTX conditions sound on nothing, so after every step the first second of sound latents is replaced by the previous clip's, noised to that step's level |
| Anchor | `params.anchor`, `faces.boxes`, `faces.close_up`, `ContinuePipeline` | **Only the faces** of the start image (or of clip 1's first frame), brought close (the biggest is 45 % of the height, at most 3 times closer), as a keyframe dated one second before the clip (`ContinuePipeline.BEFORE`), as an earlier moment of the shot. No face found: no keyframe |
| A seed per clip | `long_video.run` | Clip i (from 0) runs with `params.seed + i`; `params.seed` is clip 1's, so a re-run repeats the whole video |
| Hidden prompt | `long_video.clip_prompt` | A sound sentence on every clip (none when the prompt names both music and speech, `long_video.sound`); `CONTINUE` and `SOUND_ON` on clips 2..n. `params.prompt` stays as typed |
| Join | `long_video.join` | Drops the repeated second, blends 8 frames, level-matches (within 12 dB) and crossfades sound over up to 0.5 s (`mix`), pulls colour (`grade`) and loudness (`level`) part of the way back to clip 1 |

The colour pull is partial and capped (`SOFT`, `SAT_CAP`, `CON_CAP`, `LOUD_UP`, `LOUD_DOWN`) because full per-channel matching made later clips milky.

**Notes on the job** (`long_video.run` writes on `job.params`):

| Key | Meaning |
|---|---|
| `seed`, `segments` | set before the first clip |
| `duration` | real joined length in seconds |
| `long_note` | only when short: "Stopped · 30 s kept (2 of 4 clips)" or "Clip 3 of 4 didn't finish (reason) · ..." |
| `kept_clips` | only when short: clips in the result |
| `low_memory` | copied up from any clip that ran a low-memory plan |

Stop or a failed clip **after at least one finished clip** ends the job as `done` with the joined finished clips. With no finished clip the job is cancelled or failed as usual. Stop after the last clip, or during the join, is ignored. Exception: an avatar video. The cancel flag stays set, so the next `progress()` call in `avatars.py` (face lock or "Measuring the likeness") raises and the job ends `cancelled`, with the joined video still in its outputs. In the UI, "Make the rest · n clips" submits a **new** job with `params.rest_of` = the stopped job's id; it does not append to the first video. `Queue._long` finds the kept video (`long_video.kept_video`) and `run` makes the first clip as a later clip: it opens on the kept video's last second and sees the faces of the first picture of the first video in the chain, with the continuation prompt. The repeated second is dropped at the end (`join(skip=...)`). The picture only: the sound latents are not in a finished video, so the sound starts fresh. The server moves a seed that one of the kept clips had to the next clip's (`server._check_rest`).

**MLX fallback** (`_mlx_start`): the stage reads `FALLBACK` = "Loading model · using the slower low-memory engine" and the torch `stream` path runs.

| Cause | Effect on later videos |
|---|---|
| `prequant.NoSpace` (no room for the prepared files) | this run only; the next clip or video tries MLX again |
| import failure or any other error while preparing or building | `memory.MLX_VIDEO = False` until the app restarts |
| Stop while preparing | the job stops; no fallback |

A failure **inside** a clip does not fall back.

**Posters**: `posters.add` runs after every finished job and, for each video output, writes `<name>.poster.jpg` (768 px long side); it sets `params.duration` when the run did not. Older videos get theirs on `GET /api/jobs/{id}/poster`. `posters.frame` also serves `POST /api/jobs/{id}/frame`.

## Map

| Path | Responsibility | Touch it when |
|---|---|---|
| `atelier/engines/ltx_video.py` | load, plans, modes, start image, tail, sound scheduler, decode, previews | anything about one clip |
| `atelier/long_video.py` | clip planning, hidden prompt, run loop, join | length, continuity, what Stop keeps |
| `atelier/engines/__init__.py` | engine registry, `GRID`, `fit`, `overlap`, `video_prompt`, `read_ahead`, `opaque`, `output_path` | shapes, overlap, adding an engine |
| `atelier/jobs.py` | `Queue._run`, `_long`, `_engine_run` (memory check per clip, wait before a load, one retry) | see [job queue](./job-queue-and-engine-lifecycle.md) |
| `atelier/engines/memory.py` | `low_plan`, `clip_cap`, `need`, torch memory helpers | see [memory guard](./memory-guard-and-low-memory-mode.md) |
| `atelier/models.py` | `ltx-2.5` entry: `ignore`, `peak_gb`, `gb_per_s`, `clip_seconds`, `low_plans` | see [model catalogue](./model-catalog-and-downloads.md) |
| `atelier/posters.py` | posters and frame extraction | tiles, "use this frame" |
| `atelier/ui/js/views/video.js` | `clipsOf` (copy of `plan`), Length and Quality rows, "Make the rest" | see [UI screens](./ui-screens.md) |
| `atelier/engines/faces.py` | where the faces are in a picture (macOS's own detector, through the `Quartz` bindings pywebview brings), and the picture brought close to them | which part of the anchor later clips see |
| `tests/test_long_video_rest.py` | "Make the rest": what it goes on from, its seed and length, the clip count on the screen | `rest_of`, `clipsOf` |
| `docs/LONG_VIDEO.md`, `docs/long-video/` | the measurements behind the choices | before changing a continuity constant |
| `tests/test_video_plans.py`, `test_video_preview.py`, `test_long_video_edges.py`, `test_long_video_faces.py`, `test_api.py` | no-GPU tests | every change here |

## Invariants

1. **Load from the snapshot folder, never the repository id.** By id, diffusers downloads the whole 174 GB repository, including parts the app skips (`ignore` in `models.py`: `transformer_full`, distilled LoRAs, `prompt_enhancer`); with `local_files_only` it rejects the partial snapshot. Check: every `from_pretrained` and `load_config` in `ltx_video.py` takes a path under `_snapshot(model.repo)`, and `prompt_enhancer=None` stays.
2. **Pass `dtype=torch.bfloat16` to `from_pretrained` and to both `from_pipe` calls.** diffusers 0.43 ignores `torch_dtype=` here and loads float32; `from_pipe` without `dtype` converts the **shared** weights to float32 in place (66 -> 182 GB). The Mac runs out of memory and video becomes very slow. Check: `grep -n "from_pretrained\|from_pipe" atelier/engines/ltx_video.py` (every call that loads torch weights or derives a pipeline has `dtype=`; the `AutoConfig` and scheduler calls load no weights); on a real full-path run the Monitor shows about 66 GB held by the video engine, not about 180.
3. **Keep the distilled model unmodified: no LoRA, no guidance, no extra steps, no float64.** The repository's distilled LoRA is for the full transformer and gave dark, blocky frames that ignored the prompt. Guidance or a step count loses quality, so the screen has no steps or guidance sliders. Metal has no float64, so `double_precision` is switched off on the transformer and connectors after loading. Check: `UNGUIDED` is all 1.0 / 0.0 and reaches every pipeline call through `shared`.
4. **Decode in tiles** (`vae.enable_tiling()`, `use_framewise_decoding = True`). Decoding 121 frames at 1280x704 in one piece exhausted 256 GB, at the very end of the run. Check both lines survive any loading refactor.
5. **Call `torch.mps.synchronize()` in the step callback.** Metal work is queued, so without it the bar jumps ahead and Cancel reacts late.
6. **Free torch GPU memory only through `memory.empty_torch_cache` / `free_torch_modules`.** A raw `torch.mps.empty_cache()` after a large model holds the Python lock and freezes the server. Check: `grep -rn "torch.mps.empty_cache" atelier` finds only `engines/memory.py` and `_release` in `engines/mlx_video/text.py` (after the small encode); `tests/test_gil.py` covers the helpers (skipped without an Apple GPU).
7. **Any new weight folder that `_pipes` loads must be in `PARTS`.** Otherwise it loads slowly with no progress and no way to cancel. Weights read through memory mapping from a slow drive once froze the server long enough to look like a crash (unverified, from session 2026-12-04).
8. **The out-of-memory wording and the retry rule move together.** The engine raises `NO_MEMORY`; `jobs.py` retries once when the message contains "out of memory" or "not enough memory" **and** `engines.unload_idle` freed another idle engine. Change the wording and the match in one commit.
9. **The clip plan exists more than once.** `long_video.plan` + `rest_plan` + `is_long` (server), `clipsOf` in `video.js`, and a copy in the iPhone app (separate repository; unverified, not checkable from here). `engines.overlap` rounds half up to match JavaScript. Both `clip_seconds` and `single_clip_seconds` must be used, or small Macs show a wrong count.
10. **`fit` in `engines/__init__.py` mirrors `fit` in `ui/js/views/studio.js`.** Change both; no shared test covers the pair.
11. **Hidden text never reaches `params.prompt`**, or Reuse and Info show words the user did not type.
12. **Finished work is never thrown away late.** `Cancelled` passes through broad handlers; a failed anchor frame is optional; Stop at "Joining clips" is ignored; a half-written MP4 is deleted (`_removed_on_failure`, and the `except` around `join`). Check: `tests/test_long_video_edges.py`.
13. **Reset `SoundScheduler.prefix` for every run** (`sound.prefix = None`): the scheduler object lives on the cached condition pipeline. `last_frame` must select that pipeline, or `_tail` cuts stale latents.
14. **Stage strings, param names and error sentences are an API.** `step i/n`, `Clip i of n · ...`, `Joining clips`, `long_note`, `kept_clips`, `segments`, `clip_seconds`, `single_clip_seconds` are read or shown by the web UI and, through the REST API, the iPhone app (its side is not checkable from here). A rename needs a matching change in both.
15. **Videos never start on their own or loop** (`media` in `ui/js/ui.js`, `player` in `ui/js/kit.js`). A `<video>` used as a still keeps `#t=0.1`, or WebKit draws a blank tile.
16. **No two clips share a seed (the rest of a stopped video included), and a later clip never sees the whole first picture.** With clip 1's noise a later clip plays clip 1 again; LTX copies whatever a keyframe holds, so the whole picture brings the opening scene back, also at a lower strength or placed before the clip. The faces are dated before the clip: inside it they hold less well over a minute; and brought close, because a face a few latent cells big says too little ([LONG_VIDEO.md](../LONG_VIDEO.md), 2026-12-25). Check: `tests/test_long_video_faces.py`, and the seeds in `test_a_long_video_is_one_job_of_joined_clips`.
17. **Scripts import `atelier` before any Hugging Face library**, or they use the default cache and download the model again.

## Recipes

### Change the longest single clip
1. Measure peak memory and watch the frames at the new length on real hardware (see Verify).
2. Edit `clip_seconds`, `gb_per_s` and `peak_gb` on the `ltx-2.5` entry in `atelier/models.py`.
   The `mlx-q8` growth per second is the last number of its `low_plans` entry.
3. Check `clip_cap` results for 16, 24, 32 and 256 GB (`test_a_small_mac_makes_shorter_clips_and_says_so` in `tests/test_video_plans.py`), and update the expected numbers there and in `tests/test_api.py` (`test_video_length_is_checked` asserts `clip_seconds == 15`).
4. Update the clip counts in [LONG_VIDEO.md](../LONG_VIDEO.md) and the MCP docstring of `generate_video`.

Done when: `uv run pytest tests/test_video_plans.py tests/test_api.py -q -k "video or clip or plan or need"` passes and a real clip of the new length keeps moving to its end.

### Change the longest video or the offered lengths
1. `LONGEST_SECONDS` in `atelier/long_video.py` (the server check reads it).
2. `LENGTHS` in `atelier/ui/js/views/video.js`.
3. The clamp and the docstring in `generate_video` (`atelier/mcp_server.py`).
4. The "up to 90 s" line in the docstring at the top of `atelier/server.py`.
5. The tests that hard-code 90: `test_the_longest_video_is_90_seconds_and_one_frame_more_is_refused` and the `"2162"` case in `tests/test_edge_routes.py`, and `test_video_length_is_checked` in `tests/test_api.py`.
6. The iPhone app has its own copy (unverified, not checkable from here): flag it in the change description.

Done when: `uv run pytest tests/test_edge_routes.py tests/test_api.py -q` passes, and the Length row shows the right "Joined from n clips".

### Change continuity (overlap, anchor, prompt sentences, join)
1. Read the Continuity sections of [LONG_VIDEO.md](../LONG_VIDEO.md): each constant has a measured reason.
2. Overlap: `engines.overlap`, then `clipsOf` in `video.js`, and `CONDITION_S` in `memory.py`.
3. Keep the tail lossless (`.npz`), a seed per clip, and the anchor to its faces (Invariant 16).
   Test with something that crosses the picture and leaves it (a train), in Fast and in Best, and with a person who turns away before the join and comes back after it: the first shows a restarted action, the second a changed face.
4. Keep the colour and loudness correction partial and capped.

Done when: `uv run pytest tests/test_api.py -q -k "join or sound_of_each or long_video"` and `uv run pytest tests/test_video_plans.py tests/test_long_video_edges.py tests/test_long_video_faces.py -q` pass, and a real joined video has been watched and listened to across every join.

### Change what Stop or a failure keeps
1. Edit the `except` branches and the tail of `long_video.run`.
2. A new value written by the run goes into `params`, and into `RETRY_DROP` in **both** `ui/js/views/studio.js` and `ui/js/views/monitor.js`.
3. Keep the "Stopped" prefix: `video.js` and `studio.js` test `^Stopped`.

Done when: `uv run pytest tests/test_long_video_edges.py -q` and `uv run pytest tests/test_api.py -q -k "long_video or failed_clip or stop_keeps"` pass.

### Upgrade diffusers
Change the exact pin in `pyproject.toml`, `uv sync`, then re-check each of these:
1. `dtype=` still honoured by `from_pretrained` and `from_pipe` (Invariant 2). Measure the loaded size.
2. `double_precision` is still the attribute that controls float64 RoPE.
3. Imports from the submodules of `diffusers.pipelines.ltx2` (`pipeline_ltx2_condition`, `latent_upsampler`, `utils`): `LTX2VideoCondition`, `LTX2LatentUpsamplerModel`, `DISTILLED_SIGMA_VALUES`, `STAGE_2_DISTILLED_SIGMA_VALUES`, `DEFAULT_NEGATIVE_PROMPT`, `LTX2_5_IMAGE_CRF`.
4. `SoundScheduler`: the `step` signature, `step_index`, `sigmas`, the packed latent layout, and that the condition pipeline still calls the `audio_scheduler` you assign.
5. Condition `index` meaning (latent frame), `image_crf` / `crf` arguments, `encode_video` accepting an iterator, `enable_tiling` / `use_framewise_decoding`, `_tail`'s audio rate attributes.
6. The MLX plan (weightless pipelines, `_execution_device` override, key maps) and the `stream` plan (`_streamed`): run `uv run pytest tests/test_mlx_video.py tests/test_mlx_video_decode.py tests/test_mlx_video_text.py -q`. A break while the MLX plan prepares or builds its pipelines (`_mlx_start`) is silent: only "using the slower low-memory engine" and a warning in the log. A break inside a clip, or in `_streamed`, fails the job.
7. Both modes plus one long video on real hardware. The tests use fakes or tiny random models and do not run the real torch pipeline.

Done when: all seven are checked, the loaded size is about 66 GB, and no fallback warning appears in the log.

### Add another video engine
1. `atelier/engines/<name>.py` with class `Engine` (`run`, `unload`); register it in `ENGINES` and `GRID`; add the model in `atelier/models.py`.
2. Contract, as `ltx_video` does it: ask the memory guard before loading; load from a local folder in bfloat16; synchronise the GPU before reporting progress; let `Cancelled` through every handler; write only to `output_path()`; delete half-written files; free memory through the helpers.
3. Remove the single-model assumptions: `step("ltx_video", ...)` in `atelier/avatars.py`, `"ltx-2.5"` in `atelier/mcp_server.py`, `videoModel()` in `video.js` (first installed video model), LTX-only sizes and lengths, and the prompt helper.
4. If the model sets `clip_seconds` (so long videos are joined), `run` must also honour `params.last_frame` (return `[mp4, npz]`, the `.npz` holding `frames` and `audio`), `params.tail` and `params.anchor`, as `long_video.run` expects.
5. Check the licence of **every** component (VAE, text encoder, helpers), not only the model card. [MODELS_RESEARCH.md](../MODELS_RESEARCH.md) records video models skipped because of their licence.

Done when: a job of the new model finishes through the queue, Cancel works during load and steps, and an LTX job still works after it.

## Gotchas

- **About 180 GB instead of about 66-74 GB** -> a pipeline was loaded or derived without `dtype` -> Invariant 2 (code; session 2026-12-03).
- **A huge download (up to the whole 174 GB repository) starts on Generate** -> a load by repository id -> pass the snapshot folder (code; session 2026-12-03).
- **First run fails on MPS with a float64 error** -> RoPE in double precision -> switch `double_precision` off (code).
- **Run fails at the very end** -> whole-clip decode -> keep tiling (code).
- **Fast looks broken: dark, blocky, off-prompt** -> distilled LoRA on the distilled transformer -> remove it; `peft` is not a dependency (code). Keep it this way: older notes saying Fast needs a LoRA are history.
- **Looks removable but is not**: `torchvision` is imported by nothing in the LTX engine, yet LTX-2.5's Gemma processor fails without it; `av` writes the MP4 and its sound (code: `pyproject.toml`).
- **Install stops with "Request access on ..."** -> the model repository is gated -> accept its licence on Hugging Face, then sign in under Settings → Network (group "Hugging Face") with a read token from that account (code: `atelier/models.py`; `README.md`).
- **"Loading model · preparing the GPU" sits unchanged for 25-47 s** -> moving weights to Metal has no progress of its own -> not a hang (unverified, from session 2026-12-04).
- **The app seems to die during a first load from a slow drive** -> paging weights in while something else touches the drive or MPS -> keep `read_ahead`, and never call torch MPS counters from the Monitor thread (code; session 2026-12-04).
- **A clip waited for enough memory and still ran out** -> the cap was computed from `vm_stat` alone, lower than the `available` figure the wait used -> `memory.budget` takes the larger of the two; keep it so (code; `memory.budget`).
- **After an MLX fallback the first video is short of memory** -> the queue had waited for the `mlx-q8` need, and `stream` needs more -> after a permanent fallback (`MLX_VIDEO = False`) `low_plan` returns `stream`, so the next wait asks for it (code).
- **A long video is lost at the join** -> if `join` raises (full disk, encoder error), the `finally` deletes every part -> free space before re-running; if you change this path, keep the parts until the output is written (code).
- **Hidden `.<job>.part<i>.mp4` files in the outputs folder, or hidden `.npz` / `.png` files in the uploads folder** -> the app quit or crashed mid-run; no cleanup code for them was found -> they are safe to delete once no job is running (code).
- **A re-run from the Monitor screen carries an old "Stopped" note** -> `RETRY_DROP` in `monitor.js` lacks `long_note`, `kept_clips`, `segments`, which `studio.js` has -> add them, or import the exported list (code).
- **"Stopped · 30 s" next to a different asked length** -> `params.frames` is the request, `params.duration` the result -> show `duration` for the video (code).
- **The MCP docstring says each clip starts from the previous last frame** -> stale: it is the last second of picture and sound plus an anchor (code).
- **Sound fades inside a clip, or clip 1 has a ringing tone** -> model behaviour; the leveller may add at most 9 dB (`LOUD_UP`; [LONG_VIDEO.md](../LONG_VIDEO.md)).
- **After a join the opening plays again, or the contrast jumps** -> a shared seed, or more of the first picture than its faces in the keyframe -> Invariant 16; `grade` cannot hide it (code; [LONG_VIDEO.md](../LONG_VIDEO.md)).
- **A person looks different after a join** -> no face was found in the first picture (turned away, or very small), so nothing holds it but the last second; or the person left the frame and came back, the hardest case -> start from a picture that shows the face well (code: `faces.boxes`).
- **The rest of a stopped video moves the wrong way, or shows another person** -> the job had no `params.rest_of`, only the last frame as `image` (an older client) -> send `rest_of` ([LONG_VIDEO.md](../LONG_VIDEO.md#make-the-rest-2026-12-25)).
- **A speech check finds "Thank you." in wind** -> a known Whisper invention -> check level and spectrum too ([LONG_VIDEO.md](../LONG_VIDEO.md)).
- **A probe run is killed on a busy Mac** -> the watchdog in `scripts/engine_probe.py` (kills under 30 % of RAM available), not the engine -> close other models and run it again (code).
- **Likeness is lost in an avatar video** -> LTX drifts on its own; the video is face-locked afterwards only when `face_lock` is on, the feature is enabled and FaceFusion is installed (`params.face_lock` records what ran), see [avatars](./avatars-and-face-swap.md) (code).
- **Reference figures, Best at 1280x704 on a 256 GB Mac** -> not a regression: 5 s about 53 s and about 72-80 GB peak; 10 / 15 / 20 s clips peak about 85 / 93 / 101 GB (99.7 GB for 15 s from a start frame); 60 s as joined clips about 14 min, about 97 GB (measurements in `docs/STATUS.md`, `docs/LONG_VIDEO.md`). Much slower single runs were cold loads or a Mac holding other models (unverified, from sessions 2026-12-04 to 2026-12-06).
- **A video tile is blank or a phone fetches whole MP4s to draw it** -> WebKit draws nothing for a paused video without a time fragment -> use the poster (`/api/jobs/{id}/poster`); `posters.remove` takes it away with the video (code).
- **Reusing a result must not download and upload it again** -> `POST /api/jobs/{id}/use` copies it into the uploads; `/frame` does the same for one frame (code).
- **Prompt refused or odd with only chips** -> without the prompt helper the client appends camera, then motion; strip motion first, then camera, to recover the typed text. A prompt may be empty only with a start image (code).
- **A separate "long video" control seems missing** -> there is one Length row for every length, with "Joined from n clips" under it; keep it that way (code). Two controls once showed contradicting lengths (unverified, from session 2026-12-06).
- **"LTX runs on MLX like the images"** -> only the `mlx-q8` plan does; the full and `stream` paths are PyTorch MPS, so check which path ran before debugging (`params.low_memory`, the log) (code).
- Keep it this way: long videos are clips of at most 15 s; one 20 s clip stalled, six 10 s clips drifted in colour, and last-frame-only hand-over drifted in face, scene and sound ([LONG_VIDEO.md](../LONG_VIDEO.md)).

## Verify

No GPU and no weights needed (seconds; the tests use a temporary data folder):

```
uv run pytest tests/test_video_plans.py tests/test_video_preview.py tests/test_long_video_edges.py tests/test_long_video_faces.py tests/test_long_video_rest.py -q
```

Expected: `34 passed`. Without `mlx`, two of them are skipped; without `mflux`, one more.

```
uv run pytest tests/test_api.py -q -k "long_video or clips_join or sound_of_each or join_levels or failed_clip or stop_keeps or video_length or original_shape or poster or start_image_needs"
```

Expected: `15 passed`, the rest deselected.

Also `tests/test_low_memory.py`, `tests/test_gil.py`, `tests/test_read_ahead.py` when you touch plans, memory or loading. `test_the_queue_waits_for_each_clip_of_a_long_video_by_its_own_length` (in `tests/test_low_memory.py`) has flaked under load (unverified, from a session); rerun it alone.

These tests do not prove that video works. A real run loads tens of GB and can take the Mac down, so run it only when you may use the GPU, with nothing else heavy running, under the watchdog:

```
uv run python scripts/engine_probe.py ltx-2.5 '{"prompt": "waves on a shore", "frames": 49, "fps": 24}'
```

It runs `Engine.run` for one clip and reports time and peak footprint. It starts only with at least 40 % of RAM available and writes to `<data>/probes/<date>`.

A long video needs `long_video.run`:

```
uv run python scripts/mlx_video_app_check.py long30 --long 30 --out <folder>
```

Always pass `--out` (the default is a path that exists only on one machine). This script needs `mlx` and has **no** memory watchdog of its own; its guarded wrapper `scripts/mlx_video_run.sh` depends on setup that maintainer-local notes, kept outside this repository, describe. It copies the MP4 to `<folder>/long30.mp4`: watch and listen to it.

## Related

- [Job queue and engine lifecycle](./job-queue-and-engine-lifecycle.md), [memory guard](./memory-guard-and-low-memory-mode.md), [MLX video engine](./mlx-video-low-memory-engine.md), [model catalogue](./model-catalog-and-downloads.md), [HTTP API](./http-api-and-lan-security.md), [MCP server](./mcp-server-and-prompt-helper.md), [UI screens](./ui-screens.md), [avatars](./avatars-and-face-swap.md)
- [docs/LONG_VIDEO.md](../LONG_VIDEO.md): measurements and pictures. Stale in places: it says the join level-matches "within 6 dB" (`mix` allows 12 dB), and its statement that a 128 GB Mac "streams" a 15 s clip predates `mlx-q8`, and its "every clip" memory check is a wait only when the engine is not loaded.
- [docs/MLX_VIDEO.md](../MLX_VIDEO.md), [docs/LOW_MEMORY.md](../LOW_MEMORY.md): the low-memory plans.
- [docs/STATUS.md](../STATUS.md): the "Hard-won lessons" list still applies; its status date is old.
