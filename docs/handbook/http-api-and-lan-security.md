# HTTP API, validation and network access
> Applies to DeNoir-Studio at 221048e (origin/main), checked 2026-12-25. If the code disagrees with this page, the code wins and the page needs fixing.

## Read this when

- You add, change or remove a route, a job parameter or a response field.
- A phone (or another device) gets 403 or 401, cannot see the Mac, or hangs.
- A bad request answers 500, or a job is queued and fails minutes later.
- The UI's live updates stop, repeat or show a stale job state.
- A script or agent cannot find the running server.
- You touch the access key, sharing, Bonjour, the same-origin check, static files or the safety block.

## How it works

`atelier/server.py` is the whole API: one FastAPI `app`, one `jobs.Queue`, one websocket, four static mounts. The UI, the MCP server (`atelier/mcp_server.py`) and the iPhone app (a separate codebase) all use it.

A request passes these layers, outermost first:

```
client
  -> _revalidate_ui       Cache-Control; sandbox + nosniff on /uploads and /avatars
  -> _same_origin_only    Origin present and != http://<Host>  -> 403   (HTTP only)
  -> LanGuard             client not loopback: sharing on? route in _lan_allowed? key?
  -> route                validate -> 4xx, or act (jobs: _submit -> Queue.submit)
/api/events (websocket): LanGuard, then its own Origin check inside events()
```

- **This Mac** is a client address in `LOOPBACK`: `127.0.0.1`, `::1`, and `testclient` (Starlette's test client). Headers such as `Host` or `X-Forwarded-For` never change that.
- **Sharing** (`share_on_network`, off by default). `network.host()` binds `127.0.0.1` or `0.0.0.0` at start, so turning it on needs a restart. `LanGuard` reads the settings on every request, so turning it off refuses other devices at once.
- **Order of refusal:** sharing off or route not listed gives 403 `not available over the network`; then a missing or wrong key gives 401 `access key required`.
- **The guard runs before routing** and matches the raw method and path as strings. In `_lan_allowed` the `path in (...)` tuples match the whole path exactly (`/api/avatars` does not cover `/api/avatars/`); only the entries in `path.startswith(...)` are prefixes. It refuses any `.` or `..` segment, because the static file handler would resolve them past an allowed prefix.

### Which routes another device may reach

The source of truth is `server._lan_allowed`, mirrored by the `ALLOWED` set in `tests/test_edge_lan.py`. Find the pieces with `grep -nE "def _lan_allowed|class LanGuard|^_PATHS|def _here_only|def _local" atelier/server.py`.

| Method | Reachable from another device (sharing on) |
|---|---|
| GET | `/api/info`, `/api/models`, `/api/system`, `/api/jobs`, `/api/prompts`, `/api/avatars`; **anything** under `/api/jobs/`, `/api/avatars/`, `/outputs/`, `/uploads/`, `/avatars/`, `/assets/samples/`, `/brand/` |
| POST | `/api/jobs`, `/api/avatars`; `/api/jobs/…` ending `/cancel`, `/use`, `/frame`; `/api/avatars/…` ending `/draw`, `/accept`, `/detect`; `/api/samples/…` |
| PUT | `/api/uploads/…` |
| PATCH | anything under `/api/avatars/` |
| DELETE | anything under `/api/avatars/`, anything under `/api/jobs/` |
| websocket | `/api/events` |

Everything else stays on this Mac: settings, restart, updates, Hugging Face sign-in, model install/remove, engine unload, folder open/pick, reveal, save, trash/untrash, favourite, queue order, presets, the prompt helper, the LoRA list, storage, crash notice, avatar `photos`, the upload face check, and the UI itself at `/`. A phone's job may still name a LoRA in `params.loras`.

`GET /api/loras` (this Mac only) returns `{max, scale: [lo, hi], folder, loras: [{name, label, size, base, fits, triggers, error?}]}`. `folder` is an absolute path on this Mac, the answer is not wrapped in `_here_only`, and `folder` is not in `_PATHS`. Recipe: "Let phones reach a route that is Mac-only today".

### The access key

- Setting `access_key` (empty means none: anyone on the network can use the allowed routes).
- Sent as `Authorization: Bearer <key>` (capital B) or `?key=<key>` (for media URLs and the websocket). `?key=` is read only when the `Authorization` header is absent, empty or exactly `Bearer ` with nothing after it; any other value (a wrong key, `Basic …`, `bearer …`) wins, so a right query does not rescue it.
- `LanGuard._key_ok` compares bytes with `hmac.compare_digest`.
- `GET /api/info` is the only route open without it (sharing must still be on). `/brand/brand.json` needs it.
- This Mac never needs it.
- `PUT /api/settings` with `access_key` re-announces Bonjour at once, so `key=yes|no` stays true.

### Request validation

- Read a body with `_body(request)` (bad JSON or not an object is 400) or `Depends(_json)` for a sync route. FastAPI's own 422 for a bad body echoes the input and can itself become a 500 (`_json` docstring).
- Job parameters are checked in `_create_job`, then in `Queue.submit` (`atelier/jobs.py`: kind/model match, `unsupported`, `memory.refusal`, `loras.check`, safety). A `ValueError` from `submit` becomes 400.
- Numbers are in the `_NUMBERS` table (range and whole-number rule; booleans refused; `seed` may be `""` or `-1`). `frames`, `fps`, `scale`, `strength`, `shape`, `control`, `extend` and `avatar(s)` have their own checks.
- **Why 4xx at creation:** an unchecked value fails only after a model has loaded for minutes, and the failed job is already in the history file. A 500 means a client typo reached code that did not expect it.
- Status codes: 400 bad value, 403 switched off in this build (also the LAN guard and the origin check), 404 unknown model/job/avatar, 409 wrong state (not installed, in use, updating), 410 undo of a trash that was emptied, 413 upload over `MAX_UPLOAD` (4 GiB), 501 native dialog outside the app window, 507 no room for a model. The prompt helper also answers 422, 502 and 504.
- There is **no allow-list of parameter names**: unknown keys are stored on the job and reach the engine. Validate every new key you read.
- **Keys starting with `_` are refused** (400 `params: unknown key`). `_refs`, `_sources`, `_target`, `_out`, `_index`, `_position`, `_stage` are set by `atelier/avatars.py` to steer steps inside a job, and several carry file paths. Accepting them from a client would let it name files on the Mac.
- **A client never sends a path.** File params (`image`, `edit_image`, `control_image`, `source`, `target`, `photos`) are upload names. `_upload` resolves the name and requires its parent to be `config.UPLOADS`; `_existing_upload` and `_check_picture` require a readable file before queueing. Uploads get a random stored name; a result or a frame becomes an upload by job id and index (`/use`, `/frame`), an example input by its listed file name (`/api/samples/{name}`).
- Settings are validated in `config.save_settings`. Switches take only JSON booleans (`bool("false")` is true).
- `create_job`, `upload`, and avatar create, detect, patch and add-photos push their work to a thread (`draw_avatar` is `async` and queues its job on the loop). Keep slow work off the event loop, or live updates and every request stall.

### Websocket `/api/events`

1. `{"type": "history", "items": [...]}`: up to 180 monitor snapshots.
2. `{"type": "jobs", "items": [...]}`: every job, taken **after** `queue.listen`.
3. Then `{"type": "job"}` on each change, `{"type": "deleted", "id"}`, and `{"type": "system", ..., "downloading"}` every second.

So a reconnect needs no separate GET. `connect()` in `atelier/ui/js/store.js` treats 10 s of silence as a dead link (sleep or a Wi-Fi change may never fire `onclose`), closes and reconnects; a normal close reconnects after 1 s. `setJobs` replaces the whole list and emits `finished` for jobs that stopped running meanwhile.

### Port, `server.json`, Bonjour

- `network.free_port(chosen or 7860)` takes the first free port of 100. It first probes for a listener, then binds with `SO_REUSEADDR` as uvicorn does, so a quick restart does not drift to 7861. A taken chosen port gives the next one and a log warning. `--server` uses the same rule.
- `app._announce` writes `{"url": "http://127.0.0.1:<port>", "pid": ...}` to `config.APP_DIR / "server.json"` at every start. `APP_DIR` is `$ATELIER_HOME`, else `~/Library/Application Support/<brand name>` (currently `DeNoir Studio`). `docs/API.md` still shows the old `Atelier` folder. The file is not removed at quit, and with two copies sharing a folder the last one wins.
- `network.announce` (only when sharing) runs `dns-sd` for `_atelier._tcp` with TXT `name`, `key`, `url`, inside a shell that ends it when the app's pid dies. `bonjour.pid` cleans up a leftover. Call `network.stop()` before any exec restart.

### Same-origin check

A browser sends `Origin`; scripts and agents do not. A request whose `Origin` differs from `http://<Host>` gets 403, so another website cannot drive the local API. HTTP middleware never sees websockets, so `events()` repeats the check (the stream carries every prompt). Keep both.

### Safety block

`safety.blocked(*texts)` is true when the joined text matches both a minor pattern and a sexual pattern, as typed or after `_plain` (width forms, accents, invisible characters, look-alike letters, spaced-out letters). It applies in **every build**; no `brand/features.json` switch is read. It is word matching: a floor, not a full filter.

Called from:

| Where | Texts |
|---|---|
| `_create_job`, jobs with `params.avatar` / `params.avatars` | prompt + every avatar's name and description together |
| `_create_avatar`, `_patch_avatar`, `draw_avatar` (when the body has a `description`) | name + description as they will be |
| `Queue.submit` (every job) | `prompt`, `description`, `scene_prompts` |
| `prompt_helper.enhance` | the input (400, never sent on) and the answer (422) |

Always pass all texts that will reach a model together. A new text parameter that steers the picture must be added here. `negative_prompt` is not checked (it names what to leave out). FaceFusion keeps its own separate check.

### Headers

- `/uploads/` and `/avatars/` get `Content-Security-Policy: sandbox` and `X-Content-Type-Options: nosniff`: any extension is stored, so an uploaded `.html` or `.svg` must not run as the app.
- Every path **outside** `/outputs/`, `/uploads/`, `/avatars/` gets `Cache-Control: no-cache`, so WebKit revalidates UI files after an update instead of running old ones (cheap 304s).

### No new jobs during update or restart

`_GATE` (a `threading.Lock`) serialises `_submit` with the start of `apply_update` and `restart`. `_refuse_while_updating` (`updates.updating()` or `_restarting`) gives 409. `_create_avatar` calls it first; `_draw` goes through `_submit`. Submit jobs only through `_submit`, never `queue.submit` directly from a route. Update internals: [build-release-and-app-updates](./build-release-and-app-updates.md).

## Map

| Path | Responsibility | Touch it when |
|---|---|---|
| `atelier/server.py` | Route docstring, `_lan_allowed`, `LanGuard`, middleware, validation, all routes, static mounts | any API change |
| `atelier/network.py` | Bind address, `free_port`, Bonjour | port or discovery change |
| `atelier/app.py` | Starts uvicorn, `_announce` writes `server.json`, sets `pick_folder` / `save_dialog` | startup change |
| `atelier/safety.py` | The text block | wording of the block, new bypass |
| `atelier/config.py` | `DEFAULT_SETTINGS`, `save_settings`, `APP_DIR` | new setting ([configuration](./configuration-brand-and-feature-switches.md)) |
| `atelier/jobs.py` | `Queue.submit` checks ([queue](./job-queue-and-engine-lifecycle.md)) | job-level rule |
| `atelier/ui/js/store.js` | `api.*` wrappers, `connect()`, `plainDetail` | UI calls a route or reads a field |
| `atelier/mcp_server.py` | Reads `server.json`, calls REST ([MCP](./mcp-server-and-prompt-helper.md)) | response shape or route it uses changes |
| `docs/API.md` | Public API doc | any route, param or field change |
| `tests/test_api.py`, `tests/test_edge_*.py`, `tests/test_safety.py`, `tests/test_brand.py` | API, LAN, bad input, uploads, settings, safety, feature switches | every change here |

## Invariants

1. **`_lan_allowed` stays narrow.** Never add settings, updates, sign-in, restart or anything that acts on the Mac; keep such routes Mac-only (`AGENTS.md`). Breaks: any device on the Wi-Fi controls the Mac. Check: `uv run pytest tests/test_edge_lan.py`.
2. **A new route under an allowed prefix is exposed automatically.** Any GET or DELETE under `/api/jobs/` or `/api/avatars/`, any PATCH under `/api/avatars/`, any POST under `/api/jobs/` or `/api/avatars/` with an allowed suffix, any PUT under `/api/uploads/`, any POST under `/api/samples/` and any GET under the static prefixes passes the guard. Check (it fails for a passing route that is not in `ALLOWED`): `test_every_route_of_the_server_is_either_listed_as_allowed_or_refused_to_a_phone`.
3. **No client-supplied paths.** Take upload names, job ids and indexes. Breaks: file read or write anywhere on the Mac. Check: `tests/test_edge_uploads.py`.
4. **Client params starting with `_` are refused** (`_create_job`, and `save_preset`). Breaks: same as 3.
5. **Bad input is 4xx and queues nothing.** Check: `tests/test_edge_routes.py` (add your route to its `SWEEP`), `tests/test_edge_settings.py`.
6. **Both origin checks stay** (middleware and `events()`). Check: `test_other_websites_cannot_call_the_api`.
7. **Uploads and avatars are served sandboxed.** Check: `test_an_uploaded_page_is_served_inert`.
8. **Other devices see no Mac paths.** `_here_only` drops keys named `files`, `file`, `home`, `models_dir` (`_PATHS`) for non-loopback HTTP answers, and `/api/prompts` nulls `user_file`. A path field under any other key passes through even when the route is wrapped (`folder` in `/api/loras` would). A new path field must use one of these keys or be added to `_PATHS`, and its route must wrap the answer in `_here_only`. The filter is **not** applied to websocket messages (the `system` snapshots carry `home` and `models_dir`), and `GET /api/jobs` is not wrapped: put nothing private in job or snapshot fields. Check: `test_other_devices_get_no_absolute_paths` (HTTP only).
9. **The safety block gets all texts together, in every build.** Breaks: a prompt split between avatar description and scene passes. Check: `tests/test_safety.py`.
10. **Every job submission passes `_GATE`** via `_submit`. Breaks: a job is accepted, then killed by the restart. Check: `uv run pytest tests/test_update_safety.py`.
11. **New per-job values go into `params`, not new `Job` fields**, so an older copy sharing the history file can still load it.
12. **Do not block the event loop** in an `async` route; use `asyncio.to_thread` or a pool (or make the route a plain `def`, which FastAPI runs in a thread). `/api/system` returns the sampler's snapshot (under 3 s old) instead of starting `ioreg` per request.
13. **Never type the product name in `.py`/`.js`/`.html`/`.css`.** Use `config.DISPLAY_NAME`. Check: `tests/test_brand.py` (scans only `atelier/`).

## Recipes

### Add a route

1. Write it in `atelier/server.py` above the `app.mount(...)` lines (the `/` mount swallows later paths). Validate with `_body` / `_json`; return 4xx on every bad value.
2. Add a line to the module docstring at the top of `server.py`.
3. Decide LAN access. Default is **Mac only**; check the prefix rules (invariant 2) so it is not exposed by accident. Opening it is the owner's decision: add it to `_lan_allowed` with the exact method **and** to `ALLOWED` in `tests/test_edge_lan.py`.
4. If it is reachable and returns paths, wrap the answer in `_here_only` **and** check that every path key is in `_PATHS` (invariant 8).
5. Add a row to `docs/API.md` (and its "From other devices" paragraph if reachable).
6. If the UI calls it, add an `api.*` wrapper in `atelier/ui/js/store.js`.
7. Add tests: behaviour in `tests/test_api.py`; bad bodies in `tests/test_edge_routes.py` (`SWEEP`).
8. If a phone needs it, the iPhone app needs a change too; say so in the PR.

Done when: `uv run pytest tests/test_edge_lan.py tests/test_edge_routes.py tests/test_api.py` passes and the route answers 403 (not listed) or anything but 403/401 (listed, no key) to `TestClient(server.app, client=("192.168.1.20", 50000))` with sharing on (the `sharing` fixture in `tests/test_edge_lan.py`).

### Let phones reach a route that is Mac-only today

The owner's request to open it is the decision; open that one route and nothing next to it. Example: `GET /api/loras`, so a phone can offer LoRAs and their trigger words.

1. Find everything that says or tests that the route is Mac-only: `git grep -nE "api/loras|list_loras|_lan_allowed"` (use your route's path and function name). Expect the route's docstring, the module docstring of `server.py`, `docs/API.md`, and a guard test in the feature's own test file, not only in `tests/test_edge_lan.py`.
2. `_lan_allowed`: add the path to the exact-match GET tuple (`path in (...)`), not to `startswith(...)`. No other method, no `/api/open/...`, no upload route, no new network option.
3. Read what the route returns and remove what names the Mac. For `/api/loras` that is `folder`: take `request: Request` in `list_loras`, return through `_here_only(request, ...)`, and add `"folder"` to `_PATHS`. This Mac still gets it: `atelier/ui/js/views/image.js` (`lib.folder`) shows "Show in Finder" only when it is set. Keep the other fields.
4. `tests/test_edge_lan.py`: add `("GET", "/api/loras")` to `ALLOWED`.
5. The feature's guard test: `test_the_library_and_its_folder_stay_on_this_mac` in `tests/test_loras.py` asserts that the route is refused, so it fails now. Change only that assertion; keep the one that refuses `POST /api/open/loras`. Do not delete the test.
6. Add a test with `TestClient(server.app, client=("192.168.1.20", 50000))`: with sharing on it gets the entries and no path (neither `folder` nor `str(config.HOME)` in the text); with sharing off 403; with `access_key` set and a wrong key 401. Turn sharing on and put it back in `try` / `finally`, as `test_other_devices_get_no_absolute_paths` in `tests/test_api.py` does.
7. Texts: the route's docstring and the `server.py` module docstring (both say "This Mac only"), `docs/API.md` (the route's row and "From other devices"), `docs/ARCHITECTURE.md` (Security: what other devices may do), and this page's table and list above.
8. The phone app is a separate codebase and needs its own change. An older Mac answers 403 for the route, so the phone must read 403 as "not offered by this Mac" and 401 as "wrong or missing key". What the current phone app does with either is not visible here.

Done when: `uv run pytest tests/test_edge_lan.py tests/test_api.py tests/test_loras.py` (your feature's test file last) and then `uv run pytest` pass, and the second-device check in Verify shows the new route answering, without a Mac path, while `/api/settings` still gets 403.

### Add a job parameter

1. In `_create_job` (or a `_check_*` helper) check type, range and allowed job kinds; a number goes in `_NUMBERS` (fractions also in `_FRACTIONS`). Check `isinstance(x, bool)` and non-finite values.
2. If it names a file, accept an upload name only and use `_existing_upload` / `_check_picture` (add the key to that loop).
3. If it is text that reaches a model, add it to the safety calls in `_create_job` and `Queue.submit`.
4. If only the server may set it, `params.pop` it first and stamp it (as `STRENGTH_MARK`).
5. Document it in the `POST /api/jobs` docstring entry and `docs/API.md`; MCP and UI changes as needed.
6. Add bad-value tests to `tests/test_edge_routes.py`.

Done when: `uv run pytest tests/test_edge_routes.py tests/test_safety.py` passes, a bad value answers 400 and `GET /api/jobs` shows no new job.

### Change a response field

1. Grep the field in `atelier/ui/js/`, `atelier/mcp_server.py`, `docs/API.md` and `tests/`. UI reads are not all in `store.js` (`views/enhance.js` calls `fetch` for `/api/prompts/enhance` itself).
2. Treat these as the iPhone app's contract (the app is not in this repository; unverified, from session notes): `video_chips`, `styles`, `presets` and `params.style`; `clip_seconds`, `single_clip_seconds`; `params.camera`, `motion`, `kept_clips`, `long_note`, `face_lock`, `face_lock_note`; stage texts such as `… · step i/n` and `Clip n of m · …`; error sentences, shown word for word; `features` and `key_required` in `/api/info`; `gpu_util` (0-100) in `/api/system`; `?wait=` (max 600 s), `/poster?index=`, `/frame`; 401; the `_atelier._tcp` TXT record.
3. Prefer adding a field over renaming. Keep `face_lock_note` (first note) beside `face_lock_notes`.
4. `state` is the status field and the prompt is `params.prompt`; scripts depend on both.

Done when: the grep shows every reader updated, `uv run pytest` passes, and the PR names the phone impact.

### Change what the safety block matches

1. Edit `_MINOR`, `_SEXUAL` or `_plain` in `atelier/safety.py`. Do not weaken it or gate it behind a switch.
2. Add both a must-block and a must-pass example to `tests/test_safety.py`.

Done when: `uv run pytest tests/test_safety.py` passes.

### Add start or stop work

Add it to `_start_sampler` or `_stop_jobs`, used by `_lifespan`. Do not reintroduce `on_event` (deprecated).

Done when: `uv run pytest tests/test_api.py` passes (`test_quitting_the_server_ends_the_bonjour_announcement` runs start and stop through `with TestClient(app)`) and prints no `on_event` deprecation warning.

## Gotchas

- Symptom: phone gets 403 on a new feature (for example, pictures do not load) -> Cause: path not in `_lan_allowed` -> Fix: the "Add a route" recipe. (code)
- Symptom: discovery works but every request from the phone hangs, `/api/info` too -> Cause: a third-party firewall holding incoming connections to the app's Python -> Fix: allow them there; this is the Mac owner's decision. Maintainer-local notes are kept outside this repository. (unverified, from session 2026-12-03)
- Symptom: phones list a Mac that has quit -> Cause: a `dns-sd -R` process outlived the app -> Fix: keep the watcher shell and call `network.stop()` on every exit path. (code)
- Symptom: documented `curl` example cannot find `server.json` -> Cause: `docs/API.md` names the old `Atelier` folder, which works only where the migration link exists -> Fix: use the brand-named folder. (code)
- Symptom: a traversal test gets 405 instead of 404 (`/api/samples/..%2Fstyle.css`) -> Cause: the encoded slash changes route matching -> Fix: accept 404, 405 or 400, as `test_an_example_input_must_be_one_of_the_listed_files` does. (code)
- Symptom: a useful error shows as "Something went wrong" -> Cause: `friendlyError` (`atelier/ui/js/kit.js`) treats text starting lowercase as technical; many `key: …` texts do -> Fix: start user-facing sentences with a capital (`plainDetail` rewrites only the file fields in `FIELDS`). (code)
- Symptom: `DELETE /api/jobs/{id}` of an unknown job answers 200 -> Cause: `delete_job` only answers 404 when `?index=` is given and the job or index does not exist; `Queue.delete` ignores an unknown id -> Fix: a client must not read 200 as "something was deleted". (code)
- Symptom: after a reconnect a job briefly steps back (done, running, done) -> Cause: events queued between `listen` and the job list are replayed after it -> Fix: none; inferred from the code, not observed. (code)
- Symptom: `/api/jobs/{id}/preview` arrives with `no-cache` although the route sets `no-store` -> Cause: `_revalidate_ui` overwrites the header -> Fix: change the middleware if `no-store` matters. (code)
- Symptom: preview is 404 for a running job -> Cause: none exists yet (includes model load), or the model makes no previews -> Fix: treat 404 as "not yet". (code)
- Symptom: `PUT /api/queue` answers 409 -> Cause: the list is not exactly the waiting jobs -> Fix: reload `GET /api/queue` and retry. (code)
- Symptom: preset save answers 409 -> Cause: the user's `prompts.json` is broken and is never overwritten -> Fix: the user repairs the file; built-in examples still load. (code)
- Symptom: prompt helper requests pile up and stall the app -> Cause: abandoned calls keep running -> Fix: keep them in `_HELPER_POOL` / `_STATUS_POOL`; the UI (`views/enhance.js`) picks its card from the error's `state`, not the status code. (code)
- Symptom: a reused older job redraws with the wrong amount of change -> Cause: before 2026-12-20 `strength` meant how much was kept -> Fix: a job without `params.strength_changes` must be sent as `1 - strength`; only the server sets the marker. (code)
- Symptom: a picture in the wrong shape, or UI size differs from the result -> Cause: the server computes `shape: "original"` (and applies it when a start image comes without a size); the UI has its own copy of `fit` -> Fix: change `engines.fit` and `atelier/ui/js/views/studio.js` together. (code)
- Symptom: a ready avatar has an `error` -> Cause: on a ready avatar it holds a warning; there is no warning field -> Fix: do not treat it as failure. (code)
- Symptom: HEIC upload fails in shape or picture checks -> keep it this way: `upload` converts HEIC to PNG with `sips` on arrival, and `_check_picture` skips HEIC and Face Swap videos. (code)
- Symptom: a long video ends `done` although stopped -> keep it this way: finished clips are joined, with `long_note`, `kept_clips`, `duration`; `params.prompt` stays as typed ([video](./video-engine-and-long-video.md)). (code)
- Deleting differs from trashing: `DELETE` erases files; `/trash` moves them to the macOS Trash with an in-memory undo token. `/save` copies with the brand's short name and never overwrites in a multi-file save ([data](./data-storage-and-migrations.md)). (code)
- Symptom: a NaN or Infinity in a parameter the server does not check is accepted -> Cause: only `_NUMBERS`, `frames` / `fps` and preset `params` are checked, though `docs/API.md` says any `params` value is; the job is stored, and answers containing it cannot be serialised as strict JSON -> Fix: validate every new key you read; never rely on a general filter. (code, not reproduced)
- Symptom: UI edit seems ignored -> Cause: the page is already open -> Fix: reload it once (`no-cache` only makes the next load revalidate). (code)

## Verify

```bash
uv run pytest tests/test_api.py tests/test_edge_lan.py tests/test_edge_routes.py \
  tests/test_edge_uploads.py tests/test_edge_settings.py tests/test_safety.py tests/test_brand.py
```

Expected: all pass, no models needed (fake engine, temporary `ATELIER_HOME`). For update or restart changes add `tests/test_update_safety.py`. Run 2026-12-25 at 221048e: 911 passed, 5 skipped (value cases in `tests/test_edge_routes.py`), 52 s.

These are controlled tests. After a LAN, Bonjour or port change, also check against a running app from a second device: it is discovered, `/api/info` answers, a wrong key gets 401, `/api/settings` gets 403. Turn sharing off again afterwards: the guard refuses other devices at once, but the open port and the Bonjour announcement last until the app restarts, so stop a test server when done. A test server: `ATELIER_HOME=/tmp/atelier-dev uv run python -m atelier.app --server`, then read the port from `/tmp/atelier-dev/server.json`. For the second-device check, turn sharing on in that server's UI (Settings → Network) and start it again: the bind address is read only at start.

## Related

- [Orientation and architecture](./orientation-and-architecture.md), [setup and tests](./setup-testing-and-verify-loop.md), [job queue](./job-queue-and-engine-lifecycle.md), [MCP server and prompt helper](./mcp-server-and-prompt-helper.md), [configuration](./configuration-brand-and-feature-switches.md), [avatars](./avatars-and-face-swap.md), [UI shell](./ui-shell-kit-and-design-system.md).
- `docs/API.md`: parameter semantics. Stale or incomplete: the `server.json` folder; "From other devices" omits `/api/prompts`, `/api/jobs/{id}/preview`, `/poster`, `/use`, `/frame` and `/brand/`; its `/api/info` shape omits `brand` and `features`; its "a NaN or Infinity anywhere in `params`" sentence is wrong (see Gotchas).
- `atelier/server.py` docstring: omits `POST /api/avatars/detect` and `/accept`; opens with "127.0.0.1 only" (true only with sharing off); says `/api/system` is at most 2 s old (code: 3 s).
- `docs/ARCHITECTURE.md`: folder layout, the Security section, the prompt helper.
