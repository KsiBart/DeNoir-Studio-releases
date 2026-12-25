# Orientation and architecture
> Applies to DeNoir-Studio at 221048e (origin/main), checked 2026-12-25. If the code disagrees with this page, the code wins and the page needs fixing.

## Read this when
- You are new to the repository and need to know where a change goes.
- You are about to add an import, a module, an engine, a route or a setting.
- A script looks in the wrong model cache, creates folders, or starts a large download.
- The app stopped starting, or starts slowly, after your change.
- A change in the checkout does not show up in the installed app.
- You want to know whether a model, a feature or a network option is allowed at all.
- An older document disagrees with the code.

## How it works

DeNoir Studio is a local image and video generation app (plus face swap) for Apple Silicon Macs. No cloud, no accounts, no telemetry. It is a Python 3.13 package still called `atelier` (the old product name), a FastAPI server, one job queue, a set of engines and a no-build HTML/JS UI in a pywebview window.

```
 atelier/ui (plain ES modules)      phone app / scripts      mcp_server.py (atelier-mcp, stdio)
        |  REST + /api/events          |  REST (LanGuard)          |  REST (address from server.json)
        v                              v                           v
 server.py        validation, routes, network guard
        v
 jobs.py  Queue   history, memory wait, cancel     -> avatars.py, long_video.py (multi-step jobs)
        v
 engines/__init__.py   ENGINES registry, one thread per engine, output_path()
        v
 mlx_image | ltx_video (+ mlx_video/) | mlx_upscale | birefnet | facefusion (subprocess, own venv)

 beside all layers: config.py (folders, settings, brand), models.py (CATALOG, downloads), safety.py, crashlog.py
```

**Layers and allowed imports**
- The UI reaches Python only over HTTP and the websocket. Keep it free of assumptions about which engine runs a model; read `Model.features` from `/api/models`.
- `server.py` calls `jobs.Queue`. It also imports two engine modules directly, `engines.facefusion` and `engines.outpaint`, for constants and checks, so those two must stay light at module top.
- Engines never import `server`. They import `config`, `models`, `loras`, `crashlog` and each other (`engines/mlx_image.py` also imports `avatars`, inside a function). `jobs` imports the `engines` package, so an engine that needs `jobs.Cancelled` imports it inside a function (see `engines/ltx_video.py`).
- `torch`, `mlx`, `mflux`, `diffusers` and `transformers` are imported inside engine modules or inside functions, never at the top of `server.py`, `jobs.py`, `models.py` or anything they import. Today importing `atelier.server` loads `numpy` and `huggingface_hub` but none of those five.

**Processes and runtimes.** The app is one Python process: the server and the engines share it (and its GIL). There are two GPU runtimes in it, MLX (images and upscale via mflux, and the low-memory video plan `mlx-q8`) and PyTorch Metal (LTX-2.5 through diffusers, BiRefNet, the Pose and Depth helpers in `engines/control.py`). FaceFusion is a separate checkout under `<models>/engines/facefusion` with its own venv, run as a subprocess, because its dependencies clash with the app's (`engines/facefusion.py`, `VERSION`). So "everything runs on MLX" is false. An engine module is imported only when its first job runs (`engines.get`), so a broken optional dependency does not take down the others.

**Start-up order** (`atelier/app.py`)
1. `atelier/__init__.py` imports `config`: brand and feature JSON, folders, `HF_HUB_CACHE`.
2. `app.py` imports `updates`, and under `python -m atelier.app` calls `updates.recover()`. If recovery changed code, it sets `ATELIER_RECOVERED` and `os.execv`s itself once.
3. Only then `import uvicorn`, `crashlog`, `network`.
4. `main()`: `crashlog.start`, `config.register_copy`, `network.free_port`.
5. `--server`: `_announce(port)` (writes `server.json`, imports `server`, starts Bonjour if sharing is on), then `uvicorn.run`. Window mode: imports `server`, `_serve` runs uvicorn on a thread and waits up to 10 s, then `_announce`, then the pywebview window.
6. Importing `server` builds `jobs.Queue` (loads `jobs.jsonl`, records lost jobs, marks jobs left queued or running as stopped unless another copy uses the data folder, starts `MAX_WORKERS` threads). The server lifespan starts the monitor sampler and the app and model update checks.

Why `recover()` comes first: an update cut off half-way can leave `uvicorn` or other packages out of step with the code, so the way back must run before any third-party import. Everything imported above that line (`__init__`, `config`, `updates`) must work with the standard library alone. `psutil` is imported inside functions there for the same reason.

`recover()` sits under `if __name__ == "__main__"`. The console script `uv run atelier` imports `atelier.app` and calls `main()`, so it does **not** recover, and it does not move old-brand folders either (`config._only_copy_starting` looks for `atelier.app` in the command line). The `build_app.sh` launcher, the DMG setup app and the in-app restart all use `-m atelier.app`; keep it that way.

**Import side effects.** Importing anything from `atelier` creates the settings folder and the model and data folders, reads the user's `settings.json`, and sets `HF_HUB_CACHE` (and `HF_HUB_DISABLE_XET`) before any library that caches downloads can be imported. Under `python -m atelier.app` it may also rename folders left under a previous brand name. For scripts this means:
- Set `ATELIER_HOME=<throwaway folder>` unless you really want the real library; it overrides saved folders and settings.
- Import `atelier` (for example `from atelier import config`) before `huggingface_hub`, `diffusers` or `mflux`. In the other order they use `~/.cache/huggingface`, find nothing, and may download many GB again.

**The name `atelier`.** The product is DeNoir Studio. Its name, logo, bundle id, repository and website come from `atelier/ui/brand/brand.json`.
- `atelier` may appear in: the Python package and import paths, the `atelier` and `atelier-mcp` commands, `ATELIER_*` environment variables, the Bonjour type `_atelier._tcp`, the logger name, `previous_names` in `brand.json`, and old comments.
- It must not appear in anything new that users or Apple see: UI text, error messages, names, ids, file or folder names, store fields, marketing.
- Never type "DeNoir Studio" in `.py`, `.js`, `.html` or `.css` under `atelier/` either; read `config.DISPLAY_NAME` or `brandName()` (`ui/js/store.js`).
- Do not "clean up" the old identifiers: installed copies, the phone app and agent configs depend on them.

## Map

| path | responsibility | touch it when |
|---|---|---|
| `atelier/app.py` | entry point, start-up order, window | start, quit, window, ports |
| `atelier/__init__.py`, `config.py` | import side effects, folders, settings, brand, features | a setting, a folder, a brand or feature switch |
| `atelier/server.py` | every route (docstring lists them), validation (`_create_job`), `LanGuard`, `_lan_allowed` | **any API change: open first** |
| `atelier/jobs.py` | `Queue`, `Job`, history, memory wait, cancel | **any queue change: open first** |
| `atelier/models.py` | `CATALOG`, installer, model updates, `unsupported` | **any model change: open first**, with `engines/image_models.py` for image models |
| `atelier/engines/__init__.py` | `ENGINES`, `GRID`, `fit`, `output_path`, engine threads | **any engine change: open first**, then `engines/<name>.py` |
| `atelier/engines/memory.py` | memory caps and needs | any change in what a job loads |
| `atelier/ui/js/views/<screen>.js` | one screen each, registered in `VIEWS` in `ui/js/app.js`; `studio.js` is the shared create layout | **any UI change: open first** |
| `atelier/ui/js/store.js`, `ui.js`, `kit.js`, `ui/style.css` | state and API calls, DOM helpers, shared components, design tokens | shared UI behaviour or look |
| `atelier/avatars.py`, `long_video.py` | jobs made of several engine steps | avatars, videos longer than one clip |
| `atelier/loras.py`, `monitor.py`, `posters.py`, `crashlog.py` | LoRA library, system monitor, video posters, logs and lost jobs | those features |
| `atelier/safety.py` | the minors block | only to make it stricter |
| `atelier/updates.py` | app updates and `recover()` | update flow; standard library only at top |
| `atelier/mcp_server.py`, `prompt_helper.py`, `network.py` | agent tools, prompt rewriting, LAN sharing and Bonjour | those features |
| `atelier/ui/brand/` | `brand.json`, `features.json`, logos | name or feature switches |
| `tests/` | fake engine, temporary `ATELIER_HOME` | every new route or queue behaviour |
| `scripts/` | build, DMG, release, engine probes and benchmarks | packaging, measuring |
| `NOTICE.md`, `LICENSE.md` | licences | a new model, library or vendored code |

## Invariants

1. **Keep the layers apart** (UI → `server.py` → `jobs.py` → `engines/*`). Breaking it causes import cycles or slow starts. Check: `grep -rnE "(from|import) .*\bserver\b" atelier/engines --include='*.py'` prints nothing; run the import check under Verify.
2. **One engine per file, registered in `engines.ENGINES`; heavy imports stay inside it.** A top-level `torch` or `mlx` import in the server path slows every start and can stop it. Check: the import check under Verify.
3. **Nothing outside the standard library above `updates.recover()`.** Otherwise a half-finished update cannot repair itself. Check: the top of `app.py`, `config.py`, `updates.py`; run `uv run pytest tests/test_update_safety.py`.
4. **Models are data.** Add a `Model(...)` entry (and for an image model a row in `image_models.PIPES`), not a new code path, unless it needs a new engine.
5. **Report progress through `progress(fraction, stage)` and let `jobs.Cancelled` pass.** It is an `Exception`, so re-raise it before any `except Exception`, or Stop does nothing. Kill subprocesses on any exception.
6. **Outputs only through `engines.output_path()`, inputs only from `config.UPLOADS`.** Never accept a path from a client. Check: `server._upload` and the param checks in `server._create_job`.
7. **This Mac only unless the user shares.** The server binds 127.0.0.1; `share_on_network` (off by default) opens it, and then `LanGuard` admits only `_lan_allowed` routes, with the access key when set. Never add settings, updates, Hugging Face sign-in or anything that acts on the Mac to that list, and add no other network-facing option. Keep the `Origin` checks (`_same_origin_only`, and the websocket's own) and the `sandbox` header on uploads. Check: `uv run pytest tests/test_edge_lan.py`.
8. **Do not weaken FaceFusion's content filter.** FaceFusion runs unmodified; no flag, patch, fork or add-on format that skips its check. (`AGENTS.md`, `docs/STATUS.md` lesson 8).
9. **The minors block holds in every build** (`safety.blocked`), whatever `features.json` says, including `unfiltered`. It runs in `jobs.Queue.submit`, the avatar routes, `server._create_job` (avatar jobs) and `prompt_helper`. `Queue.submit` reads only `prompt`, `description` and `scene_prompts`: if you add another text field that reaches a model, add it to that `safety.blocked` call. Check: `uv run pytest tests/test_safety.py`.
10. **No features meant for non-consensual images of real people.** Avatars come from a description or from photos of a fictional or consenting person (the consent tick in `views/avatars.js`); example and test media show generated people only.
11. **The brand lives in `brand.json`; no new `atelier`.** Check: `uv run pytest tests/test_brand.py` (it catches a typed product name, not a new "Atelier": grep your diff).
12. **No UI build step; colours and spacing from the CSS variables in `style.css`.**
13. **No new dependency for what a few lines can do.** `mflux` and `diffusers` stay pinned exactly in `pyproject.toml`; their APIs move fast.
14. **Licences.** The code is PolyForm Noncommercial 1.0.0 (`LICENSE.md`, with its "Required Notice" line; not MIT, not Apache). Dependencies stay credited in `NOTICE.md`. Never commit model weights.
15. **Check a model's licence from its own licence file, and check every bundled part** (VAE, text encoder, helpers), not just the model card. Add the row to `NOTICE.md`.
16. **The phone app consumes this API, wording included.** It relies on: `video_chips`; `clip_seconds` and `single_clip_seconds`; params `camera`, `motion`, `kept_clips`, `long_note`, `face_lock`, `face_lock_note`; stage texts (`step n/m`, `Clip n of m · …`, see `docs/API.md`); error texts shown as they are; `features` in `/api/info`; `?wait=` polling and `/frame`. Changing any of these needs a matching change in the phone app (its use is outside this repository).
17. **Do not describe the app with "denoise" or noise reduction** (similar pending marks; see `docs/TRADEMARK.md`, which also records the decision not to file).
18. **Do not name competing or inspiring apps** in code, docs or marketing, and keep icons unlike theirs; credit libraries and models by name (unverified, from session 2026-12-03).

### What outside consumers depend on

| consumer | depends on |
|---|---|
| iPhone companion app | the routes in `_lan_allowed`, the fields and texts of invariant 16, Bonjour `_atelier._tcp`, a bundled copy of `atelier/prompts.json`, `ui/brand/features.json` (its `_about` says the phone build reads it) and the brand files |
| design boards and screen captures kept outside | how screens look; `AGENTS.md` asks for them to be updated with every visible change (maintainer-local notes are kept outside this repository) |
| website | `brand.json` `website` points to it; its download links go to the public releases repository (`brand.json` `releases_repo`; seen on the live page 2026-12-25) |
| any copy under another brand or repository name | `brand.json` drives its folder names; `updates._repo_from_origin` makes it follow its own releases (`.repo` file, else the git `origin`; only a checkout of the brand's own `repo` follows `releases_repo`) |

### Licence limits

The strictest licence involved decides what may be done with a result. Weights are not shipped; users download them from the publisher. `NOTICE.md` is the list to keep.

| part | limit |
|---|---|
| app code | PolyForm Noncommercial: no commercial use |
| Qwen-Image 2.1 and Turbo | Qwen Research License: research and evaluation only |
| LTX-2.5 | LTX-2.x Community License: conditions and thresholds |
| FaceFusion and its models | OpenRAIL-AS: use restrictions |
| FLUX.2 klein 4B, Z-Image, Z-Image Turbo, control weights and helpers, SeedVR2 | Apache 2.0 |
| BiRefNet | MIT |

## Recipes

### Start work
1. Read `AGENTS.md`, then `docs/ARCHITECTURE.md`, then `docs/STATUS.md`: "Hard-won lessons" before touching an engine, "Lessons for the installer, the queue and MCP" before `models.py`, `updates.py`, `jobs.py`, `avatars.py` or `mcp_server.py`. Mind the stale lines under Related.
2. `uv sync`, then work against a throwaway folder: `ATELIER_HOME=/tmp/atelier-dev uv run python -m atelier.app --server`, and open `http://127.0.0.1:7860` (the next free port if 7860 is taken; details: [setup-testing-and-verify-loop](./setup-testing-and-verify-loop.md)).

Done when: `uv run pytest` passes before you change anything.

### Add an engine
1. Create `atelier/engines/<name>.py` with a class `Engine` providing `run(job, model, progress) -> list[Path]` and `unload()`.
2. In `atelier/engines/__init__.py`, register it in `ENGINES`; add a `GRID` entry if it takes sizes, and add its name to the `MLX` tuple if it uses the MLX allocator.
3. Follow the video engine's contract (`engines/ltx_video.py`): cap the framework's memory with `memory.cap_torch()` or `memory.cap_mlx()` before loading (the queue's wait uses `Model.peak_gb`), load from a local folder in bfloat16, synchronise the GPU before reporting progress, let `Cancelled` through, write only to `output_path()`, delete a half-written output on failure, free memory with the helpers in `engines/memory.py`.
4. Add `Model(...)` entries in `atelier/models.py`; a new `kind` also needs its parameter checks in `server._create_job`, a view in `ui/js/views/`, an entry in `VIEWS` in `ui/js/app.js` and a nav link in `ui/index.html`.
5. Update `docs/ARCHITECTURE.md` and `NOTICE.md`.

Done when: `uv run pytest` passes, the import check under Verify prints no heavy library, and one real job per model finished (first runs under the watchdog of `scripts/engine_probe.py`).

### Add a model
Follow [model-catalog-and-downloads](./model-catalog-and-downloads.md). Before writing code, check the licence (invariants 14, 15) and these past decisions:
- No second video model ships: `ltx_video` is the only video engine in `ENGINES`. A Kandinsky engine exists on the unmerged branch `claude/agitated-pike-567d2b`. Do not merge it without a maintainer decision: per the message of commit 545185b, its model card says MIT but its video VAE carries a different licence that excludes the EU, UK and South Korea (licence not re-checked for this page).
- Rejected or declined on licence: FLUX Fill and the Qwen inpainting ControlNet for Extend, HunyuanVideo / HunyuanImage (`docs/BACKLOG.md`, `docs/MODELS_RESEARCH.md`). FLUX.3 is not offered for licence reasons (`NOTICE.md`), although the `README.md` roadmap still lists it; FLUX.3 klein was proposed and declined, so do not propose it again as new (unverified, from session 2026-12-21).

Done when: `NOTICE.md` has the row and one real generation with the model succeeded.

Another unmerged branch, `claude/data-folder-name` (commit ffa8509), corrects the old data folder path in `AGENTS.md` and `docs/STATUS.md`; it was not in main on 2026-12-25.

### Write a script that uses the package
1. Decide which folders it may touch; for anything experimental set `ATELIER_HOME`.
2. Make `from atelier import config` the first import that could pull in a model library.

Done when: `config.HF_CACHE` is inside the folder you intended and nothing new appears in `~/.cache/huggingface`.

### Finish a user-visible change
1. Update `docs/BACKLOG.md` (requests and status) and `README.md`; update `docs/ARCHITECTURE.md` if files moved and `docs/API.md` if the API changed.
2. Check invariant 16 for the phone app.
3. Update design boards as `AGENTS.md` asks (maintainer-local notes are kept outside this repository).
4. In the pull request: tests pass, one generation per touched engine, a screenshot for UI changes (`CONTRIBUTING.md`).

Done when: every document above that your change contradicts has been edited.

## Gotchas

- Symptom: a change in the checkout does not appear in the installed app. -> Cause: there are two kinds of install. `scripts/build_app.sh --install` makes a launcher running this checkout and its `.venv`, uncommitted edits included. A DMG install runs its own copy under the settings folder's `app/`. A DMG bundle contains `payload.tar.gz`. -> Fix: run from the checkout, or release; `docs/STATUS.md` wrongly says every install is a launcher (code).
- Symptom: a script downloads many GB or finds no models. -> Cause: it imported an ML library before `atelier`. -> Fix: import `atelier` first (code; session 2026-12-03).
- Symptom: after a cut-off update, `uv run atelier` keeps failing. -> Cause: recovery runs only under `-m atelier.app`. -> Fix: `uv run python -m atelier.app` once (code).
- Symptom: a test script created folders in the real library. -> Cause: import side effects without `ATELIER_HOME`. -> Fix: set it (code).
- Symptom: you look for `ios/` or `site/` here. -> Cause: the phone app and the website are no longer part of this repository; do not recreate the folders (code: `docs/ARCHITECTURE.md`).
- Symptom: you consider shipping through an app store. -> Cause: a sandboxed app cannot download Python and the engines on first launch; the Mac app ships as a notarized DMG (unverified, from session 2026-12-04).
- Symptom: `main` behaves unlike the released app. -> Cause: the latest tag is `v0.8.0` and `main` carries later, unreleased work (FLUX.2 klein, Z-Image, LoRA, pose and depth, safer updates). Low-memory plans for 16 and 24 GB Macs have only been simulated (code: git tags, `README.md`).

## Verify

```bash
# layering: run from the repository root
ATELIER_HOME=$(mktemp -d) uv run python -c "import sys, atelier.server; print([m for m in ('torch','mlx','mflux','diffusers','transformers') if m in sys.modules])"
# expected: []

uv run pytest tests/test_brand.py tests/test_safety.py tests/test_edge_lan.py tests/test_feature_gates.py
# expected: all pass, a few seconds, no models needed

uv run pytest            # before a pull request
# after UI edits: the node --check loop under Verify in ui-screens.md
```

A passing suite uses a fake engine. It says nothing about a real model: after touching an engine, generate once with each affected model.

## Related

Sibling pages: [setup-testing-and-verify-loop](./setup-testing-and-verify-loop.md), [configuration-brand-and-feature-switches](./configuration-brand-and-feature-switches.md), [data-storage-and-migrations](./data-storage-and-migrations.md), [http-api-and-lan-security](./http-api-and-lan-security.md), [job-queue-and-engine-lifecycle](./job-queue-and-engine-lifecycle.md), [memory-guard-and-low-memory-mode](./memory-guard-and-low-memory-mode.md), [model-catalog-and-downloads](./model-catalog-and-downloads.md), [ui-shell-kit-and-design-system](./ui-shell-kit-and-design-system.md), [build-release-and-app-updates](./build-release-and-app-updates.md), [diagnostics-tools-and-troubleshooting](./diagnostics-tools-and-troubleshooting.md).

Trust for rules and intent: `AGENTS.md`, `NOTICE.md`, `docs/ARCHITECTURE.md` (file descriptions), the lessons in `docs/STATUS.md`. Known stale statements:

| document | stale statement | what is true |
|---|---|---|
| `docs/ARCHITECTURE.md` | "one worker thread, one job at a time" (diagram) | `MAX_WORKERS = 3`; `parallel_jobs` 1-3, never two per engine |
| `docs/ARCHITECTURE.md` | settings and `model-updates.json` under `Application Support/Atelier` | the folder carries the brand name (`config.APP_DIR`) |
| `docs/ARCHITECTURE.md` | the only network traffic is model downloads you start | also app and model update checks (on by default), Hugging Face sign-in, `uv sync`, and the optional prompt helper |
| `atelier/jobs.py` docstring | "One worker runs one job at a time" | same as above |
| `docs/ARCHITECTURE.md` | memory cap applies to "both engines" | there are more engines now |
| `docs/STATUS.md` | "Last updated 2026-12-04", "24 tests", `Atelier` data and settings folders, installed app is a launcher, roadmap lists shipped work | see `config.py` and the Gotchas above |
| `docs/BACKLOG.md` | row 15 (pose and depth) "In progress" | merged at 221048e; rows 2 and 7 "to merge" are also in the code |
| `CONTRIBUTING.md` | "good first contributions" include image editing and SeedVR2 upscaling | both exist; `ruff` is not a project dependency; an image model also needs an `image_models.PIPES` row |
| `AGENTS.md`, `docs/API.md` | data or `server.json` paths under the old name | use `config.paths()` or Settings → Storage |
| `README.md` | MCP tools are `generate_image`, `generate_video`, `list_models` | `mcp_server.py` also has avatar and LoRA tools |
| `server.py` docstring, first line | listens on 127.0.0.1 only | unless `share_on_network` is on |
| `docs/MODELS_RESEARCH.md` | "`engines/mlx_image.py` is wired to Qwen-Image 2.1 only"; Kandinsky ranked as MIT | `image_models.PIPES` exists; see the licence warning under "Add a model" |
