# Model catalogue, downloads and model updates

> Applies to DeNoir-Studio at 221048e (origin/main), checked 2026-12-24. If the code disagrees with this page, the code wins and the page needs fixing.

## Read this when

- You add, change or remove a model in `atelier/models.py`.
- A model shows "installed" but its engine says it is not installed, or downloads something again.
- A download pauses, stalls, fails, restarts from zero, or reports "drive is full" or "Needs access".
- You touch Update, Cancel (the button reads "Stop download"), Remove from Mac or "Old version files". These delete tens of GB of weights.
- The UI offers something a model cannot do, or the server refuses something it can.
- You change what the Models screen shows, or the update and new-model checks.

## How it works

A model is data: a frozen `Model` entry in `CATALOG` (`atelier/models.py`), indexed by `BY_ID`. The downloader, the status shown in the UI and the clean-up live in the same module. It imports no torch or mlx; keep it that way (`AGENTS.md`).

```
<models>/<id>.installed      marker {"installed", "revision"}: exists = installed
<models>/hf/models--a--b/    Hugging Face cache: blobs/, snapshots/<sha>/ (links into blobs), refs/main
<models>/engines/facefusion/ FaceFusion's own checkout and venv (no repo, no marker; its own state file)
<models>/mlx-video/<part>-<quant>/   files the app prepares on first MLX video
<settings folder>/model-updates.json  last update check

install: start_download -> thread _download
   _drop_partials -> plan_files (files + commit sha) -> hf_hub_download(revision=sha) per file
   -> _write_ref -> _write_marker -> _free_old_revisions -> _drop_partials -> later
```

The new version goes live only at the end: until `_write_ref`, engines keep loading the old commit.

### Model fields

The comments on the `Model` dataclass are the reference for units.

| Field | Meaning | Where the number comes from |
|---|---|---|
| `id`, `name`, `description` | id is used in the marker, API, thumbnails and tests | text |
| `kind` | `image`, `video`, `faceswap`, `upscale`, `remove_background`, `control` (add-on of an image model; `Queue.submit` runs no jobs for it) | design |
| `engine` | key of `engines.ENGINES` | design |
| `repo`, `ignore` | Hugging Face repo (`None`: installs itself) and fnmatch patterns never fetched | repo listing |
| `size_gb` | download size, `parts` included; used for progress, disk checks, UI | `plan_files` (network, no GPU) |
| `parts` | `(repo, commit, GB)` helpers installed and removed with the model, `PART_FILES` of each | pinned commits |
| `defaults`, `license_url` | UI generation defaults; licence link | model card, licence |
| `features` | what a job may ask of an image model | **claim only after a GPU run** |
| `peak_gb`, `gb_per_mp`, `gb_per_s` | peak memory; extra per output MP above 1; extra per video second above the default length | **measured on a GPU** |
| `low_plans` | `(plan, peak_gb, gb_per_mp[, gb_per_s])`, best quality first | **measured on a GPU**; look at the pictures too |
| `lora_peak_gb` | peak with a LoRA when inside `peak_gb` (0 = LoRA GB are added) | **measured on a GPU** |
| `seconds`, `drive_gb` | first time estimate and GB read per run, per mode (`estimate`) | **measured** on the reference Mac (`REFERENCE_GPU_CORES`) |
| `clip_seconds` | longest single video clip (0 = no limit) | **measured on a GPU** |

`memory.fits` returns True when `peak_gb = 0` ("not checked") and for any kind outside `memory.CHECKED_KINDS` (`image`, `video`): upscale, remove-background and face-swap models are never refused by size. How the numbers are used: [memory-guard-and-low-memory-mode](./memory-guard-and-low-memory-mode.md).

### Features: what is offered and what is refused

Values: `edit`, `extend`, `avatars`, `image_to_image`, `negative_prompt`, `guidance`, `lora`, `control`.

- Server: `models.unsupported` refuses, for `image` and `avatar` jobs, `avatars`, `extend`, `edit`, `image_to_image`, `lora` and `control`. `jobs.Queue.submit` turns it into a 400 that names the models that can; the engine checks again. `loras.check` / `loras.models_for` also need `lora`; `POST /api/avatars` and `avatars.start_model` need `avatars`.
- `negative_prompt` and `guidance` are **not** refused by `unsupported`. The Image screen hides and does not send them (`can()` in `ui/js/views/image.js`); `image_models.Pipe` has matching flags that the engine follows. Set both in step.
- UI: `ui/js/views/image.js` (`can`, `lacks`, `WHAT`, `CANT`) and `ui/js/views/extend.js` (`extenders`) read `features` from `GET /api/models`.
- Fit is separate: `memory.fits` / `needs_gb` / `refusal`. The UI reads them through `tooBig` in `ui/js/kit.js`.

### Which files are downloaded (`plan_files`)

1. Lists the repo at its current `main` and records that commit sha.
2. Drops files matching any `ignore` pattern (`fnmatch`; `*` also crosses `/`).
3. In each folder with a `*.safetensors.index.json`, keeps only the `.safetensors` named in its `weight_map` (some repos ship two shardings). Any other `.safetensors` in that folder is dropped too.
4. `_download` adds the `parts` at their pinned commits, outside `ignore`.

Each file gets `RETRIES` (4) tries, `RETRY_WAIT` (5 s) apart. Xet is off (`HF_HUB_DISABLE_XET` in `config.py`): a Xet transfer once hung with no error, while plain HTTP times out and retries.

### Pause, cancel, failure, quit

huggingface_hub never resumes inside a file: each try writes a new `<etag>.<random>.incomplete`. Finished files are kept.

| Event | What stays | State |
|---|---|---|
| Pause | finished files; the partial stays until the next `_drop_partials` | `paused` |
| Cancel, new install | nothing: the repo folder and part folders are removed (`_discard`) | `available` |
| Cancel, during an update | the installed snapshot; others are dropped (nothing is dropped if that snapshot is not on disk) | `installed` |
| Failure | finished files, maybe a partial | `error` (installed model: `installed` plus `error`) |
| Quit or crash | finished files and partials; progress is in memory only | `installed` if the marker exists; else `paused` if `blobs/` has bytes; else `available` |

`_drop_partials` runs at install start (also in `no_room`, so the space is counted right), after a success and on update cancel. It keeps a partial whose `.locks/<repo>/<etag>.lock` is held (another copy is writing). On drives without file locks it keeps partials younger than `ABANDONED_AFTER` (600 s). It cleans only the model's main repo folder, not `parts` folders.

FaceFusion installs through `engines/facefusion.py install` and cannot be paused or cancelled (409).

### Marker and `refs/main`

The marker holds `{"installed": "<time>", "revision": "<sha>"}`, written through a `.tmp` file and `os.replace`. Older markers hold only a date (`installed_revision` returns None); the next update check writes `{"installed": "unknown", "revision": <current sha>}` as a baseline, which may name a commit that is not on disk.

A download by commit writes no `refs/main`, and `try_to_load_from_cache` looks there. The installer calls `_write_ref`. `heal_ref` repairs older installs without network: if `refs/main` is missing and `snapshots/<marker revision>` exists, it writes it. It runs from `status()` and from `engines/mlx_image._snapshot` (not from `engines/ltx_video._snapshot`). `engines/birefnet.py` looks up by `installed_revision` instead, and the control files are found by the marker's revision (`control_weights`) and the pinned commit (`part_dir`).

### Updates and old versions

- `start_background_checks` wakes every 10 min and runs `check_updates` when `check_model_updates` is on and the last check is older than `CHECK_EVERY` (12 h). The button calls `POST /api/updates/check`. Results are cached in `model-updates.json` (`UPDATES_FILE`); the UI re-reads them every 30 min (`store.js`).
- It reports (a) installed repos whose `main` sha differs from the marker, (b) newer base models matching `WATCH` (news only, not installable), (c) a newer FaceFusion GitHub release than the pinned `VERSION`. A lookup that fails (one model, one publisher, FaceFusion) keeps its previous answer; if every lookup failed, `checked` is not moved.
- `parts` are pinned and never checked. `later` hides an update until the next check.
- Update is the same `install` route. It is refused (409) while a queued or running job needs the model, and `_download` checks the drive for the missing blobs (`_update_bytes`).
- Old files: `_free_old_revisions` deletes them at once if no job uses the model, else a thread waits for the jobs present **at that moment** (`jobs_using`, filled by `server._jobs_using` from `_needed_models`). A loaded engine drops old weights before its next job (`jobs._run_current`).
- If the app quits while that thread waits, the files stay. The row shows "Old version files: N GB · Remove" (`old_bytes`, shown from 0.01 GB), and `POST /api/models/{id}/old-files/remove` deletes them. Nothing deletes them at start-up.

### Models screen data

- `GET /api/models`: `status()` per entry: all `Model` fields plus `status {state, done, total, stage, error}`, `update`, `fits`, `needs_gb`, `old_bytes`, `low_memory`, `estimate_s`, `clip_seconds`, `single_clip_seconds`. States: `available`, `downloading`, `paused`, `installed`, `error`, `gated`.
- `size_gb` of a model includes its prepared MLX files once they exist (`prepared_bytes`). `GET /api/models/disk` counts them in `installed_gb`; `remove` deletes them. `prepared` matches exact folder names from `engines/mlx_video/prequant.MODEL_PARTS`, `.partial` ones included.
- `parts` are counted in `size_gb` and `remove`'s freed bytes, and deleted with the model.
- `GET /api/updates` gives the news. The system snapshot's `downloading` flag makes other windows start polling.

### Licences and gated models

The code does not enforce licences; `NOTICE.md` is the record. Shipped: Apache 2.0 (FLUX.2 klein 4B, Z-Image, Z-Image Turbo, control and its helpers, SeedVR2), MIT (BiRefNet), Qwen Research License (research and evaluation only), LTX-2.x Community, FaceFusion OpenRAIL-AS. Prefer permissive licences. Ask the maintainer before adding a non-commercial, revenue-capped or territory-excluding model (`docs/MODELS_RESEARCH.md` marks non-commercial ones as skipped). Read the licence file of the model **and of every bundled part** (VAE, text encoder, helpers), not the card's tag.

Gated repo: `GatedRepoError` gives state `gated`, no retry. The user accepts the licence on Hugging Face, then signs in under Settings › Network (`/api/hf/login`, this Mac only). LTX-2.5 is gated. The error text in `_download` says "Settings → Hugging Face"; the group is in the Network section.

## Map

UI paths (`ui/...`) and `engines/...` are under `atelier/`.

| Path | Responsibility | Touch it when |
|---|---|---|
| `atelier/models.py` | `Model`, `CATALOG`, `unsupported`, downloader, marker, clean-up, update checks | almost any change here |
| `atelier/server.py` | `/api/models*` routes, `_needed_models`, `_jobs_using`, `/api/updates*`, `/api/hf*` | new route, new job type using several models |
| `atelier/engines/image_models.py` | `PIPES`: model id to mflux class | adding an image model |
| `atelier/engines/memory.py` | fit, plans, `RUNS_ON_GB` | new plan or measured exception |
| `atelier/ui/js/views/models.js` | Models screen: `GROUPS`, `USED_BY`, `ESSENTIALS`, `ALSO`, `PICTURES`, `MAKE`, `downloads()` | new model or kind, row states |
| `atelier/ui/js/store.js` | model API calls and polling | new route used by the UI |
| `atelier/ui/assets/models/<id>.jpg` | row thumbnail, 480x420 | adding a model |
| `atelier/config.py` | `HF_HUB_CACHE`, Xet off, models folder, `register_copy`, `other_copies` | storage or multi-copy behaviour |
| `NOTICE.md`, `docs/API.md` | licences; public contract | any model change |
| `tests/test_models_manage.py`, `tests/test_installer_edges.py` | routes; partials, updates, clean-up | any downloader change |
| `tests/test_image_models.py`, `tests/test_fits.py`, `tests/test_feature_gates.py` | features, fit table, docs-match-catalogue | any catalogue change |
| `docs/MODELS_RESEARCH.md` | research on candidates (partly stale) | before proposing a model |

## Invariants

1. **`atelier/models.py` and `engines/image_models.py` import no mflux, mlx or torch.** Else the server loads frameworks at start. Check: `test_the_table_imports_no_mflux`.
2. **Import `atelier` (or `from atelier import config`) before `huggingface_hub`, `diffusers` or `mflux`.** Else downloads go to `~/.cache/huggingface`, tens of GB. Check: the first import of any new script.
3. **Never hand diffusers a repo id; load the local snapshot folder.** An id makes it fetch the ignored files too (LTX: 174 GB instead of 62). Check: `_snapshot` in `engines/ltx_video.py`. The mflux pipes with `local=True` do the same (`model_path`). The Qwen pipes and SeedVR2 (`engines/mlx_upscale.py`) instead let mflux find the repo in the cache, so `refs/main` must be right and `ignore` must not drop a file mflux reads.
4. **Write `refs/main` before the marker, and the marker atomically.** Else the model looks installed but does not load, or forgets its version. Check: `test_an_install_by_commit_leaves_refs_main_so_the_engines_find_the_snapshot`, `test_a_full_drive_leaves_the_marker_whole`. Keep `heal_ref`.
5. **Delete old files only when the snapshot to keep is on disk.** Else the only weights go. Check: `_drop_old_revisions` returns early; `test_cancelling_an_update_never_takes_the_only_weights`, `test_nothing_goes_when_the_installed_files_are_not_found`. History: fixed in `91761a1`.
6. **A clean-up and an update never overlap** (`_cleaning`; `_download` takes it before fetching). Else new files are deleted as "old". Check: `test_an_update_waits_for_a_clean_up_under_way`, `test_an_update_waits_for_old_files_being_removed`.
7. **Clean-up never runs on its own at start-up.** Keep it this way: old files left by a quit go only on the user's Remove click (`3d78817` tried it, `f799bb5` reverted it: it raced an update started right after launch).
8. **Keep old files while a job that was there may open them**, and never remove or update a model a job needs. A new job type using more than one model goes into `server._needed_models`. Check: `test_needed_models_by_job`, `test_an_update_keeps_the_old_files_until_the_jobs_using_them_are_done`.
9. **Removal stays inside the model's own folder and never follows a link out of `blobs/`** (`_blobs_of`). Do not use huggingface_hub's `delete_revisions` or `scan_cache_dir`: the first follows broken links outward, the second skips a whole repo on one broken link. Check: `test_a_link_out_of_the_models_blobs_never_takes_its_target`.
10. **"Remove old files" is refused while another copy of the app is open** (`config.other_copies`: lock files in the settings folder's `running/`, plus process names). Any new start path must call `config.register_copy`. `remove()` and the after-update clean-up do not check other copies.
11. **A new route that deletes or installs stays out of `_lan_allowed`** (this Mac only). Check: `test_old_files_route_is_this_mac_only_and_knows_its_models`.
12. **Tests run in a temporary `ATELIER_HOME`** (`tests/conftest.py`), because `remove` deletes weights. A new script or test that deletes must assert its path is temporary.
13. **Docs, tests and MCP text agree with the catalogue** (`tests/test_fits.py`). Fill them in; do not loosen the tests.
14. **Folder and product names come from `atelier/ui/brand/brand.json`.** A hard-coded name can point two apps at one folder. Check: `tests/test_brand.py`.

## Recipes

### Add an image model that mflux already runs

1. Check the licence of the model and each part (see above).
2. Add `Model(...)` to `CATALOG`. Order matters: the screens list and pick in catalogue order, Qwen-Image 2.1 first. Set `ignore`, then `size_gb` from `plan_files` (needs the network; a gated repo needs a sign-in):

   ```bash
   ATELIER_HOME="$(mktemp -d)" uv run python -c 'from atelier import models as m; x = m.BY_ID["<id>"]; files, sha = m.plan_files(x.repo, x.ignore); print(sum(n for _, n in files) / 1e9, sha)'
   ```

3. Add a `Pipe` row to `PIPES`; its `repo` must equal the mflux `ModelConfig.model_name`. Use `local=True` (load from the snapshot). Keep `negative_prompt`, `guidance`, `lora` in step with `features`; set `least_bits` if low bits change the picture.
4. A new LoRA family also needs `loras.FAMILIES` and detection in `atelier/loras.py` ([image-engine-and-loras](./image-engine-and-loras.md)).
5. Install the model first (Models screen): the probe reads the app's own models folder. Then measure on a GPU, one probe at a time (see `docs/STATUS.md` lessons 2 and 13): `uv run python scripts/engine_probe.py <id> '{"prompt": "a red fox", "width": 1024, "height": 1024}'`. Fill `peak_gb`, `gb_per_mp`, `low_plans`, `lora_peak_gb`, `seconds`, `drive_gb`. Claim only the features you ran.
6. Add `atelier/ui/assets/models/<id>.jpg`. Look at the picture: text painted into it is invisible to a text search.
7. Check ids hard-coded in the UI and server (below).
8. Update `NOTICE.md` (table row), `docs/API.md` (id, and for a model with fewer features than Qwen "`<id>`: `f1` and `f2` and ..." listing exactly its `features` in order), the `generate_image` docstring in `atelier/mcp_server.py` (same two forms), `docs/STATUS.md`, `README.md`, `docs/ARCHITECTURE.md` diagram.
9. Update tests: the `REFUSED` table in `tests/test_fits.py`; feature and size asserts in `tests/test_image_models.py`; `tests/test_loras.py` and `tests/test_feature_gates.py` if features call for it.

Where ids are hard-coded (grep the id before and after):

| File | What names a model |
|---|---|
| `ui/js/views/models.js` | `USED_BY` (fallback: the kind's label), `ESSENTIALS`, `ALSO`, `PICTURES` |
| `ui/js/views/image.js` | `MODEL_WORDS`, `FIRST_GUESS`, a Qwen-Image 2.1 lookup |
| `ui/js/views/studio.js` | `seedvr2-7b`, `birefnet`, `facefusion`, "Use Turbo" after a Qwen memory error |
| `ui/js/kit.js` | Qwen-Image 2.1 memory advice |
| `ui/js/views/faceswap.js`, `avatars.js` | `facefusion` |
| `ui/js/views/queue.js` | `/turbo/` in the time guess |
| `atelier/loras.py` | `FAMILIES` and family detection |
| `engines/control.py` | the `parts` repo ids (`part_dir`) |
| `engines/mlx_video/prequant.py` | `MODEL_PARTS` (`ltx-2.5`) |
| `atelier/avatars.py` | `start_model` (Qwen ids), `facefusion`, `birefnet`, the `ltx_video` engine |
| `atelier/server.py` | `_needed_models`, the Qwen fallback in `POST /api/avatars` |
| `atelier/mcp_server.py` | default image model, docstrings, `generate_video` uses `ltx-2.5` |
| `engines/mlx_image.py`, `engines/memory.py` | `NO_CFG`, `RUNS_ON_GB` |

`tests/test_fits.py` forbids `z-image-turbo` and `flux2-klein-4b` in the `models`, `image`, `video` and `studio` views: drive those from `features` and `fits`.

Done when: the [Verify](#verify) command passes, and the model was installed from the Models screen and generated one picture per claimed feature with the real engine. Without that run, report "real-run verification pending".

### Add a model that needs a new engine or a new kind

1. Follow "Adding an engine" in `docs/ARCHITECTURE.md`; add the engine to `engines.ENGINES` (and `engines.GRID` if it takes a start image's shape). Have the engine call `engines.read_ahead` on its weight files before loading (as `engines/mlx_image.py` does), or it loads slowly.
2. A new `kind` also needs `GROUPS`, `MAKE`, `SCREEN_NAME` in `models.js`, `KINDS` in `kit.js`, `ENGINE` in `ui/js/views/monitor.js`, a view with its nav link in `ui/index.html`, parameter checks in `server.py`, and `memory.CHECKED_KINDS` if a Mac that is too small must refuse its jobs.
3. A second video model also touches the hard-coded `ltx_video` / `ltx-2.5` names, LTX-shaped sizes and presets, `video.js` (it has a model picker, but low-memory, clip limits and time estimates come from the first installed video model), shared GPU memory counting and the prompt helper ([video-engine-and-long-video](./video-engine-and-long-video.md)).

Done when: as above.

### Change an installed model's files (`ignore`, `parts`, `CONTROL_VERSION`)

1. Remember: `is_installed` only checks that the marker exists. An installed user gets no update when you change these, because the repo commit did not change.
2. A new part commit makes `part_dir` point at a folder that is not there; a new `CONTROL_VERSION` makes `control_weights` return None. Both look installed and fail at run time.
3. Ship a way to fetch the files (detect the missing file and report not installed, or give the entry a new id), and test from an old install layout.

Done when: a scratch home holding the old files ends up with a model that both shows and loads correctly.

### Remove a model from the catalogue

1. Removing the entry strands the user's weights and marker: no row and no Remove button. Stored history still names the id, and running or queued jobs are looked up with `BY_ID[job.model]` (also `avatars.py`). Grep `BY_ID[` and decide how both are handled before deleting.
2. Delete the entry, its `PIPES` row, thumbnail, `NOTICE.md` row, API and MCP text, test expectations and the ids in the table above.

Done when: `git grep <id>` shows only intended mentions, `uv run pytest` passes, and a scratch server whose history names the removed id starts and shows that history.

### Change the downloader or clean-up

1. Read `tests/test_installer_edges.py` first; add the failing case there.
2. Keep invariants 4 to 10. Test with real snapshot layouts (relative links into `blobs/`), as the `snapshot` helper there does.

Done when: the [Verify](#verify) command passes. A real model's update and old-files removal is a separate, real run; `docs/STATUS.md` says removal of a real leftover has not been run.

## Gotchas

- Installed model, engine says "not installed" -> no `refs/main` after a download by commit -> `heal_ref` from the marker; keep the call in `engines/mlx_image._snapshot`. (code)
- Progress restarts for the file in flight after Pause or a stall -> no resume inside a file -> expected; do not promise otherwise in the UI (`test_the_models_screen_does_not_promise_to_go_on_inside_a_file`). (code)
- `POST /api/models/{id}/cancel` on an installed model with no download still runs `_discard`, which drops every snapshot except the marker's, including a pending update's, with no job or other-copy check -> call it only for `downloading` or `paused`, as the UI does; add the guard if you expose it elsewhere. (code)
- Progress stands still, or partials remain, during a `parts` download -> `_watch_bytes`, `_drop_partials` and the "paused" detection read only the main repo folder -> know this before debugging; Remove clears part folders, and so does Cancel on a model that is not installed yet. (code)
- Download hangs forever with no error -> Xet transfer -> leave `HF_HUB_DISABLE_XET` set. (comment in `atelier/config.py`)
- A probe fills `~/.cache/huggingface` -> ML library imported before `atelier` -> invariant 2, then look for partial downloads there. (`docs/STATUS.md` lesson 7)
- 403 on a first LTX install -> gated repo -> accept the licence, sign in under Settings › Network. (`README.md`, code)
- LTX "Loading model" for many minutes with an idle GPU -> loaded by repo id and downloading -> invariant 3. (`docs/STATUS.md` lesson 4)
- Scratch home that links to real models -> Install or Remove there acts on the real weights -> never run them there; unlink the links before deleting the folder; prefer APFS clones. (unverified, from session 2026-12-20)
- Screenshots or UI work need "installed" models -> write `<scratch home>/models/<id>.installed`, or install with a faked `hf_hub_download` as the tests do; no weights needed. (code)
- A model picture still shows an old product name -> it is painted in the image -> look at each new picture or run OCR. (unverified, from session 2026-12-06)
- Control depth maps leave white areas in the picture -> a newer control weight file -> keep `CONTROL_VERSION` on the 2601 file (`Union-2.1-2601-8steps`) and the `ignore` patterns that skip newer files; repeat the depth test before moving. (`docs/STATUS.md`, comment in `models.py`)
- LTX-2.5's Gemma processor fails to load -> `torchvision` removed -> keep it in `pyproject.toml`. `engines/birefnet_arch.py` imports it too (`torchvision.ops.deform_conv2d`). (code)
- New-model news lists LoRAs or helper repos -> loose `WATCH` pattern -> match base versions only. (code)
- A second video model (Kandinsky 6 Lite) is not on main: published as MIT, but its video VAE was found byte-identical to the HunyuanVideo VAE, whose licence excludes the EU, UK and South Korea. Do not merge that work without the maintainer's decision; `docs/MODELS_RESEARCH.md` still says "MIT, OK". (commit message of `545185b`, branch `claude/agitated-pike-567d2b`; the licence comparison itself was not re-checked)
- FLUX.3 Image Klein appears in the research doc -> not offered: revenue-capped licence (`NOTICE.md`) -> do not add it without a yes from the maintainer. (that it was declined: unverified, from session 2026-12-21)
- ComfyUI or other tools' weight files cannot be reused -> the app downloads its own copies from the listed repos. (code)

Maintainer-local notes (where weights live on the maintainer's machine) are kept outside this repository.

## Verify

```bash
uv run pytest tests/test_models_manage.py tests/test_installer_edges.py tests/test_image_models.py \
  tests/test_feature_gates.py tests/test_fits.py
```

Expected: all pass (111 at this commit), in seconds, no model files. `test_every_image_model_resolves_to_its_mflux_class_and_repo` skips without mflux. Then `uv run pytest` for the whole suite ([setup-testing-and-verify-loop](./setup-testing-and-verify-loop.md)).

These use fake downloads and fake engines. They do not prove that a repo downloads, loads or generates: for a catalogue or downloader change, also install and run the model for real.

## Related

- [image-engine-and-loras](./image-engine-and-loras.md), [video-engine-and-long-video](./video-engine-and-long-video.md), [mlx-video-low-memory-engine](./mlx-video-low-memory-engine.md)
- [memory-guard-and-low-memory-mode](./memory-guard-and-low-memory-mode.md), [job-queue-and-engine-lifecycle](./job-queue-and-engine-lifecycle.md)
- [http-api-and-lan-security](./http-api-and-lan-security.md), [data-storage-and-migrations](./data-storage-and-migrations.md), [configuration-brand-and-feature-switches](./configuration-brand-and-feature-switches.md)
- [avatars-and-face-swap](./avatars-and-face-swap.md) (FaceFusion), [ui-screens](./ui-screens.md)
- `docs/STATUS.md`: "Hard-won lessons" and "Lessons for the installer, the queue and MCP". `docs/LOW_MEMORY.md`, `docs/API.md`, `NOTICE.md`.
- Stale: `docs/MODELS_RESEARCH.md` ("`mlx_image.py` is wired to Qwen-Image 2.1 only" is no longer true; its Kandinsky licence line, see Gotchas). The `atelier/models.py` docstring says downloads go to "the Atelier drive". The `thumb` comment in `models.js` says klein and Z-Image Turbo have no picture; both do. The `engines/birefnet.py` comment says the installer writes no `refs/main`; it does.
