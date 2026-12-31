# Local setup, tests and the everyday verify loop

> Applies to DeNoir-Studio at 221048e (origin/main), checked 2026-12-25. If the code disagrees with this page, the code wins and the page needs fixing.

## Read this when

- You need a working environment, the app window, or a server you can safely break.
- You are about to run a script or REPL that imports `atelier`.
- You add a test, a route, a queue behaviour, a model or a dependency.
- A test fails only on your Mac, only in the full run, or only when run alone.
- The suite is green and you must decide what still needs a manual check.
- You moved or renamed the checkout.

## How it works

**Environment.** `pyproject.toml` requires Python `>=3.13,<3.14`; `uv.lock` pins every package. `uv sync` creates `.venv` with the runtime packages and the `dev` group (`pytest`, `httpx`), and installs `atelier` as an editable package. It downloads Python 3.13 if uv has none, and the locked wheels (roughly 0.35 GB compressed for Apple Silicon by the sizes in `uv.lock`; `torch` is the largest). It downloads no model weights: those come later from the Models screen. The UI is plain files with no build step.

**The data folder is chosen at import time.** `atelier/__init__.py` imports `atelier.config`, and importing `config` already:

1. computes `APP_DIR` (settings, `server.json`), `MODELS` and `HOME` (outputs, uploads, history, logs, LoRAs),
2. creates those folders,
3. sets `HF_HUB_CACHE` to `MODELS / "hf"`.

So `ATELIER_HOME` must be in the environment before the first `import atelier...`. Setting it afterwards changes nothing. With it set, `APP_DIR` and `HOME` are that folder, `MODELS` is `<folder>/models`, `models_dir`/`data_dir` settings are ignored (`config._resolve`), and the rename migration of old folders does not run (`config._only_copy_starting`). Without it, any importer uses your real folders, and `models.remove` deletes real weights.

```
ATELIER_HOME set?  --> <home>/settings.json, server.json, outputs, jobs.jsonl, <home>/models/hf
          not set  --> the user's real settings, history and models (config.auto_folder)
```

**Tests.** No weights and no real engines. Three layers:

- `tests/conftest.py` sets `ATELIER_HOME` to a fresh temporary folder before anything imports `atelier`, and defines the `big_mac` fixture.
- `tests/test_api.py` does, at module import: sets its own temporary `ATELIER_HOME`; registers a module `fake_engine` and points `engines.ENGINES` entries `mlx_image`, `ltx_video`, `mlx_upscale`, `birefnet` at it; writes `<MODELS>/<id>.installed` markers for `qwen-image-2.1`, `ltx-2.5`, `seedvr2-7b`, `birefnet`; replaces `memory.need` with a function returning 0 (the original stays as `real_need`); creates `client = TestClient(app)`.
- Other files do `from test_api import client, wait`, which runs that setup once.

These module-level patches are process-wide and never undone. In a full run every test sees them; a file run alone sees them only if it imports `test_api`.

`FakeEngine.run(job, model, progress)` writes `b"png"` to `engines.output_path(...)`. Job params switch its behaviour: `count` (several outputs, appearing one by one), `slow` (0.2 s per step, for cancel and queue tests), `fake_mp4` (a real one-second video). For long videos, temporarily assign `FakeEngine.run = long_clip_engine(...)` and restore `orig_run`.

`wait(job_id, states=..., timeout=30)` polls `GET /api/jobs` and returns the job as soon as it reaches a wanted state.

**Timeouts.** A wait that returns on success costs nothing when generous, so job waits are 30 s (5 s failed on a busy Mac). A test that depends on what the queue asks for first drains jobs left by earlier tests (`test_the_queue_waits_for_each_clip_of_a_long_video_by_its_own_length` in `tests/test_low_memory.py`). Follow both patterns.

## Map

| Path | Responsibility | Touch it when |
|---|---|---|
| `atelier/app.py` (`main`) | Entry point: window, or server only with `--server` | Start-up order changes |
| `atelier/config.py` (`_resolve`, `APP_DIR`, `settings`) | Folders, settings, `ATELIER_HOME` | Data-folder behaviour; see [data storage](./data-storage-and-migrations.md) |
| `pyproject.toml`, `uv.lock` | Dependencies, pins, pytest `testpaths` | Adding or bumping a package |
| `tests/conftest.py` | Temporary home, `big_mac` | A new suite-wide safety fixture |
| `tests/test_api.py` | Fake engine, `client`, `wait`, `PNG`, `write_clip`; API, queue, memory wait, LAN basics, upload, long video | Any new route or queue behaviour |
| `tests/test_edge_routes.py`, `test_edge_uploads.py`, `test_edge_settings.py` | Bad values give 4xx; file params stay inside `config.UPLOADS`; bad settings refused | New POST param, file param, setting |
| `tests/test_edge_lan.py` | Every route is in `ALLOWED` or refused to another device | New route, especially one phones may use |
| `tests/test_edge_queue.py` | Cancel/delete in every state, order, engine errors, history after restart (`gate`, `until`) | Queue behaviour |
| `tests/test_fits.py`, `test_low_memory.py`, `test_video_plans.py` | Fits-this-Mac, low-memory plans (`mac()` helper), video plan choice; `test_fits.py` also checks docs and MCP text against the model table | Memory numbers, new model |
| `tests/test_image_models.py`, `test_control.py`, `test_loras.py`, `test_outpaint.py`, `test_feature_gates.py` | Image pipelines, Pose/Depth, LoRA, Extend geometry, feature-based model choice | Image features |
| `tests/test_long_video_edges.py`, `test_video_preview.py`, `test_upscale_progress.py`, `test_remove_bg.py`, `test_read_ahead.py` | Long video run, draft preview, upscale progress, background removal, read-ahead | Those engines |
| `tests/test_mlx_video.py`, `test_mlx_video_decode.py`, `test_mlx_video_text.py` | MLX port against diffusers/transformers on tiny random models | `atelier/engines/mlx_video/` |
| `tests/test_gil.py` | Calls that must not freeze the server; needs the Apple GPU | Memory-freeing code |
| `tests/test_avatars.py`, `test_avatar_edges.py` | Avatar store, API, multi-step jobs | Avatars |
| `tests/test_models_manage.py`, `test_installer_edges.py` | Models screen, downloads, FaceFusion install | Model management |
| `tests/test_updates.py`, `test_update_safety.py` | App updates and recovery | `atelier/updates.py` |
| `tests/test_mcp_errors.py`, `test_prompt_helper.py`, `test_monitor.py`, `test_crashlog.py` | MCP error text, prompt helper (fake local server), Monitor, crash log | Those modules |
| `tests/test_first_launch.py` | Clean or damaged data folder, in a fresh interpreter | Start-up and history loading |
| `tests/test_brand.py`, `test_safety.py` | Product name only from `brand/`; feature switches; minors block | Strings, switches |

## Invariants

1. **Set `ATELIER_HOME` before importing `atelier`.** Otherwise a test or script writes to, or deletes from, the real folders. Check: the assignment in `tests/conftest.py` stays above every `atelier` import; for a script, `uv run python -c "from atelier import config; print(config.paths())"` shows only paths under your folder.
2. **`ATELIER_HOME` must be a non-empty absolute path.** `config` tests it for truthiness, so an empty variable silently means "real folders". Check: `echo "${ATELIER_HOME:?}"`.
3. **In scripts, `import atelier` (or anything from it) comes before `huggingface_hub`, `diffusers` or `mflux`.** Otherwise the library uses the default cache and may download many GB again. Check: the import order, as in `scripts/engine_probe.py`.
4. **A test must not depend on this Mac's memory.** A test that expects the full-precision path uses `big_mac` (256 GB total, 200 GB free, reserve recomputed, wired 0); a small-Mac test uses `mac(monkeypatch, ram_gb)` from `tests/test_low_memory.py`. Without `big_mac`, such tests fail on smaller Macs: Z-Image refused, low-memory plans chosen, shorter clips. Autouse examples: `tests/test_control.py`, `test_loras.py`, `test_image_models.py`. `big_mac` does not change `config.TIER`, which is read from the real Mac, so do not assert tier-dependent setting defaults.
5. **All tests in a run share one home and one queue.** Reset every setting you change (`put("/api/settings", json={key: None})` in `finally`), assert only your own keys and jobs, and delete `.installed` markers you add.
6. **Never use the real Trash in a test.** There is no suite-wide stub: a test that trashes results patches `jobs.to_trash` with `monkeypatch`, as the trash tests in `tests/test_api.py` do.
7. **A fake must behave like the engine it replaces.** Name outputs through `engines.output_path` and honour `params["_index"]`; where later code opens the file, write a real small picture or video, since `b"png"` cannot be decoded.
8. **Tests and test images show only generated or consenting people.** See [avatars](./avatars-and-face-swap.md).
9. **A new route or queue behaviour gets a test** (`AGENTS.md`). `tests/test_edge_lan.py` fails for a route a phone can reach that is not in its `ALLOWED` list.
10. **`uv.lock` is committed together with `pyproject.toml`.** Installed copies update with `uv sync --frozen` (`updates._sync`), which installs the lock as it is. Check: `uv lock --check`.
11. **Test work stays away from port 7860 and from other people's processes.** 7860 is the default of the everyday app, and `atelier-mcp` talks to whatever `server.json` in its settings folder names. Stop only the PID you started, not `pkill -f 'atelier.app'`.

## Recipes

### Set up and run

Needs an Apple Silicon Mac, macOS 14 or newer, git and [uv](https://docs.astral.sh/uv/) (`CONTRIBUTING.md`).

1. `uv sync`
2. Window: `uv run atelier`
3. Server only: `uv run python -m atelier.app --server`, then open the address in `server.json` of the settings folder (7860, or the next free port).
4. Tests: `uv run pytest`

`--server` is the only argument `app.main` reads. There is no `--port` and no `--help`; unknown flags are ignored and the window opens.

Done when: the UI loads, or pytest prints its summary.

### Work against an empty folder

```bash
export ATELIER_HOME="$(mktemp -d)"
printf '{"port": 7930, "check_updates": false, "check_model_updates": false, "keep_models_loaded": false}' > "$ATELIER_HOME/settings.json"
uv run python -m atelier.app --server &
SERVER=$!
for i in {1..150}; do [ -f "$ATELIER_HOME/server.json" ] && break; sleep 0.2; done
cat "$ATELIER_HOME/server.json"      # the real URL: the port moves if 7930 is taken
# ...work...
kill $SERVER
```

An agent should not use `&`: run the server line as a tracked background task of its tool (see Gotchas), with `ATELIER_HOME` set in the same command.

No model is installed there, so Generate is refused; screens, settings, empty states and refusals work. Not isolated by `ATELIER_HOME`:

- the Trash (`jobs.to_trash` moves files to the user's Trash),
- the Hugging Face sign-in (`/api/hf/login` and `/api/hf/logout`; only `HF_HUB_CACHE` is redirected),
- the app code (**Update** in Settings acts on the folder the server runs from),
- memory and the GPU, shared with any other running copy.

To try real models without downloading again, put links or APFS clones (`cp -c -R`) into `$ATELIER_HOME/models`: for each model its `<id>.installed` marker and its weight folders under `hf/` (the app treats a model as installed when the marker exists; FaceFusion lives under `engines/` instead). With links, never press Install or Remove there (they act on the real weights), and remove the links before deleting the folder.

Done when: `curl -s --retry 20 --retry-connrefused --retry-delay 1 <url>/api/system` (with `<url>` from `server.json`) shows `"home"` equal to your folder.

### A server with fake engines (to click through results)

Run from the repository root; `test_api` picks its own temporary home.

```bash
uv run python - <<'EOF'
import sys
sys.path.insert(0, "tests")
from test_api import app, config          # fake engine, installed markers, temporary home
import uvicorn
config.save_settings({"check_updates": False, "check_model_updates": False})
uvicorn.run(app, host="127.0.0.1", port=7931)
EOF
```

Image jobs finish at once. The output files are not real pictures, so tiles stay empty; post `"fake_mp4": true` in video params for a playable clip. Stop with Ctrl-C.

To queue a job from a second shell:

```bash
curl -s -H 'Content-Type: application/json' -d '{"kind":"image","model":"qwen-image-2.1","params":{"prompt":"a cat"}}' http://127.0.0.1:7931/api/jobs
curl -s http://127.0.0.1:7931/api/jobs
```

Done when: the second command shows that job with `"state": "done"`.

### Add a test

1. Put it in the file the Map names. For a new file, start with `from test_api import client, wait  # noqa: F401` before importing other `atelier` modules that depend on the home.
2. Reuse `PNG`, `write_clip`, `long_clip_engine` (from `test_api`), `_fake_engine` and `_job` (from `test_image_models`, needs `mflux`), `png` (from `test_avatars`).
3. To see a server bug as a 500 instead of an exception, use `TestClient(server.app, raise_server_exceptions=False)`.
4. To act as a phone, use `TestClient(app, client=("192.168.1.20", 50000))`; the default host `testclient` counts as this Mac (`server.LOOPBACK`). A phone gets 403 until `share_on_network` is true: set it through the default `client` and put it back to `None` afterwards (the `sharing` fixture in `tests/test_edge_lan.py` shows how).
5. To test the memory guard, call `real_need`; `memory.need` is stubbed.

Done when: the test passes alone (`uv run pytest tests/test_x.py`) and in the full run, and fails with your change reverted.

### Add a route or queue behaviour

1. Route: add the behaviour test in `tests/test_api.py`; bad values in `tests/test_edge_routes.py`; file params in `tests/test_edge_uploads.py`.
2. Decide LAN access. If phones may call it, add it to `server._lan_allowed` and to `ALLOWED` in `tests/test_edge_lan.py`; see [HTTP API](./http-api-and-lan-security.md).
3. Queue: cover cancel, delete, error and restart in `tests/test_edge_queue.py`; see [job queue](./job-queue-and-engine-lifecycle.md).

Done when: `uv run pytest tests/test_api.py tests/test_edge_*.py` passes.

### Add or update a dependency

1. First check that a few lines cannot do it (`AGENTS.md`).
2. `uv add <package>` (`uv add --dev <package>` for test tools), or edit `pyproject.toml` and run `uv lock`.
3. `mflux` and `diffusers` stay pinned with `==` (`AGENTS.md`: their APIs move fast). The engines import deep module paths (`mflux.models...` in `engines/mlx_image.py`, `mlx_upscale.py` and `control.py`; `diffusers.pipelines.ltx2...` in `engines/ltx_video.py`) and the MLX tests compare against diffusers classes. To bump one: change the pin, `uv lock`, `uv sync`, run the suite, then generate once with every model it serves.
4. Keep `torchvision` (LTX-2.5's Gemma processor needs it, and `engines/birefnet_arch.py` uses it) and `av` (video writing and reading: LTX output, `long_video.py`, `posters.py`), even if they look unused. `mlx-lm` is left out on purpose.

Done when: `uv lock --check` passes and the suite is green.

### Add a model (test side)

Expect `tests/test_fits.py` to fail until the other places agree with `atelier/models.py`: the `REFUSED` table in that test (which models each RAM size cannot run), `docs/API.md` and the MCP tool descriptions (every image model named; each model with fewer features listed as `<id>: <features>`). That is intended; see [model catalogue](./model-catalog-and-downloads.md).

Done when: `uv run pytest tests/test_fits.py tests/test_brand.py` passes.

### Check by hand what tests cannot

The suite never runs a real engine and has no browser test.

1. UI change: copy each changed `.js` file to a temporary `.mjs` and run `node --check`. Plain imports of UI modules in Node fail or hang, because they expect a browser; use the [smoke import with stubs](./ui-shell-kit-and-design-system.md#verify) to check the import graph.
2. Click through in a browser against one of the servers above, including an empty history, both themes, 1024x680 (the window's `min_size`) and 1440x920 (default).
3. Check typing, buttons, thumbnails, video tiles and dialogs in the native window (`uv run atelier`): it is WebKit, and some faults appear only there. Automate only a browser on a test server, since typing into the window can land in someone's prompt box. `scripts/webkit_probe.py` does that in WebKit: JavaScript steps, pictures and a trackpad pinch, in a window of its own.
4. Engine change: generate once with each model you touched and record the result or timing (`AGENTS.md`, `CONTRIBUTING.md`). Run one GPU job at a time, with enough free memory; see [memory guard](./memory-guard-and-low-memory-mode.md) and [diagnostics](./diagnostics-tools-and-troubleshooting.md). Use an isolated home for it, with the model linked or cloned in as described under "Work against an empty folder".
5. UI change: the repository rules also ask for a screenshot in the PR (`CONTRIBUTING.md`) and design boards update (`AGENTS.md`).

Done when: you can say which screens and which models you actually ran, and which you did not.

### Move or rename the checkout

`.venv` holds absolute paths (script shebangs, the editable install). Delete `.venv` and run `uv sync`. A launcher built by `scripts/build_app.sh` also hard-codes the path: run `scripts/build_app.sh --install` again. Re-register any MCP client that names the old folder, and run `git worktree repair` for linked worktrees.

Done when: `uv run pytest` starts and `head -3 .venv/bin/pytest` shows the new path.

### Run several changes or testers side by side

1. Give each change its own git worktree with its own `uv sync`, its own `ATELIER_HOME` and its own port (`"port"` in that home's `settings.json`). Two people or agents in one checkout mix their uncommitted edits.
2. Land shared helpers first, then the areas that use them, then merge one branch after another. Conflicts are common in `studio.js`, `kit.js`, `style.css`, `app.js`, `server.py` and `docs/ARCHITECTURE.md`: read both sides and keep both changes. (unverified, from sessions 2026-12-03 to 2026-12-05)
3. For a stability round before a release, split by area: screens in both themes and two window sizes; the API with malformed and concurrent requests; the prompt helper with a failing stub; a phone-like client while the server restarts; real models. Only the last one may use the GPU. The others run without weights, where `POST /api/jobs` answers 409, and fake an install as described in [model catalog](./model-catalog-and-downloads.md#gotchas).
4. Someone other than the finder reproduces each fault; each fix comes with a test that fails on the old code.

Done when: after the last merge `node --check` passes on every UI file, `uv run pytest` passes, and every changed screen was clicked through again.

## Gotchas

- Symptom: a script starts a multi-GB download. -> Cause: it imported an ML library before `atelier`. -> Fix: import `atelier.config` first. (code: `config` sets `HF_HUB_CACHE`)
- Symptom: a job in a test ends with `'types.SimpleNamespace' object has no attribute 'used'`, only in a multi-file run. -> Cause: `tests/test_crashlog.py` calls `crashlog.start`, which stays in effect for the rest of the process, so every later job start and finish reads `psutil.virtual_memory().used` (`crashlog._mem`); several mocks in `tests/test_api.py` (the `mac` fixture) and `tests/test_low_memory.py` (`mac()`) have no `used`. Still open. -> Fix: rerun the file alone; in new mocks give `total`, `available`, `used` and `percent`, as `big_mac` does. (code; seen in monitor tests and the long-video queue test, unverified, from session 2026-12-24)
- Symptom: a timing test fails under load, or blocks `scripts/release.sh`, which runs the suite. -> Cause: another heavy job, or jobs still queued from earlier tests. -> Fix: rerun on a quiet Mac; in the test, drain the queue first and wait with 30 s. (`release.sh` runs the suite: code; the failures under load: unverified, from session 2026-12-20)
- Symptom: a test passes in the full run and behaves differently alone (real memory checks, real engines, refused models). -> Cause: it does not import `test_api`. -> Fix: import from `test_api`. (code)
- Symptom: MLX tests did not run, suite green. -> Cause: `pytest.importorskip("mlx.core")` / `("mflux")`. -> Fix: run `uv run pytest -rs` and read the skips. (code)
- Symptom: a JavaScript behaviour test passes on a Mac without Node. -> Cause: `tests/test_loras.py` and `test_feature_gates.py` `return` early when `node` is missing, so it counts as passed, not skipped. -> Fix: check `which node` before trusting them. (code)
- Symptom: the UI looks unchanged after an edit. -> Cause: the page was already loaded (files are sent with `Cache-Control: no-cache`). -> Fix: reload. (code)
- Symptom: your script reaches the wrong server. -> Cause: the wanted port was taken and the server moved to the next one. -> Fix: read `server.json`, confirm with `lsof -nP -iTCP:<port> -sTCP:LISTEN`. (code)
- Symptom: the Monitor or UI shows no data. -> Cause: the dev server died, for example one started as `(cmd &)` from an agent shell. -> Fix: run it as a tracked background process and check it answers before reading code. (unverified, from session 2026-12-03)
- Symptom: a traversal test gets 405 where 404 was expected. -> Cause: an encoded slash changes the route match. -> Fix: accept both, as `tests/test_api.py` does for `/api/samples/..%2Fstyle.css`. (code)
- Symptom: a verification script polls for hours. -> Cause: relative paths or an unchecked failed request. -> Fix: absolute paths, stop on the first failed request, bound every wait. (unverified, from session 2026-12-05)

Testing the DMG setup or an app update on throwaway copies belongs to [build and release](./build-release-and-app-updates.md). Maintainer-local notes are kept outside this repository.

## Verify

| Command | Expected |
|---|---|
| `uv run pytest -q -rs` | All pass. At 221048e on a 256 GB Apple Silicon Mac with Node: 1445 passed, 5 skipped in 131 s without `tests/test_gil.py` (run 2026-12-25 with `--ignore=tests/test_gil.py`); that file adds 2 tests that need the GPU and was not run. The 5 expected skips are value cases in `tests/test_edge_routes.py`. More skips mean GPU or MLX tests did not run. |
| `uv run pytest -q -W error::DeprecationWarning` | Same result, no deprecation errors (not re-run for this page). |
| `uv run pytest -q tests/test_brand.py tests/test_edge_queue.py` | Passes in a few seconds. |
| `uv lock --check` | Lock matches `pyproject.toml`. |

Tests that need hardware or packages and skip without them: `tests/test_gil.py` (whole file: `torch` and the Apple GPU); `test_mlx_video*.py` (whole files: `mlx.core`); two tests in `test_video_plans.py` (`mlx.core`); some tests in `test_control.py`, `test_api.py`, `test_image_models.py`, `test_loras.py`, `test_low_memory.py`, `test_long_video_edges.py` (`mflux`). The suite also calls macOS tools (`vm_stat`, `sips`), so run it on macOS. `pytest-xdist` is not installed; run serially.

A green run says nothing about real engines, real weights or what the UI looks like.

## Related

- [Orientation and architecture](./orientation-and-architecture.md), [data folder](./data-storage-and-migrations.md), [configuration](./configuration-brand-and-feature-switches.md), [diagnostics](./diagnostics-tools-and-troubleshooting.md)
- `AGENTS.md` "Run" and "Tests": correct on commands. Stale: it names the pre-rename data folder, and says tests run "in seconds".
- `CONTRIBUTING.md`: its setup steps work. It asks for `ruff format`, but ruff is not a project dependency.
- `docs/STATUS.md`: read its lessons before touching an engine; its test count ("24 tests") is stale.
