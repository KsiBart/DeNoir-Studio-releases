# Job queue and engine lifecycle

> Applies to DeNoir-Studio at 221048e (origin/main), checked 2026-12-24. If the code disagrees with this page, the code wins and the page needs fixing.

## Read this when

- Jobs stay "Waiting", a job never leaves "Running", a job disappears, or Stop does nothing.
- You change `atelier/jobs.py` or `atelier/engines/__init__.py`.
- You add an engine or a job kind, or a multi-step job (avatars, long video).
- You add a broad `except`, a long loop or a subprocess inside anything a job runs.
- The window or API freezes while a model loads, runs or unloads.
- You see "There is no Stream(gpu, 0) in current thread", two models in memory, or a leftover subprocess or output file.
- You change a `stage` string, an error sentence or a job param that a client reads.

## How it works

`server._create_job` validates the request, `Queue.submit` appends a `Job`, and one of `MAX_WORKERS = 3` daemon threads (`Queue._worker`) runs it. The worker never calls an engine itself: it hands `engine.run` to that engine's single dedicated thread and waits.

```
POST /api/jobs -> server._create_job -> server._submit (_GATE) -> Queue.submit
   jobs.jsonl <- queued line                                        |
job-worker-N: _next -> _run -> _engine_run ---- memory wait --------+
                        |          engines.get -> on_own_thread -> engine-<name> thread
                        |                                          engine.run(work, model, progress)
                        +-- avatars.run / long_video.run call _engine_run once per step or clip
progress() -> raises Cancelled, or updates the job and publishes it to listeners (/api/events)
```

**Parallelism.** `Queue._next` picks the first waiting job in queue order (submit order unless reordered) whose engine is free, while fewer than `settings()["parallel_jobs"]` jobs run (default 1, range 1 to 3). Two jobs never start on the same engine. `ltx_video`, `mlx_image` and the others are separate engines, so with a value above 1 different kinds overlap.

### States

`Job.state` is `queued | running | done | error | cancelled`. A running job waiting for memory is still `running`; only its `stage` says "Waiting for memory · …".

| From | To | Who |
|---|---|---|
| (new) | `queued` | `submit` |
| `queued` | `running` | `_next` |
| `queued` | `cancelled` | `cancel` (also a `queued` job left behind by a copy that is gone) |
| `queued`, `running` | `error`, or `cancelled` if it has outputs | `stop_unfinished` (quit, restart, next start) |
| running at a crash | `error`, or `cancelled` if files exist | `_record_lost_jobs` |
| `running` | `done` | `_worker`: `run` returned at least one existing file |
| `running` | `cancelled` | `_worker`: `Cancelled` reached it |
| `running` | `error` | `_worker`: any other exception, or no file made |
| any | removed | `delete`; `trash` of every output (`restore` brings it back) |

A finished job is not run or re-queued again. "Try again" in the UI submits a new job. A long video stopped or failed after its first clip ends `done` with `params.long_note`, not `cancelled` (`long_video.run`).

### Submit order

`server._create_job` first does the HTTP checks: feature switch for face swap, types and ranges (`_NUMBERS`), no `_` keys, avatar team checks (including `safety.blocked`), uploads exist and decode, model installed. Then, under `_GATE`, `_refuse_while_updating` and `Queue.submit`, which checks in this order:

1. Model exists and matches the job kind (kind `control` runs no jobs; `avatar` uses an image model).
2. Features: `models.unsupported`.
3. Memory refusal: `memory.refusal` (model cannot fit this Mac at all).
4. LoRAs: `loras.check`.
5. Safety: `safety.blocked(prompt, description, *scene_prompts)`.

Any failure raises `ValueError` (HTTP 400) and leaves nothing in the queue or history. Only then is the job stored, appended to `jobs.jsonl`, and all workers woken (`notify_all`). `submit` does not check that the model is installed; the server does.

### Cancel

`Queue.cancel` ends a waiting job at once. For a running job it only sets `cancel_requested`. The job stops when its code next calls `progress()` (`Queue._progress` raises `Cancelled`) or reaches the memory-wait loop (checked every 0.25 s). The exception crosses from the engine thread back to the worker unchanged. So an engine that does not call `progress` cannot be stopped during that stretch. `Cancelled` subclasses `Exception`: every `except Exception` on the way needs `except Cancelled: raise` above it.

### Memory wait, freeing and retry

`Queue._engine_run`, for each run (each step or clip):

1. If `memory.over_own_cap` (this app's footprint plus the need exceeds half the RAM), `engines.unload_idle`, even when models are kept loaded.
2. If the engine is not in `engines._loaded` (FaceFusion: always), `_wait_for_memory`: while `memory.shortfall` returns text, first free idle engines, then show the text as the stage and poll every `MEMORY_POLL` (3 s). After `MEMORY_WAIT` (600 s) it fails with "Not enough memory to load <model> after waiting 10 minutes. …".
3. Run. If the error text contains "out of memory" or "not enough memory" **and** `unload_idle` actually freed something, run once more. A second failure is final.

The numbers themselves are on [memory-guard-and-low-memory-mode](./memory-guard-and-low-memory-mode.md).

### Engine registry, threads and unloading

`engines.ENGINES` maps a name to a module with a class `Engine` (`run(job, model, progress) -> list[Path]`, `unload()`). The module is imported on first use, so a broken or missing dependency takes down one engine only. `engines.on_own_thread(name, fn)` runs `fn` on a one-thread executor that lives as long as the process: MLX and Metal tie GPU streams to the thread that created them, and queue workers change from job to job.

The queue and the server unload engines only at these moments (there is no idle timer; an engine may also drop its own model to swap it, e.g. `mlx_image.Engine._model`):

- `engines.get` is about to load an engine that is not loaded and `keep_models_loaded` is off: all other non-busy engines go first. With it on, they stay. The effective default comes from the hardware tier (`config.settings()`): on only for the Ultra tier.
- The three memory paths above (`unload_idle`), whatever the setting says.
- `POST /api/engines/unload` and `/api/engines/{name}/unload` (409 while running).
- `DELETE /api/models/{id}` calls `unload_all` when no job is running.

**Replaced weights.** `jobs._run_current` records `models.installed_revision` per model on the engine instance and calls `engine.unload()` before `run` when it changed. An update of a model used by a queued or running job is refused (`server._refuse_if_needed`). Jobs submitted while it downloads keep the old files until they end (`models._free_old_revisions` through `models.jobs_using`). Download details: [model-catalog-and-downloads](./model-catalog-and-downloads.md).

### Progress, outputs and previews

- `progress(fraction, stage="")` clamps to 0..1; an empty stage keeps the previous one. Each call publishes the whole job.
- An engine that makes several files appends each path (relative to `config.OUTPUTS`) to `job.outputs` as soon as it is saved, then calls `progress` (see `mlx_image._generate`). Those are visible at once and survive Cancel, failure and quit. When a run succeeds, `job.outputs` is replaced by the returned list, minus files that no longer exist.
- The gallery lists only `done` and `cancelled` runs with outputs (`gallery.js` `finished`). A failed run keeps its outputs in the record but is not listed there.
- `engines.PREVIEWS[job.id]` holds the newest JPEG preview, served by `GET /api/jobs/{id}/preview` (404 when none) and dropped when the job ends.

### Friendly errors

`jobs.friendly_error` sets `job.error`: memory and disk-full get fixed sentences, a missing file is named, the first line of a `RuntimeError` or `ValueError` passes through as written, anything else becomes "Something went wrong (<type>)…". The traceback goes to `logs/job-<id>.log`.

### Restart, quit, crash

A job's `queued` line is on disk at submit; nothing more goes to `jobs.jsonl` when it starts (only the crash marker `logs/running.json` records it). At start `Queue.__init__` runs `_load_history`, then `_record_lost_jobs` (jobs named in the previous run's crash marker: error "… stopped unexpectedly …", saved files recovered from the outputs folder by job id), then `stop_unfinished("Stopped: <app> restarted")` for the rest (skipped while another copy runs on the same data folder, `crashlog.shared()`). Quit and restart call `stop_unfinished` too (`app.py` window closing, `server._stop_jobs`, `server._restart_soon`). Nothing is ever re-queued. File format: [data-storage-and-migrations](./data-storage-and-migrations.md).

## Map

| Path | Responsibility | Touch it when |
|---|---|---|
| `atelier/jobs.py` | `Job`, `Queue`, workers, cancel, memory wait, retry, history, `friendly_error` | states, ordering, lifecycle |
| `atelier/engines/__init__.py` | `ENGINES`, `get`, `unload*`, `on_own_thread`, `read_ahead`, `output_path`, `PREVIEWS`, `MEMORY` | adding or unloading engines |
| `atelier/server.py` | `_create_job`, `_GATE`, job/queue/engine routes, `/api/events`, quit hooks | validation of a new kind, new routes |
| `atelier/avatars.py`, `atelier/long_video.py` | multi-step jobs that call back into the queue | step order, cancel behaviour |
| `atelier/engines/*.py` | one engine each | progress, unload, cancel inside a run |
| `atelier/engines/memory.py` | need, shortfall, `empty_torch_cache`, `free_torch_modules`, `release_mlx` | freeing GPU memory |
| `atelier/crashlog.py` | running marker, `shared()`, `lost_jobs` | crash and second-copy behaviour |
| `atelier/ui/js/kit.js`, `store.js`, `views/queue.js`, `views/monitor.js`, `views/studio.js` | status text, error cards, queue number, retry | anything a user sees about a job |
| `tests/test_api.py`, `tests/test_edge_queue.py` | queue behaviour with `FakeEngine` | every queue change |

## Invariants

1. **Every engine call goes through `Queue._engine_run`** (so it gets the memory wait, the engine's thread and Cancel). Multi-step jobs use the `step` callback (`avatars.run`) or `clip` (`long_video.run`). Breaks: two models loaded at once, unstoppable steps. Check: `grep -rn "engines.get\|engine\.run(" atelier/*.py` hits only `jobs.py`.
2. **One thread per engine for load, run and unload**, via `on_own_thread`. Breaks: "There is no Stream(gpu, 0) in current thread" on the second job. Check: `test_an_engine_always_runs_on_the_same_thread`.
3. **Never call `on_own_thread` while holding `engines._lock`, or from that engine's own thread.** The lock is not re-entrant and the executor has one worker: deadlock. Check: `get`, `unload_idle`, `unload`, `unload_all` all submit after releasing the lock.
4. **Re-raise `Cancelled` before any `except Exception`** around work that can call `progress`. Breaks: Stop is turned into a failure, a fallback or a finished job. Check: `grep -rn "except Exception\|except BaseException" atelier/`, then `test_an_engine_that_raises_cancelled_by_itself_ends_as_cancelled`.
5. **A subprocess is killed on any exception**, `Cancelled` included (`facefusion.swap`, `except BaseException: proc.kill()`). Breaks: orphaned process still using the GPU.
6. **A change to a stored job (`trash`, `restore`, `update`, output delete) holds `_cv` and checks the job still exists.** Breaks: deleted jobs return at the next start, wrong file trashed, undo lost. `_cv` is re-entrant, and `_publish` is sometimes called under it, so a listener must not block. Check: `tests/test_api.py` trash and undo tests.
7. **A removed job also leaves `_pending`, and `_next` tolerates a missing id.** Breaks: the worker dies on `KeyError` and jobs stay queued with no error. Check: `test_deleting_a_queued_job_means_it_never_runs`.
8. **`reorder` accepts exactly the waiting ids** (else 409), so a stale window cannot drop a job. Check: `test_reorder_needs_exactly_the_waiting_jobs`.
9. **Jobs are written at once and interrupted jobs are never re-run.** A job that took the Mac down would do it again: do not add auto-resume. Clients must tolerate a 404 for a job they follow. Check: `test_a_restart_or_quit_never_loses_or_strands_a_job`.
10. **Never touch another copy's jobs.** `Queue()` is built when `server.py` is imported, before the port is bound, so history changes must respect `crashlog.shared()`; `_rewrite_history` merges from the file first. Check: `tests/test_crashlog.py`, `test_history_survives_a_cut_line_and_keeps_another_copys_jobs`.
11. **`jobs.jsonl` survives junk.** Appends and rewrites share `_cv`; the rewrite goes through a `.tmp` file and rename; the last line per id wins; bad bytes and torn lines are skipped. Check: the history tests in `tests/test_edge_queue.py`.
12. **New per-job facts go into `params`, not into new `Job` fields** (`Job(**line)` in an older copy skips a whole line with an unknown key). A value the run writes that a retry must not carry over also goes into `RETRY_DROP` in `views/studio.js` (`queue.js` and `video.js` import it) and into the separate copy in `views/monitor.js`.
13. **Params starting with `_` are internal** (`_refs`, `_index`, `_target`, …). The server answers 400 to any client key like that; keep it, or a LAN client can point an engine at any file.
14. **A job that made no file is an error** ("Nothing was made. Try again."), and bad input is refused at creation (400), before a model loads. When adding an image check, keep the existing skip for HEIC/HEIF and face-swap videos in `server._check_picture`. Check: `test_an_engine_that_returns_no_file_is_a_failed_job_with_a_plain_message`.
15. **Sentences shown to users start with a capital letter.** `kit.js` `friendlyError` treats a lowercase start or an `XError:` prefix as technical and replaces the text.
16. **Keep the out-of-memory wording and the retry matcher in step.** `ltx_video.NO_MEMORY` must keep "Not enough memory"; `_engine_run` matches both phrases. Check: `test_out_of_memory_next_to_an_idle_model_frees_it_and_retries`. (`mlx_upscale`'s "Not enough free memory" does not match, so it is not retried.)
17. **`stage` strings, error text and some params are an API** for the UI and the iPhone app: "step n/m", "Clip n of m", "Waiting for memory · …", "after waiting N minutes", `kept_clips`, `long_note`, `clip_seconds`, `single_clip_seconds`. Renaming one degrades a client without an error. `kit.js` `statusText` parses them on the Mac, and `views/monitor.js` has its own copy of `MEMORY_WAIT` (600): change it with `jobs.MEMORY_WAIT`.
18. **Progress callbacks synchronise Metal first** (`torch.mps.synchronize()` in `ltx_video` `on_step`). Without it the bar races ahead of the GPU and Cancel reacts late. Each stage (Draft, Refine) counts its own steps.
19. **Never call `torch.mps.empty_cache()` directly in an engine**: it holds the GIL until queued GPU work ends and freezes every request. Use `memory.empty_torch_cache()`, and `memory.free_torch_modules()` for big models (about 2 GB per chunk). `.to("mps")`, lazy `from_pretrained`, `synchronize()`, `.item()`, `.cpu()` and MLX eval/load release the GIL. Check: `grep -rn "empty_cache" atelier/` (`engines/mlx_video/text.py` `_release` still calls it directly), then `tests/test_gil.py`.
20. **Nothing that touches disk or MPS runs on the event loop.** `create_job` uses `asyncio.to_thread`; the Monitor reads `engines.MEMORY` and never torch's MPS counters. Breaks: the server looks dead during a slow model load.
21. **Read weights ahead before a framework maps them** (`engines.read_ahead`, 64 MB chunks). About 3x faster from a USB drive, shows GB progress, allows Cancel. Add every new weight part to the engine's list (`ltx_video.PARTS`), or it loads slowly and silently. Check: `tests/test_read_ahead.py`.
22. **A loaded engine drops replaced weights** (`_run_current`). After changing it, also check on a real model that a second job does not reload. Check: `test_an_engine_still_loaded_drops_the_weights_an_update_replaced` in `tests/test_installer_edges.py`.
23. **No new job during an app update or restart**: a new job and the start of either take `server._GATE`. Check: `tests/test_update_safety.py`.
24. **`/api/events` listens first, then sends every job**, then live events. Loading the list before the socket opens gives stale tiles. Check: `test_live_connection_starts_with_every_job`.
25. **`GET /api/jobs/{id}?wait=SECONDS` is capped at 600 s** and returns absolute `files` for local callers. Outside clients wait on it (the MCP server only polls with `wait=2`). The iPhone app is said to time out at 660 s (unverified, from session 2026-12-03), so check the clients before raising the cap.
26. **One queue number and one set of words.** "Waiting #n" counts waiting jobs only, in the server's order (`kit.js` `waitingIndex`, `queueLine`); pills come from `PILLS`: Running, Waiting, Done, Stopped, Didn't finish. A failed job uses `errorCard` / `didntFinish` on its own tile, Try again first; reuse them for new failure paths.
27. **The last slide of the canvas is the live preview** while an image job runs; on finish the canvas lands on that image (`studio.js`, `hasLive`). Keep it when changing the carousel.

## Recipes

### Add an engine

1. Write `atelier/engines/<name>.py` with `class Engine`. Import torch or mlx inside this module only, never at the top of `jobs.py`, `server.py` or `models.py`.
2. In `run`: load from a local folder (torch models in `bfloat16`), call `read_ahead` before mapping weights, call `progress` between every slow unit, write only to `engines.output_path(job, suffix, index)`, delete a half-written file on failure. `run` may be called twice for one job (the out-of-memory retry).
3. In `unload`: drop references, then `release_mlx()` (MLX) or `free_torch_modules` / `empty_torch_cache` (torch).
4. Register it in `engines.ENGINES`. If it uses MLX add it to `engines.MLX`; if torch, set `engines.MEMORY[name]` after load and job and pop it in `unload`. If it sizes a picture from a start image, add `engines.GRID` (and keep `fit` in `studio.js` in step).
5. Add `Model(engine="<name>", …)` entries in `atelier/models.py` with a measured `peak_gb`.
6. Add the label to `ENGINE` in `atelier/ui/js/views/monitor.js`.
7. In `tests/test_api.py`, next to the existing lines, set `engines.ENGINES["<name>"] = "fake_engine"` and write the marker `(config.MODELS / "<model id>.installed").write_text("test")`; add a queue test.
8. Update `docs/ARCHITECTURE.md`.

Run the first real runs of a new model under a memory watchdog, with `scripts/engine_probe.py` (lessons 2 and 13 in `docs/STATUS.md`), not through the app.
Done when: `uv run pytest` passes, one real generation per new model works, a second job in a row works (thread check), Stop works mid-run, and Monitor shows the engine with a working Unload.

### Add a job kind

1. `atelier/models.py`: the new `kind` on `Model` and its catalogue entry (plus an engine, above).
2. `server._create_job`: required params, upload keys in the existing-file loop, numbers in `_NUMBERS`.
3. If the need grows with size or length: `engines.output_megapixels` / `clip_seconds`. If a too-small Mac must refuse it: `memory.CHECKED_KINDS`.
4. UI: `store.js` `screenOf`; `kit.js` `KINDS`, `WHAT`; `app.js` `WHAT`; `views/queue.js` `KIND`, `ICON`, `TYPICAL`, `units`, `title`, `what`; `views/monitor.js`; `views/models.js` `GROUPS`, `MAKE`; `views/gallery.js` `KINDS`. A kind with its own screen also needs a view and nav entry ([ui-screens](./ui-screens.md)).
5. `docs/API.md`; decide on MCP ([mcp-server-and-prompt-helper](./mcp-server-and-prompt-helper.md)).

Done when: a POST with a bad body is a 400, a good one ends `done`, and the queue drawer, Monitor and Gallery name it correctly.

### Change a multi-step job

1. Run each model through `step(...)` or `clip(...)`, never directly.
2. Give each intermediate file its own output index: all steps share the job id, so two writes of `output_path(job, ext)` overwrite each other. The param `_index` works only on `mlx_image`'s edit path (`_edit`: `edit_image`, `extend` or `_refs`); its text-to-image path, `birefnet`, `mlx_upscale`, `facefusion` and the `ltx_video` MP4 ignore it, so rename or move their result before the next step (as `long_video.run` does with each clip) or pass an `index` inside the engine. Test fakes must name files like the real engines do.
3. Handle `Cancelled` first; do not discard finished expensive work because Stop arrived late (`long_video.run` keeps finished clips, ignores Stop at the join, treats the anchor frame as optional).

Done when: Stop during each step ends the job with the expected kept files and nothing temporary left in outputs or uploads.

### Jobs stay "Waiting"

1. Check what is running (`GET /api/jobs`). With `parallel_jobs` 1, or the same engine, waiting is expected. A running job whose `stage` starts "Waiting for memory" is also expected and fails after 10 minutes.
2. Search `logs/app-*.log` in the data folder for "uncaught error in thread job-worker": anything that raises outside the `try` in `_worker` (history write on a full disk, a listener) kills that worker.
3. If a worker died, fix the logged exception (move the call inside the `try`, or make it not raise) and restart the app. Past causes: an id left in `_pending`, the crash-marker race, a second copy on the same data folder.

Done when: a new small job starts.

### Find a GIL freeze

1. Run the engine call on a thread while another thread times `time.sleep(0.005)` (`worst_stall` in `tests/test_gil.py`); re-arm `faulthandler.dump_traceback_later` on every tick to see the stuck stack.
2. Replace the holding call (invariant 19 lists what releases the GIL), and add a case to `tests/test_gil.py`.

Done when: the worst stall stays under 0.3 s.

## Gotchas

- Symptom: a new job starts while a deleted one is still computing. -> Cause: `delete` removes the job from `self.jobs`, so `_next` and `_busy_engines` no longer count it, although its engine runs until the next `progress`. -> Fix: keep progress calls frequent; do not assume "no running job" means the GPU is idle (code).
- Symptom: with parallel jobs above 1, a step of an avatar job waits without a message. -> Cause: `_next` only sees the engine of the current step, so another job can take the engine a later step needs; the one-thread executor serialises them. -> Fix: expected; not a hang (code).
- Symptom: Stop near the end of an upscale or background removal leaves a file that no job lists. -> Cause: `mlx_upscale` and `birefnet` call `progress(1.0)` after saving and before returning. -> Fix: in new engines append to `job.outputs` before that call, or make no call after the save (code).
- Symptom: Stop ignored during an avatar face lock, then for every remaining picture. -> Cause: `except Exception` swallowed `Cancelled`. -> Fix: invariant 4 (unverified, from session 2026-12-20).
- Symptom: a deleted running job came back as "cancelled", or deleting one image stopped the whole run. -> Cause: old delete logic. -> Fix: `delete` marks `_deleted`, removes files and broadcasts `{"state": "deleted"}`; deleting one output of a running run keeps it going; keep it so (the history is unverified, from session 2026-12-04).
- Symptom: DELETE of an unknown job answers 200. -> Cause: deliberate, so a second window shows no error toast (`?index=` on an unknown job is 404). -> Fix: leave it (code).
- Symptom: after a quick restart a job stayed "Waiting in queue" and Cancel did nothing; a real second launch takes about 8 s to give up. -> Cause: the new process saw the old one still alive. -> Fix: `crashlog.start` waits up to 8 s and treats a zombie as dead, `cancel` ends a stranded job; keep the wait (the history is unverified, from session 2026-12-04).
- Symptom: a finished image showed as queued after a restart. -> Cause: logger thread and workers wrote the same marker temp file and a worker died. -> Fix: `crashlog._marker_lock`; any file written by both needs a lock or its own temp name (the history is unverified, from session 2026-12-05).
- Symptom: server seems dead while a large video model loads. -> Cause: disk access on the event loop and MPS counters read from the Monitor thread. -> Fix: invariants 20 and 21 (unverified, from session 2026-12-04).
- Symptom: "preparing the GPU" shows no progress for about 25 s; short hiccups during GPU setup. -> Cause: `from_pretrained` and `.to("mps")` report nothing. -> Fix: none; do not chase it without logs (unverified, from session 2026-12-04).
- Symptom: a multi-second freeze (5.3 s once) or a silent app exit (twice, 2026-12-03/04). -> Cause: never reproduced; likely `empty_cache` or a load under memory pressure, or another process. The fix was not tested under that pressure; SeedVR2's unload peaked at 0.25 s. -> Fix: if it recurs, check for a watchdog, a parallel session restarting the app and unreleased MLX memory; split the unload if it passes 0.3 s (unverified, from session 2026-12-05).
- Symptom: an idle server holds 20 to 30 GB. -> Cause: `keep_models_loaded`. -> Fix: Unload in Monitor or `POST /api/engines/unload`; stop test servers after use (the size is unverified, from session 2026-12-03).
- Symptom: "Run again" in Monitor on a stopped long video carries the old notes. -> Cause: `RETRY_DROP` in `monitor.js` lacks `long_note`, `kept_clips`, `segments` that the `studio.js` list has. -> Fix: import the `studio.js` list (code).
- Symptom: a waiting job's view showed the running job's Stop. -> Cause: toolbar picked the wrong job. -> Fix: `stopButton(job)` takes the job it stops; check this when touching the result toolbar (the history is unverified, from session 2026-12-05).
- Symptom: the queue's time guess for a first ×4 upscale is far too low. -> Cause: `queue.js` `TYPICAL` then recent medians; the server estimate is not used. -> Fix: known gap (how far off is unverified, from session 2026-12-07).
- Symptom: a queue test fails in the full run only. -> Cause: tests share one server queue and earlier jobs are still waiting. -> Fix: drain first in a new test (see the `gate` fixture teardown); rerun alone and compare with main before calling it a regression (unverified, from session 2026-12-24).
- keep it this way: results are deleted by moving them to the Trash with Undo (`jobs.to_trash`); do not wire the unused two-click `deleteButton` in `ui.js` back in. `DELETE ?index=` still erases for API clients.

## Verify

```bash
uv run pytest tests/test_api.py tests/test_edge_queue.py tests/test_read_ahead.py tests/test_feature_gates.py
```

Expected: all pass (163 at 221048e, under a minute, no models).

```bash
uv run pytest tests/test_crashlog.py tests/test_update_safety.py tests/test_installer_edges.py tests/test_long_video_edges.py
```

Expected: all pass (124 at 221048e).

- `uv run pytest tests/test_gil.py` after touching unload or GPU freeing; it needs an Apple GPU, skips without one, and uses the GPU (not run for this page).
- The fake engine proves queue logic only. After changing threads, unload, progress or an engine, run real jobs: two of the same kind in a row, two different kinds, one Stop mid-run ([setup-testing-and-verify-loop](./setup-testing-and-verify-loop.md)).

## Related

- [orientation-and-architecture](./orientation-and-architecture.md), [memory-guard-and-low-memory-mode](./memory-guard-and-low-memory-mode.md), [http-api-and-lan-security](./http-api-and-lan-security.md), [data-storage-and-migrations](./data-storage-and-migrations.md)
- [image-engine-and-loras](./image-engine-and-loras.md), [video-engine-and-long-video](./video-engine-and-long-video.md), [avatars-and-face-swap](./avatars-and-face-swap.md), [diagnostics-tools-and-troubleshooting](./diagnostics-tools-and-troubleshooting.md)
- `docs/ARCHITECTURE.md`: "Loading models and staying responsive" matches the code. Stale: its diagram says one worker thread and one job at a time, and "Adding an engine" omits the Monitor label, test fake, server validation and most UI places. The module docstring of `atelier/jobs.py` also still says one worker.
- `docs/API.md` (job and queue routes), `docs/STATUS.md` (lessons about GPU memory and the queue).
