# Configuration, brand and feature switches

> Applies to DeNoir-Studio at f521e9c (origin/main), checked 2026-12-25. If the code disagrees with this page, the code wins and the page needs fixing.

## Read this when

- You add, change or remove a setting, a default, or a hardware tier.
- A setting does not stick, shows "Auto" or "Custom" unexpectedly, or only applies after a restart.
- You change the product name, logo, bundle id or repository, or a test says the name is hard-coded.
- You turn a restricted feature on or off, or add one.
- You need to know which environment variables the app reads or sets.
- You are about to edit `atelier/config.py` in any way.
- You want new marketing screenshots or regenerated icons.

## How it works

Three files drive the app's identity and behaviour:

```
atelier/ui/brand/brand.json ----+
atelier/ui/brand/features.json -+--> atelier/config.py --> server, engines, scripts
                                |        ^
                                |        +-- <settings folder>/settings.json (user overrides only)
                                +--> UI fetches both JSON files directly (atelier/ui/js/store.js, boot)
```

`config.py` is imported first by `atelier/__init__.py`, so importing anything from the package runs it. At import it:

1. Reads `brand.json` and `features.json` (once; a change needs a server restart).
2. Moves folders left under a previous brand name, only when `_only_copy_starting()` is true.
3. Sets `APP_DIR` (the settings folder) and creates it. `settings.json`, `server.json` and `running/` live there.
4. Detects the hardware tier (`TIER`).
5. Resolves and creates the models and data folders (see [data-storage-and-migrations](./data-storage-and-migrations.md)).
6. Sets `HF_HUB_CACHE` and `HF_HUB_DISABLE_XET`.

So a bare import outside tests creates real folders. Set `ATELIER_HOME` to a temporary folder for any script or experiment.

### Effective settings

`config.settings()` = `DEFAULT_SETTINGS | TIER["recommended"] | _stored()`.

`settings.json` holds only values the user chose that differ from the automatic value. `save_settings` drops any value equal to `DEFAULT_SETTINGS | TIER["recommended"]`. The reason: an untouched setting keeps following this Mac's tier and the defaults of later releases. A value of `None` in a save returns the key to automatic. `overridden()` lists the keys that differ; the UI shows them as "Custom".

Keys (limits are in `save_settings` and `CHOICES`):

| Group | Keys |
|---|---|
| Storage | `models_dir`, `data_dir` (`""` = automatic) |
| Performance | `keep_models_loaded`, `image_precision` (`bf16`, `8`, `4`), `video_cpu_offload`, `low_memory` (`auto`, `on`, `off`), `face_swap_execution` (`coreml`, `cpu`), `face_swap_model`, `parallel_jobs` (1-3, default 1) |
| App | `theme`, `start_view`, `port` (0 = first free from 7860, else 1024-65535) |
| Network | `share_on_network` (default off), `access_key` (up to 128 printable characters, no spaces) |
| Updates | `check_updates`, `check_model_updates` |
| Prompt helper | `prompt_helper` (default off), `prompt_helper_url` (default `http://127.0.0.1:47831/v1`), `prompt_helper_model` (`""` = first loaded), `prompt_helper_timeout` (1-600 s, default 60) |

`PUT /api/settings` ignores unknown keys. One bad value rejects the whole request with a 400 and stores nothing. Other devices cannot change settings (see [http-api-and-lan-security](./http-api-and-lan-security.md)).

`low_memory` `auto` uses lighter plans only where the full model does not fit; `on` is the way to exercise those plans on a large Mac ([memory-guard-and-low-memory-mode](./memory-guard-and-low-memory-mode.md)).

### Hardware tiers

`_detect_tier()` rounds `sysctl hw.memsize` to whole GiB and takes the first `TIERS` row whose minimum fits. If `sysctl` fails, memory counts as 0 (Base).

| Tier | Memory from | `image_precision` | `keep_models_loaded` | `video_cpu_offload` |
|---|---|---|---|---|
| Ultra | 192 GB | `bf16` | true | false |
| Pro | 96 GB | `bf16` | false | false |
| Plus | 48 GB | `8` | false | true |
| Base | below 48 GB | `4` | false | true |

The tier also carries `gpu_cores`, used for first time estimates (`models.estimate`). `parallel_estimate()` suggests how many jobs fit at once from `ENGINE_PEAK_GB`, after a reserve of 10 % of memory (at least 16 GB). It only disables buttons in Settings; `save_settings` still accepts 1-3, and `parallel_jobs` is not part of the tier.

### Restart-only settings

`RESTART_KEYS` = `models_dir`, `data_dir`, `port`, `share_on_network`. `server.py` keeps `_STARTED_WITH = config.settings()` and returns `restart_pending` (and `restart_needed`) from `_settings_payload()`. `settings.js` shows a banner with **Restart now** under the affected row (`pending()`, `restartNotice()`). The UI reads `restart_pending` only.

- Folder change: files are not moved; the banner says to move them in Finder.
- `access_key` applies at once (`LanGuard` reads settings per request; `put_settings` re-announces Bonjour).
- Turning sharing off blocks other devices at once, because `LanGuard` reads it per request. Turning it on needs the restart, because the bind address is chosen at start (`network.host()`).

### Environment variables

| Variable | Who reads or sets it, and when |
|---|---|
| `ATELIER_HOME` | Read by `config.py` at import. Settings folder and data folder become `<home>`, models `<home>/models`; saved folder settings are ignored and no old folders are moved. Tests set it (`tests/conftest.py`). The launcher written by `scripts/build_app.sh` also puts its launch log there if set. |
| `HF_HUB_CACHE` | Always overwritten by `config.py` with `<models>/hf`, before Hugging Face libraries import. A value set by the user has no effect. |
| `HF_HUB_DISABLE_XET` | `config.py` sets `1` only if unset. Xet transfers hung with no error; plain HTTP times out and can be retried. |
| `ATELIER_RECOVERED` | Internal (`updates.RESTARTED`). `app.py` sets it before restarting itself once after `updates.recover()` restored code; `recover()` pops it, so one start never restarts twice. |
| `ATELIER_SETUP_HOME` | Read by `scripts/dmg/Setup.swift` only: tests install into a throwaway home. |

`LTX2_*` variables belong to the vendored video code: [mlx-video-low-memory-engine](./mlx-video-low-memory-engine.md).

### Brand

`brand.json` holds `name`, `short_name`, `bundle_id`, `previous_names`, `repo`, `releases_repo`, `website`.

| Field | Read by |
|---|---|
| `name` (`config.DISPLAY_NAME`) | folders, window, Dock, messages, API title, Bonjour name, MCP server name, build scripts; UI via `store.js` |
| `short_name` | saved-file prefix, update and download `User-Agent` |
| `bundle_id` | `scripts/build_app.sh`, `scripts/build_dmg.sh` |
| `previous_names` | `config.move_previous_folders`, and the DMG setup app (`PreviousNames` in its Info.plist) |
| `repo` | where the code is developed (private): `updates._repo_from_origin` compares the git `origin` with it. Stands in for `releases_repo` when that is missing |
| `releases_repo` | the public repository with the releases: `updates.REPO` (after a DMG install's `.repo` file and a fork's own `origin`), so also `release.sh` and the `.repo` marker `build_dmg.sh` packs; `publish_snapshot.sh`; Settings "Source code" link |
| `website` | no reader found in `atelier/` or `scripts/` |

`move_previous_folders` handles Application Support and the mounted volume whose name `config.auto_folder` hard-codes. For each previous name it renames the folder to the current name, leaves a symlink at the old path, and rewrites saved `models_dir` / `data_dir` that pointed inside it. A new-name tree with no files in it is removed first; a single file blocks the move.

The old name "Atelier" stays only in internal identifiers: the Python package, `ATELIER_*` variables, the `atelier` and `atelier-mcp` commands, and the Bonjour type `_atelier._tcp` that phones search for.

### Feature switches

`features.json` has four switches, all `true` at this commit. Keys starting with `_` are comments. Its `_about` note says the iPhone build's scripts (not in this repository) read the file too, and a comment in `tests/test_brand.py` says the phone reads `features` from `GET /api/info`. Turn a switch off only for a build that goes to App Store review.

| Switch `false` | Server | Mac UI |
|---|---|---|
| `face_swap` | `POST /api/jobs` with `kind: faceswap` is 403; `faceswap` leaves `CHOICES["start_view"]` | sidebar entry hidden, `#faceswap` redirects to Image (`app.js`), "Use in Face Swap" hidden (`studio.js`, `gallery.js`). The Models screen and the Face swap group in Settings are not gated. |
| `face_lock` | `avatars.py` `_run` silently runs without the lock and records `face_lock: false` (no 403) | lock switch hidden (`studio.js`), lock badge hidden (`views/avatars.js`) |
| `avatar_photos` | `_photos_allowed()` answers 403 for detecting people, creating from photos and adding photos | only "Describe" is offered (`views/avatars.js`) |
| `unfiltered` | no reader in the Mac code; only reported in `/api/info` | none. It matters to the iPhone build. |

The block on sexual content involving minors (`atelier/safety.py`) holds whatever these switches say.

## Map

| Path | Responsibility | Touch it when |
|---|---|---|
| `atelier/config.py` | settings, tiers, folders, env vars, brand and feature loading, `uv()` | any setting, tier, folder or identity logic |
| `atelier/server.py` | `GET/PUT /api/settings`, `_STARTED_WITH`, `/api/info`, feature 403s | payload shape, restart notice, a new gated route |
| `atelier/ui/js/views/settings.js` | Settings screen: `SECTIONS`, `sectionBody`, `LABELS`, `autoKeys` | any visible setting |
| `atelier/ui/js/store.js`, `app.js` | load brand and features, apply theme, start view, hide gated screens | theme, start view, switches |
| `atelier/ui/brand/brand.json`, `features.json` | identity and switches | rename, App Store build |
| `atelier/ui/brand/logo.svg`, `logo-small.svg` | logo masters (small one for 64 px and below) | logo change |
| `scripts/apply_brand.sh` | regenerates everything derived from the brand | after brand edits |
| `scripts/build_icons.sh`, `scripts/render.sh` | app icon set; headless-Chrome HTML/SVG to PNG | icon changes |
| `scripts/dmg/background.html` | DMG window template (`{{NAME}}`) | DMG look |
| `scripts/build_marketing.sh`, `marketing/banner.html` | screenshots and banners (script broken, see Gotchas) | marketing pictures |
| `tests/test_brand.py`, `tests/test_edge_settings.py` | brand rules, switch gates, settings validation | every change here |
| `docs/TRADEMARK.md` | name clearance record | before any naming decision |

## Invariants

1. **`config.py` imports with the standard library alone.** `app.py` calls `updates.recover()` before importing uvicorn, and importing `updates` already runs `config`. A third-party import at the top of `config.py` crashes the start and blocks recovery from a half-finished update. Import third-party packages inside functions (as `other_copies` does with `psutil`, and `save_settings` with `prompt_helper`). Anything reached at import time must survive their absence (`_only_copy_starting` catches it). Check: `ATELIER_HOME=$(mktemp -d) python3 -S -c "import atelier.config"` from the repository root (Python 3.11 or later).
2. **The product name is never typed in code.** `tests/test_brand.py::test_no_file_hard_codes_the_brand_name` scans `.py`, `.js`, `.html`, `.css` under `atelier/`, comments included, for the full name from `brand.json`. Use `config.DISPLAY_NAME`, or `brandName()` / `state.brand` in the UI. Do not use the old name in anything new that users or Apple see (`AGENTS.md`).
3. **A rename appends the old name to `previous_names`, keeping earlier ones.** Without it, models and results look lost (new empty folders). Check: `tests/test_brand.py::test_folders_follow_the_brand_and_old_ones_move_once`.
4. **Keep the symlinks the move leaves behind.** Another copy, agent tools, an installed DMG app (its folder name is its own `CFBundleName`) and absolute paths inside a `.venv` use them.
5. **Only overrides are stored.** Do not write the whole `settings()` dict to disk; that freezes tier picks. Check: `tests/test_api.py::test_tier_defaults_follow_hardware_and_only_overrides_are_stored`.
6. **Boolean settings accept only JSON `true` / `false`** (`bool("false")` is `True`). Keep the type check in `save_settings`. Check: `tests/test_edge_settings.py`.
7. **Every new key has validation.** Only booleans and `CHOICES` keys are checked for free. A new number or text key without its own `elif` accepts the wrong type. `CHOICES` values must be strings: the error message joins them, and a `TypeError` is not turned into a 400.
8. **Name a key `*_dir` only if it is a folder path.** `save_settings` treats that suffix as a path and creates the folder.
9. **Write all four keys in `features.json`.** A missing `avatar_photos` counts as on (`server._photos_allowed`), but a missing `face_swap` or `face_lock` counts as off in the Python job checks while the UI (and, for `face_swap`, `CHOICES["start_view"]`) treats it as on.
10. **A new restricted feature gets its own switch, a server check and a UI check.** Hiding it in the UI alone leaves the API open. Add a gate test in `tests/test_brand.py`.
11. **Sharing stays off by default** (`share_on_network: False`). Without an access key anyone on the Wi-Fi can use the allowed routes; that the key is optional is a deliberate choice. After a phone test, turn sharing off again.
12. **Find uv with `config.uv()`, not a bare `"uv"`.** Apps started from Finder get a minimal `PATH`; `uv()` also looks in the settings folder and the usual install locations.

## Recipes

### Add a setting

1. `atelier/config.py`: add the key and default to `DEFAULT_SETTINGS`.
2. If it is a pick-list, add it to `CHOICES` (strings only). If it is read only at start, add it to `RESTART_KEYS`.
3. In `save_settings`, add an `elif key == ...` branch for any number or free text (use `_whole` for integers). Error texts are shown in the UI as written.
4. If the best value depends on the Mac, add the key to the recommended dict of **every** row in `TIERS`.
5. Read it at the point of use: `config.settings()[key]` in Python, `setting("<key>")` from `atelier/ui/js/store.js` in the UI. Store new preferences here, not in browser storage (that is per port, and the port can change). Some Gallery and Models view state still uses `localStorage`; do not copy that for a setting.
6. `atelier/ui/js/views/settings.js`: add the control in the right `sectionBody` case (`toggle`, `segmented`, `select`, or `tuned` for a tier key or one with an Auto tag). Give a custom control a `data-fk` equal to the key so focus and the "Saved" tick work. Add value labels to `LABELS`. A key with an Auto tag that is not in `tier.recommended` goes into `autoKeys()`.
7. Restart key: add `pending("<key>") && restartNotice(...)` under its row; nothing adds the banner by itself.
8. Docs: the Settings table in `docs/ARCHITECTURE.md`; `docs/API.md` if clients see it.
9. Tests: add bad values to `BAD` and edge values to `GOOD` in `tests/test_edge_settings.py`.

Done when: `uv run pytest tests/test_brand.py tests/test_edge_settings.py` passes, and on a dev server (`ATELIER_HOME=<temp> uv run python -m atelier.app --server`, address in `<temp>/server.json`) the control saves, shows "Saved", survives a reload, and `<temp>/settings.json` holds the key only when it differs from automatic.

### Remove or rename a setting

1. Remove it from `DEFAULT_SETTINGS`, `CHOICES`, `RESTART_KEYS`, `TIERS`, `save_settings`, `settings.js`, the docs and the tests.
2. Run `git grep -n '<key>'`, including `scripts/`.
3. `_stored()` ignores unknown keys and the next save drops them. A rename therefore loses the user's choice unless you copy the old value across in `_stored()`.

Done when: `git grep -n '<old key>'` finds no reader (except a migration in `_stored()`) and `uv run pytest tests/test_edge_settings.py tests/test_api.py` passes.

### Change tiers or recommendations

1. Edit `TIERS` (highest minimum first; the last row must stay at 0).
2. Update `ENGINE_PEAK_GB` only from a measurement.

Done when: `uv run pytest` passes and `GET /api/settings` on a dev server shows the expected `tier.name` and `tier.recommended` (only this Mac's tier can be seen this way).

### Change the name, logo or bundle id

1. Get the repository owner's decision first, for both a name and a visual direction. Read `docs/TRADEMARK.md`; do not describe the app with "denoise" or noise reduction.
2. Edit `atelier/ui/brand/brand.json`. For a rename, append the old name to `previous_names`. Edit `logo.svg` and `logo-small.svg` for a logo change.
3. Edit by hand what the scripts do not cover. Find it with `git grep -n '<old name>'`: at least `marketing/banner.html` (types the name), `README.md`, other docs, the `logo.svg` comment, and `Install DeNoir Studio.command` (text and file name).
4. Run `uv sync`, then `ATELIER_HOME=$(mktemp -d) scripts/apply_brand.sh`. It needs Google Chrome at `/Applications/Google Chrome.app`, `.venv/bin/python`, and macOS `sips`, `iconutil`, `tiffutil`. `ATELIER_HOME` keeps it from creating folders under the new name.
5. Commit what changed:
   - `atelier/ui/brand/logo.png` (Dock)
   - `marketing/icon-1024.png`, `icon-16.png`, `icon-32.png`, `icon-64.png`
   - `scripts/dmg/background.png`, `background@2x.png`, `background.tiff`
   `build/AppIcon.icns` and the other files under `build/` are regenerated but ignored by git.
6. Rebuild the launcher with `ATELIER_HOME=$(mktemp -d) scripts/build_app.sh --install` (the variable only affects the build, not the launcher; quote paths if the name has a space).
7. After a rename, quit every copy, then start through the launcher or `python -m atelier.app` so the folders move (see Gotchas).

`scripts/build_icons.sh --from-png` rebuilds only `build/AppIcon.icns` from the committed PNGs, without Chrome; it does not apply a logo change.

A new bundle id makes macOS ask again for permissions such as local network and removable volumes (unverified, from session 2026-12-04).

Done when: `uv run pytest tests/test_brand.py tests/test_first_launch.py` passes, the window, Dock and `GET /api/info` show the new brand, and after a rename your earlier results and installed models are still listed.

### Turn a feature switch off for a review build

1. Set it to `false` in `features.json`; keep the other three keys.
2. Restart the server and reload the UI.

Done when: the switch's row in the table above matches what you see, and `GET /api/info` reports it as `false`. With the file back to all `true`, `uv run pytest tests/test_brand.py` passes. That test asserts `avatar_photos` is `True` (and other tests may expect a feature to be on), so do not commit a switched-off value to the shared branch.

### Refresh marketing pictures (script needs repair first)

1. In `scripts/build_marketing.sh`, replace the `before=...` line, the `monitor_layout` loop and the restoring `curl` with one `shoot monitor ...` call, and update the two monitor images referenced by `README.md`.
2. Start your own instance with `ATELIER_HOME=<temp> uv run python -m atelier.app --server` and take its address from `<temp>/server.json`. Set the `API=` line in `scripts/build_marketing.sh` to it.
3. Fill that home with content fit to publish. Screenshots without model weights need capture tooling that is not in this repository (unverified, from session 2026-12-06); maintainer-local notes are kept outside this repository.
4. Run the script, then look at every PNG at full size before committing.

Done when: `git status` shows only the intended `marketing/` files and none contains private content.

## Gotchas

- Symptom: `build_marketing.sh` stops with `KeyError: 'monitor_layout'` after six screenshots, with no banners -> Cause: the setting was removed with the Graphs/Dashboard switch; `set -e` ends the script at `before=$(...)` -> Fix: see the recipe above. (code)
- Symptom: marketing screenshots show real private results -> Cause: the script uses `http://127.0.0.1:7860`, which is whatever listens there, normally the installed app, while a second dev server takes 7861. It overwrites `marketing/screen-*.png` with what that instance shows -> Fix: point it at your own instance. (code)
- Symptom: after a rename, models and results are gone although `previous_names` is right -> Cause: the move runs only when `-m atelier.app` is in `sys.orig_argv`, no other copy runs and `ATELIER_HOME` is unset. `uv run atelier` does not match, and can write files into the new-name folder, which then blocks the move -> Fix: start the first time with the launcher or `uv run python -m atelier.app`; if already blocked, merge the folders by hand without deleting either. (code, from reading; not run)
- Symptom: the app will not start after a hand edit of `settings.json` (`AttributeError ... 'items'`) -> Cause: `_stored()` catches bad JSON but not valid JSON that is not an object -> Fix: make it an object or remove the file. (code)
- Symptom: an impossible value such as an unknown theme is in effect -> Cause: stored values are validated on save only, not on read -> Fix: change settings through the API or UI. (code)
- Symptom: all choices are gone after one save -> Cause: unreadable JSON is treated as empty, and the next save overwrites it -> Fix: repair the file before saving anything. (code)
- Symptom: history and models look empty, Settings shows a storage warning -> Cause: a chosen folder could not be created at start, so both fall back to the settings folder for that run -> Fix: reconnect the drive and restart. (code)
- Symptom: face swap runs on the CPU although "Neural Engine" is selected -> Cause: with "Sharpen face detail" on, `engines/facefusion.py` picks `cpu` (Core ML is faster for the swap alone, the enhancer is not) -> Fix: none needed; the Settings text says so. (code)
- Symptom: Settings appears late or blank -> Cause: a page waiting on the network -> Fix: keep the pattern in `settingsView`: render at once, let the Hugging Face and storage cards fill in later. (code)
- Symptom: a restart setting saved but no banner -> Cause: the key is missing from `RESTART_KEYS`, or its row has no `restartNotice` -> Fix: add both. (code)
- Symptom: a low-memory default misbehaves on a small Mac -> Cause: 8-bit and 4-bit images and `video_cpu_offload` were never run on a real 16, 24 or 48 GB Mac -> Fix: treat those tiers as untested. (unverified, from session 2026-12-07)
- Symptom: the old product name appears in a user's results or in a bundled picture -> Cause: text painted inside images or written in example prompts, which text search misses -> Fix: never put a product name in `atelier/prompts.json` or a picture prompt; look at shipped pictures at full size. (unverified, from session 2026-12-06)
- Symptom: black corners where the icon is reused on iOS or a store page -> Cause: the Mac and marketing icon has transparent corners -> Fix: render a full-bleed opaque version from `logo.svg`. (code for the transparent margin; the iOS symptom is unverified, from session 2026-12-03)
- Symptom: a UI branding idea gets reverted -> Cause: a logo before each screen title was rejected; only the sidebar logo grew -> Fix: ask the owner before a new visual direction. (unverified, from session 2026-12-03)
- keep it this way: folder names follow `brand.json`, not the Python package name (package-named folders made two builds share outputs, history and settings). (code for the rule; the incident is unverified, from session 2026-12-03)

## Verify

```bash
uv run pytest tests/test_brand.py tests/test_edge_settings.py -q   # 116 tests at 221048e
uv run pytest tests/test_api.py tests/test_first_launch.py -q      # settings payload, tiers, /api/info
uv run pytest tests/test_update_safety.py -q                       # after touching config.py imports
ATELIER_HOME=$(mktemp -d) python3 -S -c "import atelier.config"    # silent exit
git status --short                                                 # after apply_brand.sh: only the files listed in the recipe
```

All tests should pass. The gate tests in `tests/test_brand.py` monkeypatch `config.FEATURES`, so they do not exercise the UI, which reads the JSON file itself: check the UI in a browser ([setup-testing-and-verify-loop](./setup-testing-and-verify-loop.md)).

`tests/test_feature_gates.py` is about per-model `features` (`Model.features`), not `features.json`.

## Related

- [data-storage-and-migrations](./data-storage-and-migrations.md): what the folders hold.
- [build-release-and-app-updates](./build-release-and-app-updates.md): app bundle, DMG, releases, update recovery.
- [http-api-and-lan-security](./http-api-and-lan-security.md), [avatars-and-face-swap](./avatars-and-face-swap.md), [memory-guard-and-low-memory-mode](./memory-guard-and-low-memory-mode.md), [ui-screens](./ui-screens.md).
- [`docs/ARCHITECTURE.md`](../ARCHITECTURE.md): partly stale here. It gives the settings path under the old name, and its Settings table lacks `low_memory`, `check_updates`, `check_model_updates` and the prompt helper keys.
- [`AGENTS.md`](../../AGENTS.md): naming rules are current; its "Run" section still names the data folders after the old name.
- [`docs/API.md`](../API.md): stale in two places. It gives the `server.json` path under the old name, and lists `/api/info` without `brand` and `features`.
- [`docs/STATUS.md`](../STATUS.md): lists `build_marketing.sh` as a working step; it is not.
- [`docs/TRADEMARK.md`](../TRADEMARK.md): name search; the recorded decision is not to file.
