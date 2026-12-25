# Diagnostics, probe tools and troubleshooting

> Applies to DeNoir-Studio at 221048e (origin/main), checked 2026-12-25. If the code disagrees with this page, the code wins and the page needs fixing.

## Read this when

- The app quit, froze, did not start, or shows a blank window.
- A job waits for memory, runs out of memory, or never finishes.
- You are changing `crashlog.py`, `monitor.py`, the Monitor screen or a log line.
- You need a model's seconds and peak GB.
- A download stalls, a model is reported missing, or an app update fails.
- The iPhone app or an agent (MCP, REST) cannot reach the Mac app.

## How it works

**Logs.** `crashlog.start()` is the first call in `app.main()`, before `server` is imported. `<data>/logs/` is `config.LOGS`; open it with Settings → About → Logs, Monitor → Show log, or the crash note.

| File | Written by | Holds | Kept |
|---|---|---|---|
| `app-YYYY-MM-DD.log` | the `atelier` logger (`crashlog.log`) | starts, stops, jobs, memory every 5 s while a job runs, uncaught Python errors | 14 days (`KEEP_DAYS`, pruned at start) |
| `crash.log` | `faulthandler` | every thread's stack on a hard death (segfault, Metal or MLX abort) | appended, never pruned |
| `running.json` | `_save_marker` | pid, start time, version, running jobs, last memory line | exists only while the app runs |
| `last-crash.json` | `start`, `mark_recorded`, `dismiss` | the previous crash, with `recorded` and `dismissed` flags | until the next crash overwrites it |
| `job-<id>.log` | `Queue._worker` | traceback of a failed job | never pruned |
| `facefusion-<id>.log`, `face-embed.log` | `engines/facefusion.py`, `avatars.py` | the subprocess output | never pruned |
| `update.log` | `updates._log` | the last update or recovery error (overwritten) | one file |

Outside the data folder: `~/Library/Logs/<App> launch.log` holds the stdout and stderr of an installed app (written by `scripts/build_app.sh`'s launcher or `scripts/dmg/Setup.swift`; the source launcher writes it under `$ATELIER_HOME` when that is set). `~/Library/Logs/<App> setup.log` is the DMG first-launch setup.

- The date in the log name is taken once, at start. An app left running keeps writing to the start day's file.
- What logs do not hold: the lines the app writes through `crashlog` carry job id, kind, model, size, Fast, state, time and error text, **no prompts and no pictures**. Nothing in the code sends a log anywhere.
- The limit of that promise: `job-<id>.log`, `update.log`, the FaceFusion logs, the launch log, error texts and the tracebacks in the app log (failed jobs, uncaught errors) are raw library or subprocess output, which nothing filters. Read one before you share it. Prompts are stored in the job history (`<data>/jobs.jsonl`), which is not a log.

**Crash detection.**

```
start: running.json present?
  no  -> load last-crash.json if any (banner stays until dismissed)
  yes -> is its pid still that process? wait up to 8 s (a restart overlaps)
           still alive -> another copy: _shared = True, leave its marker alone
           gone        -> the last run crashed: save as last-crash.json
Queue() -> _record_lost_jobs(): lost jobs become history entries; mark_recorded()
UI      -> GET /api/crash -> banner (app.js crashNotice) -> POST /api/crash/dismiss
```

A clean end removes the marker through `crashlog.stop()`: `atexit`, the SIGTERM handler `_on_term`, the window's `closing` event (`app.py`), and the in-app restart (`server._restart_soon`, before `os.execv`). The banner reads "<App> quit unexpectedly last time while making ...", with Show log and Dismiss. It hides while a lost job's own error card is on screen (`crashShown`). A lost job ends `cancelled` if it had saved outputs, else `error`, with "stopped unexpectedly while running this job".

**Monitor.** `server._sample_forever` calls `monitor.snapshot()` once a second on a worker thread, keeps 180 samples (3 min) and pushes each over `/api/events`. `GET /api/system` returns the last sample when it is under 3 s old.

| Figure | Meaning |
|---|---|
| `ram_used` / `ram_total` | total minus `psutil` available, so reclaimable cache does not count as used |
| `app_rss` | RSS of the app and its child processes. It misses GPU buffers, so it is not the footprint |
| `gpu_mem_used` | the larger of `ioreg`'s IOAccelerator counter (which misses MLX buffers) and `engines.held()` |
| `gpu_limit` | `iogpu.wired_limit_mb` if set, else 75 % of RAM; read once at import |
| `gpu_util` | IOAccelerator "Device Utilization %" |
| `memory.app` | max(RSS, engine-held GPU bytes), capped at used |
| `memory.system` | wired memory minus the engines' GPU bytes (the UI calls it "macOS and cache") |
| `memory.other` / `.free` | the rest of used / total minus used |

In the UI's memory bar, each engine with a figure gets its own segment, and the app's row ("window and server") is `memory.app` minus those. Two MLX engines report the same process-wide counter (active plus cache), so it counts once (`engines.held`, `loadedEngines` in `monitor.js`, shown as "shared").

**Why no torch counters.** torch's MPS counters wait for the engine's queued GPU work, so a call from the sampler stalls the Monitor. Engines store their figure in `engines.MEMORY` on their own thread after a load or job; `engines.loaded()` reads only that cache and never imports a framework. MLX's counters are read directly.

**Probe.** `scripts/engine_probe.py` runs jobs on the real engine and GPU in one child process, outside the queue and history. The parent samples the child's physical footprint (`memory._footprint`, what Activity Monitor shows) twice a second and kills it when available memory drops under the floor (30 % of RAM). It refuses to start unless floor + 10 % is available.

## Map

| Path | Responsibility | Touch it when |
|---|---|---|
| `atelier/crashlog.py` | log setup, crash marker, job lines | changing logs, crash detection, privacy |
| `atelier/monitor.py` | `snapshot`, `memory_split`, GPU and disk readings | changing a Monitor figure |
| `atelier/ui/js/views/monitor.js` | running job, graphs, memory bar with Unload, jobs table, memory-wait card | changing what the Monitor shows |
| `scripts/engine_probe.py` | measured engine runs under a watchdog | measuring a model |
| `atelier/server.py` | `/api/crash`, `/api/system`, sampler, `/api/open/{what}`, `/api/engines/{name}/unload`, `LanGuard` | changing those routes |
| `atelier/jobs.py` | `_wait_for_memory`, out-of-memory retry, lost jobs, `job-<id>.log` | job outcome or wait text |
| `atelier/engines/__init__.py` | `MEMORY`, `loaded`, `held`, `unload`, `read_ahead` | adding an engine |
| `atelier/ui/js/app.js` | `crashNotice`, `crashShown` | the crash banner |
| `tests/test_crashlog.py`, `tests/test_monitor.py` | crash marker, privacy, memory split, Unload | always with the above |

## Invariants

1. **Never log prompts or pictures through `crashlog.log`.** It breaks the promise Settings → About makes. Log ids, model, size and state. Check: `tests/test_crashlog.py::test_crash_during_a_job_is_reported_and_recorded` (asserts "secret" is absent from `last-crash.json`) and read each new `crashlog.log` call.
2. **Every new way of ending or replacing the process calls `crashlog.stop()`.** Otherwise the next start reports a crash. Call `network.stop()` too before an exec restart. Check: `grep -rn "crashlog.stop\|os.execv" atelier`. (The `execv` at the top of `app.py` runs before `crashlog.start`, so it needs none.)
3. **Write `running.json` only through `_save_marker` (it holds `_marker_lock`).** Unlocked, the `memory-log` thread and job workers race on the temp file and a worker dies. Check: `test_the_marker_survives_parallel_saves`.
4. **A second copy on the same data folder leaves the first one's marker and jobs alone** (`crashlog.shared()`). Check: `test_second_copy_on_the_same_folder_is_not_a_crash`.
5. **Never call torch memory counters from the Monitor or a route.** Cache the value in `engines.MEMORY` on the engine thread. Check: `grep -n "torch\." atelier/monitor.py` returns nothing.
6. **Keep the event loop and the GIL free.** `monitor.snapshot` runs through `asyncio.to_thread`; empty torch caches with `memory.empty_torch_cache` / `free_torch_modules`, not `torch.mps.empty_cache()` alone. Check: `tests/test_gil.py`.
7. **Nothing in `snapshot()` may raise.** `_sample_forever` has no `try`, so one exception ends the sampler and the Monitor and sidebar freeze. Catch vanished processes and unplugged drives as `_rss` and `_disk_usage` do.
8. **Never run a large GPU job without a memory watchdog, and run one model process at a time.** An uncapped job can take the whole Mac down (`docs/STATUS.md` lesson 1). Use `engine_probe.py`; keep it this way: the in-process GPU engines (`mlx_image`, `mlx_upscale`, `ltx_video`, `birefnet`) call `cap_mlx` / `cap_torch`. FaceFusion runs as a subprocess with no such cap.
9. **A watchdog or script stops only the process it started.** Do not `pkill -f` the app: other copies match. Check the command line and `ATELIER_HOME` of a pid (`ps eww -p <pid>`) before killing it.
10. **In `mcp_server.py`, raise only `ToolError`.** Any other exception reaches the agent as "Error executing tool" without the reason.
11. **Scripts import `atelier` before `huggingface_hub`, mflux or diffusers.** `atelier.config` sets `HF_HUB_CACHE` on import; the other order downloads into the default Hugging Face cache.
12. **Tests and experiments never use the real data or models folder.** `tests/conftest.py` sets a temporary `ATELIER_HOME`; scripts must set their own.

## Recipes

### Measure a model's time and peak

1. Close other GPU work (another probe, a local LLM server, ComfyUI), and quit the app or unload its engines (Monitor -> Unload): it keeps models loaded between jobs by default. Another GPU process slows the steps and trips the watchdog. With the default floor you need at least 40 % of RAM available to start, and at least the expected peak plus 30 % of RAM so the run is not killed.
2. Install the model in the app first. The probe reads the app's own models folder. The first argument is the model's `id` in `atelier/models.py`; `image` and `scale` jobs read their picture by file name from the uploads folder (or `--uploads DIR`).
3. Run from the repo root, small sizes first:
   ```bash
   uv run python scripts/engine_probe.py z-image '{"prompt": "a red fox", "width": 1024, "height": 1024}' '{"prompt": "a red fox", "width": 1024, "height": 1024}'
   ```
   The first job includes the load; the second is warm. Options: `--out DIR` (default `<data>/probes/<date>`), `--uploads DIR` for start images, `--settings '{"image_precision": "8"}'` (this run only), `--floor 0.3`.
4. Read `JOB n done <seconds>` and `PEAK so far <GB> footprint; lowest available <GB>`. The peak is per job and includes the already loaded model. Sampling twice a second can miss a very short spike.
5. Look at the output pictures before you list a low-memory plan.
6. If a large video model trips 30 % on a busy Mac, free memory first. Lower `--floor` only with nothing else running (a 15 % floor with about 100 GB free has worked for LTX; unverified, from session 2026-12-24).
7. SeedVR2 loads weights late: measure with a complete upscale job, not a model construction (unverified, from session 2026-12-04).
8. A large Mac keeps weight files cached, so a slow drive is invisible in the timing. Estimate: measured time plus bytes read times the difference in drive speed (unverified, from session 2026-12-06).

To judge whether a figure is slow, compare with the times and footprints in `docs/STATUS.md` (measured on one large Mac; do not expect them elsewhere).

Done when: every job printed `JOB n done` and a `PEAK` line, and the last line is `exit 0`. `KILLED by the watchdog` means no valid figure.

The probe skips the queue (no safety check, memory wait or idle unload); the engine's own GPU cap still applies. It watches only its child: a face-swap probe under-counts FaceFusion's subprocess, and a watchdog kill may leave it running.

### A job waits for memory, runs out, or never finishes

1. Read the Monitor card. "Waiting for memory · N GB needed, M GB free" comes from `memory.shortfall` and names other copies of the app and heavy swap. The queue first unloads idle engines; the wait ends in an error after `MEMORY_WAIT` (600 s).
2. Free memory: Monitor → Unload an idle engine, quit other copies and other model servers. Unload answers 409 while that engine runs a job.
3. Ran out of memory: if there is an idle engine to unload, the queue unloads it and retries once (`_engine_run`); otherwise the job fails at once. If it still fails, open `job-<id>.log` and use a smaller size, a shorter clip, or Settings → Low-memory mode.
4. Stays queued: check for a running job on the same engine, the `parallel_jobs` limit, and whether all jobs stay queued with no error (a worker thread died: search the app log for "uncaught error in thread job-worker").
5. Stays running: the last `running <id>; app ... GB` line shows the process is alive; the stage text shows the step. "Loading model · N of M GB" is a slow drive. Cancel acts at the next progress callback. To see where a process is blocked: `sample <pid> 1 -file out.txt`.

Done when: the job log line reads `job <id> done`, or you have the exact error from `job-<id>.log`.

Memory rules (caps, reserve, plans) are in [memory-guard-and-low-memory-mode](./memory-guard-and-low-memory-mode.md); the queue is in [job-queue-and-engine-lifecycle](./job-queue-and-engine-lifecycle.md).

### The app does not start, or the window stays blank

1. Read today's `app-*.log` first. `crashlog.start` replaces `sys.excepthook`, so a Python traceback after it goes there, not to the terminal. If today's log has no `start` line, look for "another copy (pid N) is running on this data folder" (a second copy logs that instead). If neither is there, it died earlier: read `<App> launch.log` (DMG setup: `<App> setup.log`).
2. No window and no port for minutes: macOS may be waiting on a removable-volume or other permission prompt. Click Allow on the Mac's screen. `sample <pid> 1` shows it blocked opening the drive. Expect new prompts after a bundle id change. (The prompt behaviour is unverified, from sessions 2026-12-04 and 2026-12-05.)
3. "server did not start": the server did not answer in 10 s (`app._serve`). Look for "uncaught error in thread server".
4. "Another copy of <App> is updating": wait, then open again (`updates.recover`).
5. Port: the app takes the first free port counting up from 7860, or from the configured port. The one in use is in `server.json` in the settings folder. See who listens: `lsof -iTCP:7860 -sTCP:LISTEN`.
6. Blank window: quit the app, run `uv run python -m atelier.app --server` and open the printed address in a browser with its developer tools. Without `ATELIER_HOME` it uses the real data folder; to leave that alone, use the isolated copy below. Route errors appear on that terminal (installed app: the launch log), not in the app log.
7. `--server` is the only flag. Any other (`--help` too) opens the window.

Done when: `curl -s <url>/api/info` returns JSON and the app, opened normally, shows a screen.

### Run an isolated copy to reproduce a problem

1. `export ATELIER_HOME=$(mktemp -d)`; write `{"port": 7931}` to `$ATELIER_HOME/settings.json`.
2. If you need real models, put links or APFS clones of installed ones in `$ATELIER_HOME/models`. **Never install or remove a model there**: links lead to the real files.
3. Do not test against the running app's port or through its MCP tools. Run `uv run python -m atelier.app --server`, as a proper background job (a `(cmd &)` child of a short-lived shell dies with it).
4. In test scripts use absolute paths, check the job was created, and set a deadline. `kill -STOP` / `-CONT` on your server simulates a network drop.
5. Stop your own process, remove the links, then the folder.

Done when: the isolated server answers on your port and the real app's `server.json` is unchanged.

### A download stalls, or an installed model is reported missing

1. Stall: each file gets `RETRIES` (4) tries; plain HTTP is forced (`HF_HUB_DISABLE_XET`) because Xet could hang for good. A retry or Resume restarts the unfinished file from zero; finished files stay. `_drop_partials` removes stray `*.incomplete` files.
2. `gated`: request access on the model page and sign in under Settings → Network (group "Hugging Face"; the error text names only the group). Other errors show on the Models row.
3. Missing: check Settings → Storage. A configured folder that cannot be created falls back to the internal folder with a warning (`config.STORAGE_WARNING`). With automatic folders, a drive that is not mounted at start changes where `auto_folder` points, without that warning.
4. Installed means the marker `<models>/<id>.installed` (FaceFusion has its own state file). Engines find the snapshot through `refs/main`; `models.heal_ref` writes it from the marker's revision when the snapshot exists.

Done when: `GET /api/models` shows the model `installed` and a small job runs. Details: [model-catalog-and-downloads](./model-catalog-and-downloads.md).

### An app update fails

1. Read the message in Settings (`updates._words`), then `update.log`.
2. A checkout with local changes is refused (`updates._blocked`): commit or stash them. A checkout with commits the release does not contain fails at `git merge --ff-only`: update it with git.
3. "An earlier update was cut off": quit and reopen; `updates.recover()` restores the old code and runs `uv sync`. Leave the `.<app folder>-update` directory alone, `journal.json` in it is the way back. If it could not undo, install the latest release over it.
4. A DMG with the same version number as the installed one keeps the installed code (`Setup.swift`): see the Gotchas.

Done when: the app starts, Settings shows the expected version, and `.<app folder>-update` is gone. Details: [build-release-and-app-updates](./build-release-and-app-updates.md).

### The iPhone or an agent cannot reach the app

1. Sharing is off by default (server listens on 127.0.0.1). Turn on Settings → Network and restart.
2. 403 "not available over the network": the route is not in `_lan_allowed` (or sharing was just turned off). 401: wrong or missing access key (`/api/info` needs none, so it answers even when the key is wrong). 403 "cross-origin": a browser page with a foreign `Origin`.
3. From the Mac, `curl` `/api/info` on its own LAN address. A hang means a firewall holds incoming connections to the app's Python; the Mac's owner decides whether to allow it.
4. Discovery: `dns-sd -B _atelier._tcp`. A Mac listed after quitting is a stray `dns-sd -R` process.
5. Agents: `atelier-mcp` reads `server.json` from the settings folder. Every copy that shares the folder overwrites it at start, so the last one started wins; a quit app leaves a stale one ("is not running").

Done when: `curl -s <url>/api/info` answers from the other device. Route rules: [http-api-and-lan-security](./http-api-and-lan-security.md).

### Add a figure to the Monitor

1. Add it to `monitor.snapshot()` so that it cannot raise and costs milliseconds (cache slow reads like `_disk_usage`).
2. If it is an absolute path, add its key to `_PATHS` in `server.py`: other devices get `/api/system` too. `_here_only` filters only that GET route; `/api/events` pushes the whole snapshot unfiltered, so do not put a new path or anything private in it.
3. Render it in `monitor.js`; add a test in `tests/test_monitor.py`.

Done when: the tests pass and `curl -s <url>/api/system` shows the field.

## Gotchas

Symptom -> cause -> fix.

- "Quit unexpectedly" after you killed the app -> `kill -9` leaves the marker -> expected; dismiss. (code)
- A genuine second launch sits for about 8 s before it opens -> it first waits in case the running copy is restarting, then runs as a second copy on the next free port and leaves the marker alone -> expected. (code)
- A job stays "Waiting in queue" after a quick restart and Cancel does nothing -> fixed by the 8 s wait, the zombie check in `_alive`, and `Queue.cancel` ending orphaned queued jobs; keep all three. (code)
- An RSS figure (`app_rss`) reads far below what the app holds -> RSS misses GPU buffers -> the log's `_mem` uses the footprint; keep it. A job's last memory figure can be high or low, it is taken around release. (code)
- Monitor shows little GPU memory with MLX -> `ioreg` misses MLX buffers -> keep the `max` with `engines.held`. (code)
- Engine segments add up to more than expected after an MLX video -> `ltx_video` stores torch plus MLX active bytes, and `held` adds it to the MLX engines' total, so MLX bytes can count twice. (code)
- The Monitor's GPU limit differs from what low-memory planning uses on a Mac of 36 GB or less -> `monitor._gpu_limit` assumes 75 %, `memory.usable` 2/3 -> trust `memory.py` for fit decisions. (code)
- "Free memory" from `memory_pressure` looks fine but the Mac is full -> it counts reclaimable cache -> use `psutil` available. (code, STATUS lesson 2)
- The progress bar runs ahead of the GPU -> Metal is asynchronous -> callbacks call `torch.mps.synchronize()`. (code, STATUS lesson 6)
- LTX needs about 180 GB, not 66-74 -> a pipeline was loaded or derived in float32 -> keep it this way: pass `dtype=torch.bfloat16` to loads and `from_pipe`. (code, STATUS lesson 3)
- A load starts a download of well over 100 GB -> the model was loaded by repo id -> load from the local snapshot folder. (code, STATUS lesson 4)
- Memory stays high after a Cancel -> the traceback holds the step's arrays -> `mlx_image` clears the frames before dropping the cache; keep it. (code, STATUS lesson 10)
- "Unloaded" MLX models still hold tens of GB -> MLX keeps freed buffers -> keep it this way: unload through `memory.release_mlx`. (code)
- The whole server freezes during an unload -> `empty_cache` holds the GIL -> keep the chunked release; to measure a stall, time a 5 ms sleep on another thread, as `tests/test_gil.py` does (limit 0.3 s). (code)
- Cancel is swallowed -> `jobs.Cancelled` is an `Exception` -> re-raise it before `except Exception`. (code)
- The `strength` slider seems backwards -> mflux `image_strength` is how much of the start picture is kept -> convert with `image_models.image_strength`. (code, STATUS lesson 11)
- A job reloads the image model when its LoRAs or strengths differ from the loaded copy -> mflux bakes LoRAs in at load -> expected. A LoRA with no visible effect may be missing its trigger words: click the chip on the Image screen. (code)
- Face swap stops after "processing step 1 of 1" with no text -> FaceFusion's content check, reported as exit 1 (`stop_reason`) -> try another target. It is not an app error; never weaken the filter. (code)
- Video face swap is slow or retries -> Core ML failed: `swap` drops the broken cache, retries with one thread, then CPU. With "Sharpen face detail" on it uses the CPU by design. (code)
- FaceFusion says target and output extension must match -> keep the output suffix equal to the target's. (code)
- After a video job or a large first load, "Loading model · preparing the GPU" sits for about 25 s; pauses of 20 s or more under heavy swap -> normal. (session 2026-12-04)
- The app looks hung while loading LTX -> a slow weight read -> keep it this way: weights are read by `read_ahead` with progress and Cancel, and disk and GPU reads stay off the event loop. (code)
- A Metal timeout on a job that passes later -> another GPU process held tens of GB -> stop it, Unload, retry. (session 2026-12-03)
- macOS says it is out of application memory -> keep it this way: one process with models at a time, and keep the memory wait, `OWN_CAP` unload and single retry. (code)
- One failed MLX video made a small Mac refuse all later videos -> keep it this way: the fit check uses `mlx_installed`, not `mlx_video_ok`. (code)
- A process vanishes with no crash report -> look for a leftover watchdog first. A watchdog also stops protecting once the app restarts with a new pid. (session 2026-12-03)
- Jobs briefly step back (done, running, done) after a reconnect -> `/api/events` replays events queued before the job list -> known, seen only in code reading; order: history, jobs, live. (code)
- The UI reconnects by itself -> 10 s without a message counts as a dead link (`store.js`). (code)
- The port drifts to 7861 -> something listens on 7860 -> find it with `lsof`; read `server.json`, do not assume the port. (code)
- A code change does not show -> a DMG install runs its own copy, or the page was not reloaded. The version number does not move between releases: search the installed code or `curl` a changed UI file. (code)
- A DMG built from newer commits keeps the old code -> same version number -> move `.installed-version` in the installed `app/` folder aside, then open. (code)
- macOS offers to delete a downloaded app -> the DMG was built without a signing certificate (`scripts/build_dmg.sh`) -> publish only signed and notarized builds. (code)
- "Didn't finish" rows offer Try again (same seed) and, in the menu, Run again (new seed); the Actions column hides when no row has one. (code)
- You cannot type in a box -> a handler assigned as a property (`el.onkeydown = ...`) returned `false` -> use a block body. (code)
- "false", "null" or "undefined" on screen -> native `append` / `replaceChildren` printed it -> build with `h()` or filter. (code)
- A full test run fails with "no attribute 'used'" -> several `virtual_memory` mocks in `tests/test_api.py` and `tests/test_low_memory.py` lack `used`, which `crashlog._mem` reads once an earlier test has called `crashlog.start` -> add `used` and `percent`, as the `big_mac` fixture in `tests/conftest.py` does. (failure unverified, from a session; the missing fields are in the code)

Drive speed, machine-specific GPU limits and signing details: maintainer-local notes are kept outside this repository.

## Verify

```bash
uv run pytest tests/test_crashlog.py tests/test_monitor.py   # 10 passed, no models needed
uv run pytest tests/test_gil.py                              # after touching unload or the sampler
uv run pytest                                                # before finishing
```

For a Monitor UI change, also open `--server` in a browser with an isolated `ATELIER_HOME` and watch the graphs fill. For probe changes, run one smallest-size job (needs an installed model).

## Related

- [memory-guard-and-low-memory-mode](./memory-guard-and-low-memory-mode.md), [job-queue-and-engine-lifecycle](./job-queue-and-engine-lifecycle.md), [data-storage-and-migrations](./data-storage-and-migrations.md)
- [mcp-server-and-prompt-helper](./mcp-server-and-prompt-helper.md), [setup-testing-and-verify-loop](./setup-testing-and-verify-loop.md), [ui-screens](./ui-screens.md)
- `docs/STATUS.md`: the lessons and measured times. Stale in places: its header date, test count and default data folder.
- `docs/API.md`: gives the `server.json` path under the old app name; the current one is `~/Library/Application Support/<App>/server.json` (`config.APP_DIR`).
- `atelier/server.py` route list: says `/api/system` is "at most 2 s old"; the code uses 3 s.
- Settings → About text says logs cover 14 days; only `app-*.log` is pruned.
