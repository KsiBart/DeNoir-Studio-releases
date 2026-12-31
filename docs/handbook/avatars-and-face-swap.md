# Avatars and face swap

> Applies to DeNoir-Studio at 221048e (origin/main), checked 2026-12-24. If the code disagrees with this page, the code wins and the page needs fixing.

## Read this when

- You change `atelier/avatars.py`, `atelier/engines/facefusion.py`, `atelier/engines/face_embed.py`, or the Avatars or Face Swap screen.
- A result says "Face not locked", a face is the wrong one, or the likeness number looks wrong.
- Reference pictures went missing, an avatar is stuck in "Drawing", or a draft cannot be used.
- FaceFusion fails to install, fails on video, or you want to change its version or command line.
- You add a step, a parameter or a field to avatar jobs or records.
- A change touches consent, the text block or FaceFusion's content check.

## How it works

An avatar is a fictional (or consenting) person kept as a folder of reference pictures. No model is trained. Likeness comes from two things: the image model edits from a reference, and FaceFusion can swap the face in afterwards (the "face lock").

```
create: description -> [mlx_image] front -> [mlx_image] side, body (both from front)       -> ready
        photos      -> detect (face_embed --all) -> pick person -> [birefnet] head cut-outs -> draft -> accept -> ready

image job + avatar(s): [mlx_image] one step per picture -> [facefusion] lock -> likeness
video job + avatar(s): [mlx_image] start frame -> lock -> [ltx_video] -> lock every frame  -> likeness
face swap job:         [facefusion] source face onto target (no avatar code involved)
```

### Stored data

`<data>/avatars/<12 hex>/` (`avatars.DIR`):

| File | What |
|---|---|
| `avatar.json` | `id, name, description, created, refs, state, job, embedding, error, thumb`, later `portraits` |
| `ref-<i>-<6 hex>.<ext>` | Reference pictures, at most `MAX_REFS` = 4. New names on every replacement, so no cache shows an old face |
| `face-<6 hex>.jpg` | 320 px face crop of the first reference, for cards and pickers (`_thumb`) |
| `sources/photo-<n>.<ext>` | Photo avatars only: every photo given, including ones without the person |

Photo avatars also store `source: "photos"`, `sources`, `person` (`faces` with boxes, plus the mean `embedding`), `person_n`, `ref_sources` (cut-out k came from photo `ref_sources[k]`) and `likeness`. `public()` drops `embedding` and `person` from API answers, replaces the `sources` file names with `[{url, person}]`, and adds `urls`, `face_url`, `files`, `has_embedding` and `checked`. `server._here_only` removes local paths for other devices. `embedding` is the unit-length mean of the references' ArcFace embeddings; for a photo avatar it is the person in the photos, not the drawn pictures.

`detect()` results live in memory (`_DETECTED`) and are lost on restart; entries older than one hour are pruned at the next `detect` call. `POST /api/avatars` with a pruned or unknown detection answers 409.

### States

| `state` | Meaning | How it leaves |
|---|---|---|
| `creating` | An `avatar` job will draw the references | Job end; `server._avatar` settles a record whose job is missing, cancelled or failed |
| `draft` | Photo avatar with cut-outs waiting for the owner; unusable in jobs | `accept()` |
| `ready` | Usable (jobs need `ready` and non-empty `refs`) | redraw |
| `error` | The job stopped and there are no references | `/draw` or delete |

A stopped or failed job with references left settles to `ready`, or `draft` for a photo avatar (even one accepted earlier). Every successful redraw of a photo avatar also ends in `draft`. On a `ready` or `draft` avatar, `error` is a **warning** (group photo, low likeness, no clear face, or why the last redraw stopped); there is no separate warning field.

### The three ways to create one

| | Description | Photos, person picked | Photos used as they are |
|---|---|---|---|
| Request | `{name, description}` | `POST /api/avatars/detect`, then `{name, detection, person}` | `{name, photos}` (kept for the iPhone app) |
| Code | `create` -> `_create` | `detect`, `from_person`, `_create` -> `_heads` | `create` -> `one_face` -> `set_refs` |
| References | `FRONT` portrait from text, then both `VIEWS` edited from the front | The real head and hair cut from each photo the person is in (largest first, up to 4), on grey, 768x768 | The photos themselves |
| Result | `ready` | `draft` | `ready` at once, no job |
| Refuses (all three: the minors block) | no installed model that draws avatars | photo switch off (403); no face; FaceFusion missing | photo switch off (403); any photo without exactly one face, **checked only when FaceFusion is installed** (`one_face` returns `None` otherwise) |

- A group photo is safe only through detect: `detect` groups faces across photos (`SAME` = 0.5, one person once per photo, faces under `MIN_FACE` = 40 px skipped) and `_heads` cuts out only the picked person. A group photo given as a reference would bring the whole group into every picture; `one_face` refuses it only when FaceFusion is installed.
- `_heads` crops a square two face heights wide, centred a quarter face height above the face middle (hair to neck). Looser crops carried clothes and rooms into scenes. BiRefNet removes the background when installed; its output has its own size, so it is composited and then resized. Nothing is redrawn, because redrawing lost the likeness (`docs/AVATARS.md`, "Avatars from real photos").
- `_draw` in `server.py` requires an installed image model with the `avatars` feature, **also for photo cut-outs**, which do not use it.
- `add_photos` (`POST /api/avatars/{id}/photos`, this Mac only) adds photos of the same person and redraws. The limit of 4 counts only photos that show the person.

### Why one reference per picture

With the three views as images 1-3, Qwen-Image drew two or three copies of the person in most scenes, at no gain in likeness (`docs/AVATARS.md`, "Results"). So `_image_params` gives each avatar exactly one portrait: `portraits[seed % n]`, where `portraits()` are the first reference plus those with exactly one face at least `PORTRAIT` = 0.15 of the picture height (no full-body shots). The seed grows per picture, so every portrait gets used. All references still feed the lock (FaceFusion averages them) and, except for photo avatars, the likeness embedding.

- One avatar, no photo to edit: `vary()` + `scene_prompt()`. `vary` adds expression, head angle and optionally hairstyle from lists shuffled by the job seed. `vary_expression` absent: only where the prompt names none; `true`: the first picture keeps the expression and angle the prompt names (and gets one where it names none), later ones drop those phrases (never the first comma phrase) and get new ones; `false`: no expression or angle added. `vary_hair` keeps the hair colour.
- Several avatars, or a photo edit: `group_prompt()`, one portrait each, avatars named. With `edit_image`, the photo is image 1 and avatars follow. At most `MAX_TEAM` = 3. No `vary`.
- Both prompts ask for plain everyday clothes and no headwear unless named, or the reference's clothes leak in. `mlx_image` shrinks references to `AVATAR_REF_RESOLUTION` = 512.

### Job steps and models

`jobs.Queue._run` hands `avatars.run` a `step(engine, model_id, params, progress, outputs)`. Each step is a normal engine run with its own memory wait, engine thread, Cancel and out-of-memory retry ([job queue](./job-queue-and-engine-lifecycle.md), [memory](./memory-guard-and-low-memory-mode.md)).

| Job | Steps | Model |
|---|---|---|
| `avatar`, description | `mlx_image` x3 | `job.model`: the one asked, else the first installed with feature `avatars` (Qwen-Image 2.1 or Turbo) |
| `avatar`, photos | `birefnet` per head, if installed | `birefnet` |
| image | `mlx_image` per picture (1-8), `facefusion` | `job.model` |
| video, no `params.image` | `mlx_image` frame, `facefusion`, `ltx_video`, `facefusion` | frame: `start_model()` = `params.image_model`, else `qwen-image-2.1`, else `-turbo`; clip: `job.model` |
| video with `params.image` | `ltx_video`, `facefusion` | `job.model` |

The engine name `"ltx_video"` is hard-coded in `avatars._run`; a second video engine must change it (see [video engine](./video-engine-and-long-video.md)). The drawn start frame becomes an upload (`params.image`, `params.start_drawn`). The lock card's "Try again" always drops the seed, and drops the start frame only when `start_drawn` is set, so a user's own picture is kept.

The lock runs when `params.face_lock` is not false, the `face_lock` switch is on and FaceFusion is installed; `params.face_lock` is then rewritten to what actually ran. Scores come from `face_embed.py` in FaceFusion's environment (ArcFace `arcface_w600k_r50`, CPU) and go to `params.identity`, a list with one entry per output: a number (or `null`) for one avatar, `{avatar id: score}` for several or for a photo edit.

### Pairing and likeness limits

`pair()` tries every assignment of faces to avatars and keeps the best total similarity. With fewer faces than avatars it also tries which avatars are present. A match under 0.25 is dropped.

| Limit | Where | Effect |
|---|---|---|
| 0.25 | `pair` | Below: that avatar is "not found" |
| `LOCK_BELOW` 0.75 | `_good_faces` | A picture's face at or above it is **not** swapped. Videos are always locked |
| `SAME` 0.5 | `detect`, `add_photos` | Same person |
| `WEAK` 0.6 | `_create`; copy in `avatars.js` | Draft warning |
| 0.75 / 0.5 | `likeness()` in `kit.js` | "Strong match" / "Partly alike" / "Not alike" |
| 0.45 | `facefusion.swap` | `--reference-face-distance` for one of several avatars in video |

`_lock_one` renames the picture to `<stem>.raw.<ext>`, writes the lock under the original name and restores the raw file if nothing was written. One avatar (no photo edit) is one pass with `--face-selector-mode one` (largest face, every frame). Several avatars, or a photo edit: one pass per avatar in `reference` mode at that face's position (large to small, frame 0).

### FaceFusion

Not vendored. It lives in `<engines>/facefusion` with its own Python 3.13 virtualenv and runs as a subprocess, because its dependencies clash with the app's.

- `VERSION` = `3.9.2`. `_download_source` fetches the tagged tarball (DMG installs have no git), unpacks into `.facefusion.partial` and renames it into place.
- `_install`: `uv venv` -> `uv pip install -r requirements.txt` -> `facefusion_models.py`, run with FaceFusion's Python: a swap's own command line up to FaceFusion's checks before a run, which verify its content check and fetch the models that swap needs (the swap model picked in Settings, GFPGAN, the detectors). Another swap model comes with its first swap, through the same checks. Fresh install on 2026-12-28: 26 files, 1.81 GB, plus 0.68 GB of packages; UniFace then came with its first swap.
- **Never go back to `force-download`**: also with `--download-scope lite` it fetches every model of every processor, 42 GB (found 2026-12-28; the app said 2 GB). Installs from before the fix keep the extra files; FaceFusion works without them.
- `.install-state` says `unfinished` from the start and `finished` last. `is_installed()` needs that (or no state file, for old installs) plus the venv Python and `.assets/models`.
- Retry: run Install again. The source is kept, the virtualenv is rebuilt. A file lock (`.facefusion.lock`) stops two copies installing at once. A working install is never torn down.

Command-line choices (`facefusion.swap`):

| Choice | Reason (measured, `swap` docstring and comments) |
|---|---|
| `enhance` forces the `cpu` provider | GFPGAN on Core ML is slower: 59 s vs 40 s for 97 frames. The Settings "Runs on" choice matters only with sharpening off |
| Core ML otherwise (`face_swap_execution`) | 97 frames: 4.9 s Core ML, 19 s first run, 14.5 s CPU |
| `--face-selector-mode one` | The default only swaps faces like the first frame's; a drifted face stayed |
| distance 0.45 (several avatars, video) | 0.3 skipped drifted frames; 0.6 changed the other person |
| `--output-video-quality 90`; a picture keeps the target's extension, a Face Swap video is written as `.mp4` | FaceFusion 3.9 keeps the target's format for pictures |

**Core ML cache repair** (automatic): when the run exits non-zero, a log line says `loading model ... failed` and the provider is not `cpu`, `_drop_broken_cache` removes `.caches/*/<model hash>` entries with a partition lacking `compiled_model.mlmodelc`, then retries with `--execution-thread-count 1`; if that also fails to load, it retries on `cpu`. Cause: 8 frame threads compiled one model into the same cache at once. One thread fills it cleanly.

**Content check.** A run that exits non-zero or leaves no output raises `stop_reason()`: "no source face detected" -> `NO_FACE`; exit 3, exit 0 with nothing written, or silence after `processing step N of N` -> `CONTENT_CHECK`; anything else -> "stopped before it finished". Headless mode reports the check as exit 1, so silence is the signal. Face Swap shows "Nothing was saved"; a lock keeps the generated picture and notes "Face not locked · FaceFusion's content check stopped it". A stopped swap never shows exit codes or log paths (a failed install does show the command and its exit status).

**Never weaken this filter**: no patching FaceFusion, no flags, settings or plug-in hooks that reach it. It is the only check on picture content in a swap, it is stated in the model row, `AGENTS.md` and `docs/ARCHITECTURE.md`, and it is what keeps the app from producing the material it forbids. If it stops a legitimate run, tell the user to try another target. Keep it this way: do not add any extension format that could patch the check.

Separately, `atelier/safety.py` blocks sexual content involving minors on job submit and avatar create, rename, redraw and use, in every build; it matches words, so it is a floor, not a full filter ([HTTP API](./http-api-and-lan-security.md)).

### The two screens

- **Avatars** (`views/avatars.js`): "New avatar" sheet (Describe | From photos; the photo tab has the person picker and the consent tick), one card per avatar with actions by state, and a large view (`openAvatar`) with likeness, "Add photos" and Keep for drafts. The consent tick is UI only; the server and MCP do not check consent. Image and Video pick avatars in `views/studio.js`.
- **Face Swap** (`views/faceswap.js`): Face and Target cards with a pre-check (`GET /api/uploads/{name}/faces`), "Sharpen face detail" (`enhance`), examples from `assets/samples/index.json`, "Recent" built from past jobs, before/after on picture results. The job is `{source, target, enhance, source_name, target_name}`. `failure()` matches the words "content check" and "no face found" in the job error.

## Map

| Path | Responsibility | Touch it when |
|---|---|---|
| `atelier/avatars.py` | Store, prompts, jobs, lock, pairing, scores | Almost any avatar change |
| `atelier/server.py` (`_create_avatar`, `_draw`, `_avatar`, `_patch_avatar`, `_add_photos`, `delete_avatar`, `_create_job`, `_needed_models`, `_detect_people`, `accept_avatar`, `draw_avatar`, `upload_faces`, `use_sample`, `_lan_allowed`) | Routes, validation, state settling, safety | New field, route or rule |
| `atelier/jobs.py` (`Queue._run`, `_engine_run`) | The `step` function avatar jobs run engines with | How a step runs |
| `atelier/mcp_server.py` | `list_avatars`, `create_avatar`, `accept_avatar`, `avatar=` / `avatars=` | Agent-facing behaviour |
| `atelier/engines/facefusion.py` | Install, command line, stop reasons, cache repair | FaceFusion behaviour |
| `atelier/engines/face_embed.py` | Embeddings, run by FaceFusion's Python | Face detection or scores. No app imports here |
| `atelier/engines/mlx_image.py` | `_refs` handling | Reference size |
| `atelier/safety.py` | Minors block | Only to make it stricter |
| `atelier/ui/js/views/avatars.js`, `views/faceswap.js` | The two screens | UI |
| `atelier/ui/js/views/studio.js`, `kit.js`, `store.js` | Picker, lock card, likeness words, `MAX_TEAM` | Results and pickers |
| `atelier/ui/assets/samples/` | `face-*`, `target-*`, `start-*` examples and `index.json` | Examples |
| `atelier/ui/brand/features.json` | `face_swap`, `face_lock`, `avatar_photos` | [Feature switches](./configuration-brand-and-feature-switches.md) |
| `tests/test_avatars.py`, `tests/test_avatar_edges.py`, `tests/test_installer_edges.py` | Behaviour with fakes | Every change |

## Invariants

1. **The content check stays intact.** Violation: the app can produce forbidden material. Check: `git diff` of `engines/facefusion.py` adds no flag or patch; (`test_facefusion_row_says_content_check` in `tests/test_api.py` checks only the model row's wording, not the command line.)
2. **Only fictional or consenting people**, in features, tests, samples and docs. Add nothing aimed at non-consensual images of real people. The app cannot verify consent; keep the consent tick and wording.
3. **Save new references before deleting old ones** (`set_refs`). Violation: a full disk loses the person's pictures. Check: `test_references_survive_a_full_disk_while_they_are_replaced`.
4. **An avatar is one person.** Keep `one_face` on the photo paths and the person pick on detect. Violation: every picture shows the whole group.
5. **Clients never send `_` parameters** (`_refs`, `_index`, `_sources`, `_target`, `_out`, `_position`, `_stage`): they carry file paths. Check: the `startswith("_")` refusal in `_create_job`.
6. **Every engine run goes through `step`.** Violation: models stack and macOS runs out of memory. A model that a new step uses also goes into `server._needed_models`, or it can be removed or updated under a queued job.
7. **Re-raise `Cancelled` before any `except Exception`.** `Cancelled` is an `Exception`; swallowing it keeps locking after Stop.
8. **A failed or cancelled lock keeps the picture as generated and says why** (`_lock_one`'s `finally`). Check: `test_failed_lock_keeps_the_result`, `test_cancel_half_way_through_the_locked_file_keeps_the_picture_as_generated`.
9. **Pictures a job made stay in the private `drawn` list until locking ends**, and `run` hands the existing ones to the job on any stop. Violation: windows show the unlocked face, or files have no owner.
10. **Keep `face_lock_note` beside `face_lock_notes`**: the iPhone app reads the singular one.
11. **One face swap onto a target replaces the largest face only** (`every_frame=True` -> mode `one`). Check: `test_a_face_swap_replaces_the_largest_face_only`.
12. **Never serve a reference with a foreign extension** (`PICTURE_EXTS`): an uploaded `.html` must not run as a page.
13. **Give each step of a job its own output index.** `_heads` writes `k + 1` because every BiRefNet step writes index 0.

## Recipes

### Change a prompt or the variety lists
1. Edit `FRONT`, `VIEWS`, `EXPRESSIONS`, `ANGLES`, `HAIRSTYLES`, `scene_prompt` or `group_prompt` in `atelier/avatars.py`; keep `SAYS_EXPRESSION` / `SAYS_ANGLE` matching the words.
2. Never add a second reference of the same person to one picture.
3. Run the tests in Verify. Then draw real pictures before and after with the same `params.seed` and `params.face_lock: false`, and compare them side by side.

Done when: tests pass, and by eye each picture has one person, the named scene and no leaked clothes.

### Change a likeness limit
1. Change the constant in `atelier/avatars.py`; mirror `WEAK` in **both** `views/avatars.js` and `views/studio.js`, the bands in `kit.js` `likeness()`, the "0.5 · same person" scale in `openAvatar`.
2. Compare settings **before** the lock: the swapper uses the same recogniser as the score.

Done when: tests pass and a locked and an unlocked sheet were both inspected.

### Add a field to the avatar record
1. Set it where the record is built (`create`, `from_person`) or assign it directly.
2. Read it with `.get`: old records lack it. Backfill lazily as `portraits()` and `check_old` do.
3. Private data (embeddings, boxes) goes into the exclusion in `public()`; local paths must be covered by `server._PATHS`.
4. Update `docs/API.md`; the iPhone app reads these answers.

Done when: `GET /api/avatars` works with an old `avatar.json` and shows nothing private.

### Add or change a job step
1. Call `step(...)` in `avatars.py`; scale `progress` so it never goes backwards.
2. Pass `outputs=job.outputs` or `drawn` only for files the user should see; delete temporary uploads in `finally`.
3. Add the step's model id to `server._needed_models`; honour `_index` in test fakes and let them write real small pictures.

Done when: cancel and failure tests in `tests/test_avatar_edges.py` pass, plus one for the new step.

### Change a FaceFusion option or bump its version
1. Options: `facefusion.swap`. A new swapper model: add it to the `face_swap_model` choices in `atelier/config.py` (the select is built from them) and a label to `LABELS` in `views/settings.js`.
2. Version: edit `VERSION`. **Existing installs do not upgrade**: `install()` returns when `is_installed()`. Users must remove FaceFusion on the Models screen and install again (or add a version comparison). An unfinished install keeps its old source on retry, because `_install` downloads only when `.install-state` is missing.
3. Re-check against the new source: exit code and output of the content check, "no source face detected", the `loading model ... failed` line, `face_embed.py` imports and state keys, `.caches` layout.
4. Time a photo and a video with and without sharpening.

Done when: `test_installer_edges.py` and the stop-reason tests pass, and a real photo swap, video swap and avatar lock ran on an installed copy.

### Change the wording of a stop
1. Change `CONTENT_CHECK` / `NO_FACE` / `stop_reason` together with `lock_reason`, `LOCK_WHY` and `faceLockNote` in `kit.js`, and `failure()` in `faceswap.js`.

Done when: `test_a_facefusion_stop_says_why_in_plain_words` passes and the screen still offers "Choose another target".

### Add an example face or target
1. Add a JPEG of a generated, fictional person to `atelier/ui/assets/samples/`.
2. Add `{file, label, use}` to `index.json` (`face`, `target`, `start`, `scene`). Keep labels unique: "Recent" recognises examples by label.
3. The Avatars empty state names `face-1..3.jpg`; keep them.

Done when: the picture appears on its screen and `POST /api/samples/<file>` returns a name.

### Find out why a lock or install failed
1. Read `<data>/logs/facefusion-<job id>.log` (Face Swap) or `facefusion-<output stem>.log` (avatar lock), and `<data>/logs/face-embed.log` (written only when face detection fails or times out).
2. Install errors show only the command and exit status; rerun that command in the FaceFusion folder to see stderr.
3. Stuck Core ML loading: the automatic repair covers it; deleting FaceFusion's `.caches` folder by hand is the fallback.

Done when: you can name which of `stop_reason`'s cases it was.

## Gotchas

- Symptom: `update(..., error=None)` leaves the old text. -> `update()` drops `None` values. -> Assign the key and `_save`. (code)
- Symptom: a draft became `ready` without Accept, or a photo avatar's new references vanish on the next redraw. -> `PATCH` with `photos` calls `set_refs` (always `ready`) and leaves `source`/`person`. -> Use `/photos` for photo avatars. (code)
- Symptom: an avatar made without FaceFusion never scores or rotates portraits, even after installing, and in several-avatar jobs is "not found". -> `embed` returned `[]`, so `embedding: null` and `portraits: [0]` were saved (a one-avatar lock still runs, though the card says "no face lock"). -> Redraw or replace the references. (code)
- Symptom: an old group-photo avatar is never flagged. -> `check_old` marks it counted (`thumb` key) even when the check failed; group-photo avatars are only warned, never deleted. (code)
- Symptom: possible race between a redraw and another job on the same avatar with `parallel_jobs` above 1. -> `/draw` and `/photos` do not refuse while another job uses the avatar, unlike `PATCH` photos and `DELETE`. -> Add the same 409 check if you touch these routes. (code)
- Symptom: a `*.raw.*` file in outputs. -> The app died during a lock; it holds the picture as generated. -> Rename it back. (code)
- Symptom: a `sources/` folder without `avatar.json`. -> `from_person` failed while copying (full disk). It is not listed; remove it by hand. (code)
- Symptom: comments or messages say photo avatars are "drawn", "Try again". -> `_create`'s "Try again, or use a clearer photo" and the block comment above `GREY` predate `_heads`; cutting out again gives the same result. -> Follow `_heads`. The UI offers "Cut out again" and "Someone else". (code)
- Symptom: heads overwrite each other, tests pass. -> A fake named outputs differently from the engine. -> Match `output_path` naming in fakes; tests of photo avatars also mark Remove background as not installed or stub that step. (code: `tests/test_avatars.py`)
- Symptom: tests pass but real code fails opening an output. -> Fakes wrote bytes that are not images. -> Write a small real picture. (unverified, from session 2026-12-05)
- Symptom: `face_embed.py` imports the wrong `facefusion`. -> Its own folder is first on `sys.path`. -> Keep `sys.path[0] = os.getcwd()`. (code)
- Symptom: dropping several photos adds only some. -> The drop list empties after the event. -> Copy it (`files = [...files]`) before the first `await`. (code)
- Symptom: Face Swap blank before the first swap. -> A shared empty-state lookup had no entry. -> Keep it this way: Face Swap passes its own `empty` to `studio()`. (code: comment in `views/studio.js`)
- Symptom: high scores but duplicated or extra people. -> With one avatar only the largest face is scored; scores after a lock are inflated. -> Look at the pictures. (code)
- Symptom: backlit or very small faces score about 0.45-0.6. -> Recogniser limit, not a bug; front light and closer framing help. (`docs/AVATARS.md` measurements)
- Symptom: "slicked back" and "windswept" barely show; strong expressions lower likeness. -> Model behaviour; variety was chosen over likeness. (`docs/AVATARS.md`, "Variety")
- Symptom: "Edit in Image" from Face Swap selects the newest image, not the swapped one. -> Reported, not re-tested. (unverified, from session 2026-12-05)
- Symptom: wanting a per-person LoRA. -> No training path for Qwen-Image 2.1 with the pinned mflux. (`docs/AVATARS.md`)
- Face Swap photo slots and others accept Gallery results (`POST /api/jobs/{id}/use`); broken files are refused when picked (`refuseFile`). Keep both when adding a slot. (code)
- Switches: on the server `face_swap` and `face_lock` missing count as off (the UI treats a missing one as on); `avatar_photos` missing counts as on. The switches exist for App Store review builds; all are on. `/draw` does not check `avatar_photos`. (code)

Timings and memory peaks are in `docs/AVATARS.md`; treat them as one machine's measurements. Maintainer-local notes (where models are stored, how to test with real models) are kept outside this repository.

## Verify

```bash
uv run pytest tests/test_avatars.py tests/test_avatar_edges.py tests/test_installer_edges.py \
  tests/test_safety.py tests/test_feature_gates.py tests/test_brand.py -q
```

Expected: all pass (119 test cases at 221048e), no models needed; `tests/conftest.py` sets a temporary `ATELIER_HOME`.

These tests use fake engines and a fake FaceFusion. They do not prove a real swap, lock or install. For changes to prompts, the command line, the lock or the version, run the real app with FaceFusion installed and generated people: one Face Swap photo and video, one avatar picture and video, and look at the results. See [setup and testing](./setup-testing-and-verify-loop.md).

## Related

- [Image engine](./image-engine-and-loras.md), [video engine](./video-engine-and-long-video.md), [image tools (BiRefNet)](./image-tools-extend-control-upscale-cutout.md)
- [Job queue](./job-queue-and-engine-lifecycle.md), [memory](./memory-guard-and-low-memory-mode.md), [model downloads](./model-catalog-and-downloads.md), [data folder](./data-storage-and-migrations.md)
- [HTTP API](./http-api-and-lan-security.md), [MCP server](./mcp-server-and-prompt-helper.md), [UI screens](./ui-screens.md), [diagnostics](./diagnostics-tools-and-troubleshooting.md), [configuration](./configuration-brand-and-feature-switches.md)
- `docs/API.md`: avatar routes and MCP tools.
- `docs/AVATARS.md`: research and measurements; **partly stale**:

| Section | What no longer applies |
|---|---|
| "Design as built" -> Data | The state list omits `draft` (mentioned only in passing); no photo-avatar fields |
| "Design as built" -> Jobs | "refs[0] as image 1" (portraits rotate); one image step per job |
| "Design as built" -> UI | Old button names and actions |
| "End-to-end run" note on Core ML | CPU-only retry (now one thread first, then CPU) |
| "Limits and next steps" | "the prompt says one person", lock on the largest face only |
| "Version 2" -> photos | `cutout.png`, `PHOTO_FRONT`, redrawn portraits, "Accept · Try again" (superseded by `_heads`) |
| "Version 2" -> several avatars | "front portrait" per avatar (any portrait, by seed) |
| "Avatars from real photos" | "Try again is gone" (drafts have "Cut out again") |
| "Variety" | Eight expressions (the list has seven, without neutral) |

The route list in the `server.py` docstring also omits the `draft` state and the `detect` and `accept` routes.
