# Maintainer handbook

> Applies to DeNoir-Studio at 221048e (origin/main), checked 2026-12-25. If the code disagrees with this page, the code wins and the page needs fixing.

Start here. This folder says how the app works, what must not break, how to change it and how to check a change.

## What this repository is

- DeNoir Studio: an Apple Silicon Mac app that generates images and video and swaps faces, all on the Mac.
- A Python 3.13 package that still carries the old name `atelier`; the product name lives only in `atelier/ui/brand/brand.json`.
- It also holds the MCP server for agents (`atelier-mcp`), the DMG and release scripts, and the in-app updater.
- The iPhone app and the website are not here. The iPhone app uses this app's HTTP API.
- The code is source-available, not open source (PolyForm Noncommercial, `LICENSE.md`); every model has its own licence (`NOTICE.md`).

## The app in 60 seconds

```
UI (plain ES modules)   iPhone app   MCP server      all speak HTTP to
        server.py    validates, guards the network, refuses early
        jobs.py      one queue: history, memory wait, progress, Cancel
        engines/*    one module per engine, one thread per engine, loaded on first use
```

- A click becomes `POST /api/jobs`. `server.py` checks it, `jobs.Queue` stores it and runs it, an engine writes files to the data folder, and `/api/events` pushes every step back to the UI.
- One process holds the server and all models, so a blocked thread or the Python lock freezes everything. FaceFusion alone runs as a subprocess in its own environment.
- GPU memory is the Mac's memory. Before a job loads, the queue compares the model's declared need with what is free. Small Macs get a low-memory plan.
- Models are data (`atelier/models.py`, `engines/image_models.py`). The UI offers what a model's `features` say.
- Importing `atelier` has side effects: it creates folders and points the download cache at the app's models folder.

Longer version: [orientation and architecture](./orientation-and-architecture.md).

## Task router

Commands run from the repository root. Run `uv sync` once first; in a checkout that a running app uses, read [setup](./setup-testing-and-verify-loop.md) before that.

| If you need to ... | Read | First command |
|---|---|---|
| set up, run or test the app | [setup-testing-and-verify-loop](./setup-testing-and-verify-loop.md) | `uv sync` |
| find where something lives, or check licence limits | [orientation-and-architecture](./orientation-and-architecture.md) | `git ls-files atelier` |
| explain a failure you see | [gotchas](./gotchas.md), then [diagnostics](./diagnostics-tools-and-troubleshooting.md) | `uv run pytest tests/test_crashlog.py tests/test_monitor.py` |
| add or change a route, a job parameter or what a phone may reach | [http-api-and-lan-security](./http-api-and-lan-security.md) | `uv run pytest tests/test_edge_lan.py` |
| change queueing, Cancel, progress or engine threads | [job-queue-and-engine-lifecycle](./job-queue-and-engine-lifecycle.md) | `uv run pytest tests/test_edge_queue.py tests/test_read_ahead.py` |
| change a memory figure, or support a smaller Mac | [memory-guard-and-low-memory-mode](./memory-guard-and-low-memory-mode.md) | `uv run pytest tests/test_fits.py tests/test_low_memory.py` |
| add, update or remove a model, or change downloads | [model-catalog-and-downloads](./model-catalog-and-downloads.md) | `uv run pytest tests/test_models_manage.py tests/test_fits.py` |
| change image generation, strength, edits or LoRAs | [image-engine-and-loras](./image-engine-and-loras.md) | `uv run pytest tests/test_image_models.py tests/test_loras.py` |
| upgrade `mflux` | [image-engine-and-loras, Recipe 4](./image-engine-and-loras.md#recipes), then [image-tools, Recipe 5](./image-tools-extend-control-upscale-cutout.md#recipes) | `git grep -nE "mflux" -- atelier scripts tests pyproject.toml` |
| change Extend, pose and depth, Upscale or Remove background | [image-tools-extend-control-upscale-cutout](./image-tools-extend-control-upscale-cutout.md) | `uv run pytest tests/test_outpaint.py tests/test_control.py` |
| change video or long video | [video-engine-and-long-video](./video-engine-and-long-video.md) | `uv run pytest tests/test_video_plans.py tests/test_long_video_edges.py` |
| change the low-memory MLX video port or its vendored code | [mlx-video-low-memory-engine](./mlx-video-low-memory-engine.md) | `uv run pytest -rs tests/test_mlx_video.py` |
| change avatars, face lock or Face Swap | [avatars-and-face-swap](./avatars-and-face-swap.md) | `uv run pytest tests/test_avatars.py tests/test_avatar_edges.py` |
| change the agent tools, Improve prompt or example prompts | [mcp-server-and-prompt-helper](./mcp-server-and-prompt-helper.md) | `uv run pytest tests/test_mcp_errors.py tests/test_prompt_helper.py` |
| change a screen | [ui-screens](./ui-screens.md) | `ATELIER_HOME=/tmp/atelier-dev uv run python -m atelier.app --server` |
| change shared UI parts, colours, keys or focus | [ui-shell-kit-and-design-system](./ui-shell-kit-and-design-system.md) | the same server, then the smoke import on that page |
| add a setting, rename the product or switch a feature off | [configuration-brand-and-feature-switches](./configuration-brand-and-feature-switches.md) | `uv run pytest tests/test_brand.py tests/test_edge_settings.py` |
| change what is stored, or move data | [data-storage-and-migrations](./data-storage-and-migrations.md) | `uv run pytest tests/test_first_launch.py tests/test_edge_uploads.py` |
| build, release, or fix an update | [build-release-and-app-updates](./build-release-and-app-updates.md) | `scripts/release.sh patch` (dry run; publishes nothing) |

## Golden rules

These cost the most when broken. The linked page has the reason and the check.

1. **Set `ATELIER_HOME` to a throwaway absolute path for every experiment.** Without it a script writes to the real library, and `models.remove` deletes real weights. [Setup](./setup-testing-and-verify-loop.md#invariants)
2. **Import `atelier` before any ML library, and load models from the local folder, never by repo id.** Otherwise a script downloads 100 GB or more to the wrong place. [Models](./model-catalog-and-downloads.md#invariants)
3. **One process with models at a time, and big GPU jobs only under a watchdog.** An uncapped job can take the whole Mac down. [Diagnostics](./diagnostics-tools-and-troubleshooting.md#invariants)
4. **Every engine run goes through the queue; every engine caps its memory and declares its need.** [Memory guard](./memory-guard-and-low-memory-mode.md#invariants)
5. **Re-raise `jobs.Cancelled` before any `except Exception`.** Otherwise Stop becomes a failure or is ignored. [Job queue](./job-queue-and-engine-lifecycle.md#invariants)
6. **Never block the event loop, and never call `torch.mps.empty_cache()` directly.** Either one freezes the whole app. [Job queue](./job-queue-and-engine-lifecycle.md#invariants)
7. **Keep `_lan_allowed` narrow, and accept no path from a client.** A new route under an allowed prefix is reachable from the Wi-Fi at once. [HTTP API](./http-api-and-lan-security.md#invariants)
8. **Never weaken FaceFusion's content check, the block on sexual content with minors, or the consent rules.** [Avatars](./avatars-and-face-swap.md#invariants), [HTTP API](./http-api-and-lan-security.md#safety-block)
9. **Old data must still load: new per-job values go into `params`, not into `Job` fields; write the new file before deleting the old one.** [Data](./data-storage-and-migrations.md#invariants)
10. **Only the standard library may load before `updates.recover()`, and `uv.lock` is committed with every dependency change.** Otherwise an installed copy cannot repair or update itself. [Releases](./build-release-and-app-updates.md#invariants)
11. **Check a model's licence, bundled parts included, before writing code for it.** [Orientation](./orientation-and-architecture.md#invariants)
12. **Publishing needs the owner's explicit yes, each time.** A release is public although this repository is private. Installed copies do not go back to an older version. [Releases](./build-release-and-app-updates.md#invariants)

## Verify loop

Run in this order; stop at the first failure.

1. The narrow tests from the owning page's Verify section.
2. After a UI edit: the `node --check` loop in [ui-screens](./ui-screens.md#verify) and the smoke import in [ui-shell-kit-and-design-system](./ui-shell-kit-and-design-system.md#verify).
3. After a dependency edit: `uv lock --check`. After a shell script edit: `zsh -n <script>`.
4. The whole suite: `uv run pytest -q -rs`. Read the skips.
5. The real thing: the changed screen, or one generation per engine you touched. The suite uses fake engines, so steps 1 to 4 do not show that a model, a download, an update or a screen works. Say which parts you did not run.

There is no CI, linter or type checker in this repository: nothing runs these checks for you, except that `scripts/release.sh` runs the suite.

### Verified commands

Run on 2026-12-25 at 221048e on an Apple Silicon Mac with 256 GB, in an environment that was already synced, one after another. The pytest runs used `uv run --no-sync` with the cache off and with the default external data volume hidden from Python, so they do not cover that volume.

| Command | Result | Duration |
|---|---|---|
| `uv sync --frozen --check` | pass: 106 packages checked, no changes needed | under 1 s |
| `uv lock --check` | pass: lock matches `pyproject.toml` | under 1 s |
| `uv run pytest -q -rs --ignore=tests/test_gil.py` | pass: 1445 passed, 5 skipped (value cases that do not apply) | 131 s |
| `uv run pytest tests/test_edge_lan.py` | pass: 147 passed | 2 s |
| `uv run pytest tests/test_updates.py tests/test_update_safety.py tests/test_installer_edges.py` | pass: 117 passed | 12 s |
| the other narrow pytest commands from the pages' Verify sections (23 runs; not those with `tests/test_gil.py`; a few were run only as part of a larger selection) | pass; where a page gives a count, the count matched | 1 to 53 s each |
| `node --check` on all 17 UI modules, copied to `.mjs` | pass | under 1 s |
| UI smoke import (stubbed Node) | pass: `module graph loaded` | under 1 s |
| `zsh -n` on `release.sh`, `build_dmg.sh`, `build_app.sh`, `dmg/setup.sh` | pass, silent | under 1 s |
| `git archive HEAD` content check from the release page | pass: no tests, marketing or DMG pictures inside | under 1 s |
| `python3 -S -c "import atelier.config"` with a temporary `ATELIER_HOME` | pass: standard library is enough | under 1 s |
| import check: `atelier.server` loads no torch, mlx, mflux, diffusers or transformers | pass: `[]` | under 1 s |
| `uv run python -m atelier.app --server` with a temporary `ATELIER_HOME`, update checks off, port 7930 | pass: page, scripts and eight API routes answered 200; an image job without weights was refused with 409; stopped cleanly | up in about 1 s |

The screens were not opened in a browser or in the native window, and no model was run.

### Commands that exist but were not run

| Command | Why not |
|---|---|
| `uv sync` (writing) | it would change a shared environment; only `--check` was run |
| `uv run pytest tests/test_gil.py` | uses the GPU (about a second of work, no model). Left out only because this check ran beside other work; `scripts/release.sh` runs it on purpose |
| `uv run pytest -q -W error::DeprecationWarning` | repeats the whole suite |
| `uv run atelier` | opens the app window |
| `scripts/release.sh patch` | the dry run publishes nothing, but fetches tags and runs the whole suite, GPU test included |
| `scripts/release.sh ... --publish`, `scripts/publish_snapshot.sh` | publish |
| `scripts/build_app.sh`, `scripts/build_dmg.sh` | write bundles to `dist/`; the DMG build may fetch a build tool with `uvx`, sign, and send the DMG to Apple for notarization |
| `scripts/apply_brand.sh`, `scripts/build_icons.sh`, `scripts/build_marketing.sh` | rewrite tracked pictures; the marketing script is broken ([why](./configuration-brand-and-feature-switches.md#gotchas)) |
| `scripts/engine_probe.py`, `scripts/upscale_check.py`, `scripts/fit_preview.py`, `scripts/mlx_video_*` | load real models on the GPU |

## Pages

| Page | Covers |
|---|---|
| [orientation-and-architecture](./orientation-and-architecture.md) | layers, start-up order, naming, outside consumers, licences |
| [setup-testing-and-verify-loop](./setup-testing-and-verify-loop.md) | environment, throwaway homes, fake engines, writing tests, working in parallel |
| [configuration-brand-and-feature-switches](./configuration-brand-and-feature-switches.md) | settings, hardware tiers, `brand.json`, `features.json` |
| [data-storage-and-migrations](./data-storage-and-migrations.md) | folders, history file, uploads, Trash and undo, renames |
| [http-api-and-lan-security](./http-api-and-lan-security.md) | routes, validation, network sharing, the safety block |
| [job-queue-and-engine-lifecycle](./job-queue-and-engine-lifecycle.md) | states, Cancel, engine threads, unload, restart |
| [memory-guard-and-low-memory-mode](./memory-guard-and-low-memory-mode.md) | what fits, waiting, caps, low-memory plans |
| [model-catalog-and-downloads](./model-catalog-and-downloads.md) | the catalogue, install, update, clean-up |
| [image-engine-and-loras](./image-engine-and-loras.md) | mflux models, strength, edits, previews, LoRAs |
| [image-tools-extend-control-upscale-cutout](./image-tools-extend-control-upscale-cutout.md) | Extend, pose and depth, Upscale, Remove background |
| [video-engine-and-long-video](./video-engine-and-long-video.md) | LTX-2.5, clips, continuity, joining |
| [mlx-video-low-memory-engine](./mlx-video-low-memory-engine.md) | the MLX port of LTX-2.5, prepared files, vendored code |
| [avatars-and-face-swap](./avatars-and-face-swap.md) | avatars, face lock, FaceFusion |
| [mcp-server-and-prompt-helper](./mcp-server-and-prompt-helper.md) | agent tools, Improve prompt, prompts and chips |
| [ui-shell-kit-and-design-system](./ui-shell-kit-and-design-system.md) | `h()`, state, shared components, tokens, keys |
| [ui-screens](./ui-screens.md) | each screen, reuse and retry, result actions |
| [build-release-and-app-updates](./build-release-and-app-updates.md) | launcher, DMG, release, updater, recovery |
| [diagnostics-tools-and-troubleshooting](./diagnostics-tools-and-troubleshooting.md) | logs, Monitor, probes, step-by-step fault finding |
| [gotchas](./gotchas.md) | index by symptom, plus entries no page owns |

## Existing docs

The pages list exact stale statements under Related; the longest list is in [orientation](./orientation-and-architecture.md#related).

| Path | Good for | Stale parts |
|---|---|---|
| `AGENTS.md` | the rules every change follows | data folder path uses the old name; tests take about two minutes, not seconds |
| `README.md` | what users are told; install steps | update controls are under Settings > About, not "Updates"; the MCP tool list is short; the roadmap |
| `CONTRIBUTING.md` | pull request expectations | asks for `ruff`, which is not a dependency; some "first contributions" are done |
| `NOTICE.md`, `LICENSE.md` | licences | none found |
| `docs/ARCHITECTURE.md` | what each file does | "one job at a time"; old settings path; incomplete Settings table; "Use enhanced" button |
| `docs/API.md` | parameter meaning, MCP tools | old `server.json` path; missing routes; `/api/info` shape; the NaN rule |
| `docs/STATUS.md` | hard-won lessons, measured times | header date, test count, folders, "installed app is a launcher", `build_marketing.sh`, roadmap |
| `docs/BACKLOG.md` | requests and why some were declined | rows 2, 7 and 15 are merged |
| `docs/AVATARS.md` | likeness research and measurements | early design sections; see [avatars](./avatars-and-face-swap.md#related) |
| `docs/LONG_VIDEO.md`, `docs/long-video/` | evidence for continuity choices | level-match limit; what a 128 GB Mac does |
| `docs/LOW_MEMORY.md`, `docs/low-memory/` | how plans were measured | plan table lacks newer image models |
| `docs/MLX_VIDEO.md`, `docs/mlx-video/` | lab record of the MLX port | everything before "Step 2 · wiring" is history |
| `docs/MODELS_RESEARCH.md` | model candidates | one engine claim and one licence claim; see [models](./model-catalog-and-downloads.md#related) |
| `docs/TRADEMARK.md` | the name search and the decision not to file | none found |

## Keeping this handbook true

- When you change code that a page covers, update that page in the same commit and refresh its stamp line (commit and date).
- A page that disagrees with the code is a bug: fix it on sight.
- The Map section of each page lists the files it owns. A new file goes into a Map; a new area gets a page with the same headings, a line in "Pages" and a row in the task router.
- A new trap goes into the owning page's Gotchas, and into [gotchas](./gotchas.md) when someone would search for its symptom.
- Mark what you did not check as unverified, and remove the mark once you have.
- This repository is private, but these pages are not: each release publishes the tag's files, `docs/` and `AGENTS.md` included, to the public releases repository ([how](./build-release-and-app-updates.md#two-repositories-private-code-public-releases)). Machine paths, signing details and personal workflows stay out; maintainer-local notes are kept outside this repository.
