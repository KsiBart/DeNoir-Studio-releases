# Data folder, history and migrations

> Applies to DeNoir-Studio at 221048e (origin/main), checked 2026-12-24. If the code disagrees with this page, the code wins and the page needs fixing.

## Read this when

- The Gallery or the model list is empty although work was done before (missing drive, renamed folder, broken `settings.json`).
- You change what a job stores: a new or renamed parameter, a new `Job` field, anything in `jobs.jsonl`.
- You touch delete, Move to Trash, undo, uploads, posters, avatars or presets.
- You rename the brand or add a folder under the data folder.
- A history entry is wrong after a restart, or two copies of the app ran at once.
- You need to know whether a folder or file is safe to delete.

## How it works

### Two roots

| Root | What it is | Where |
|---|---|---|
| Settings folder (`config.APP_DIR`) | Small files that must survive a folder change or an unplugged drive | `~/Library/Application Support/<brand name>` |
| Data folder (`config.HOME`) and models folder (`config.MODELS`) | Results, history, weights | Chosen by `config._resolve` |

`<brand name>` is `name` in `atelier/ui/brand/brand.json` (`config.DISPLAY_NAME`).

`_resolve` order, first match wins:

1. `$ATELIER_HOME`: data is `<home>`, models `<home>/models`, settings folder also `<home>`.
2. `data_dir` / `models_dir` from `settings.json`, each on its own.
3. The automatic folder, `config.auto_folder(name)`: a folder on the external volume hard-coded in that function, when it is mounted.
4. Otherwise `~/Library/Application Support/<name>`. The data folder and the settings folder are then the same directory.

Everything is resolved once, at import of `atelier/config.py`. A changed folder setting applies after a restart (`RESTART_KEYS`), and saving it moves no files.

**Missing drive.** Two different behaviours:

- Automatic folder: `auto_folder` finds no volume and picks the internal folder. There is **no warning**. History and models look empty.
- Folder saved in Settings: if a subfolder cannot be created, `config.py` moves **both** models and data to `APP_DIR` for this run and sets `STORAGE_WARNING`, which the UI shows. (If the path can be created, for example a deleted folder on the startup disk, it is recreated empty with no warning.)

Nothing is deleted in either case. Work done during the fallback lands in the internal `jobs.jsonl` and `outputs/`; no code merges it back when the drive returns.

Where the owner's files are on their Mac: maintainer-local notes are kept outside this repository.

### What is where

Data folder:

| Path | Contents | Safe to delete? |
|---|---|---|
| `outputs/YYYY-MM-DD/<job id>[-n].<ext>` | Results (`engines.output_path`), plus `<stem>.poster.jpg` beside each video | Delete through the app. A poster alone is safe: `GET /api/jobs/{id}/poster` makes it again |
| `outputs/**/.<job id>.part<i>.mp4` | Temporary clips of a long video (`long_video.run`) | Yes when no job is running; a crash leaves them behind |
| `uploads/` | Copies of every input file | No automatic cleanup. Deleting loses no result, but Retry/Reuse of jobs that used those inputs fails |
| `jobs.jsonl` | The history | No. Result files stay, but the Gallery lists nothing |
| `avatars/<id>/` | `avatar.json`, reference pictures, `sources/` for photo avatars | No. Delete through the app (`avatars.delete` is a permanent `rmtree`) |
| `loras/` | The user's `.safetensors` files (top level only) | User's own files; leave them |
| `logs/` | See below | Yes with the app quit. `running.json` is what recovers jobs after a crash, so keep it after a crash |

Models folder: `hf/` (Hugging Face cache), `engines/`, `mlx-video/` (prepared files, about 30 GB for LTX-2.5 on the low-memory plan per `docs/API.md`), `<model id>.installed` (installed revision, `models._marker`). Remove these through the Models screen; see [model-catalog-and-downloads](./model-catalog-and-downloads.md).

Settings folder: `settings.json` (only values that differ from automatic), `prompts.json` (the user's prompts and presets), `server.json` (address of the running server, rewritten at each start), `running/<pid>.lock` (one per live copy; stale ones are removed by `_registered_copies`), `bonjour.pid`, `model-updates.json`. A DMG install also keeps `app/` and `uv` here: removing the folder removes the installed app.

Logs (`atelier/crashlog.py`): `app-YYYY-MM-DD.log` (the only kind pruned, after `KEEP_DAYS` = 14), `crash.log`, `running.json` (exists while the app runs), `last-crash.json`, `job-<id>.log` (traceback of a failed job); engines add `facefusion-*.log`, `face-embed.log`, and updates `update.log`. `crashlog` records model names and sizes, not prompts or pictures.

### jobs.jsonl

One JSON object per line, `asdict(Job)`. `outputs` are paths relative to `outputs/`, so a moved data folder keeps a valid history.

```
submit ──_append──> line (queued)
end    ──_append──> line (done | error | cancelled)     last line per id wins
update ──_append──> line (favourite, backfilled duration)
delete / trash / restore / single-output delete
       ──_rewrite_history──> read file + overlay memory -> jobs.tmp -> rename
```

- Read (`Queue._load_history`): decoded with `errors="replace"`; a line that fails `json.loads` or `Job(**...)` is skipped silently; a last line with no newline gets one, so the next record is not glued to it.
- The file is rewritten only by `_rewrite_history`. It starts from the file on disk (so jobs added by another copy stay), drops ids this copy deleted, then overlays every job this copy holds in memory.
- At start, `stop_unfinished` ends jobs left queued or running as `Stopped: ... restarted` (`cancelled` if they have outputs, else `error`). Quit (window close or SIGTERM/Ctrl-C) and in-app restart do the same, with `quit` or `restarted` in the message. They are not queued again: a job that brought the Mac down would do it again.
- `_record_lost_jobs` uses what `crashlog.start` read from `logs/running.json` (`crashlog.lost_jobs`) to mark jobs that were running at a crash and to re-attach result files they had already saved.

### Several copies

Two separate mechanisms:

| Question | Answered by | Used for |
|---|---|---|
| Is any other copy of the app running? | `config.other_copies()`: `running/*.lock` flocks plus a command-line scan | Folder moves, removing old model files, the memory-shortfall message (`engines/memory.py`) |
| Does another copy own this data folder's jobs? | `crashlog.shared()`: a live process named in `logs/running.json` (waits up to 8 s for a restarting one) | Leave its queued and running jobs alone |

A shared copy does not stop the other copy's jobs, and rewrites merge from the file. The protection is partial: see Gotchas.

### Brand rename

`config.move_previous_folders` renames each folder named in `brand.json` `previous_names` (in Application Support and on the external volume) to the current name, leaves a symlink at the old path, and rewrites `models_dir` / `data_dir` in `settings.json`. A tree under the new name with no files in it is removed first; one file blocks the move, silently.

It runs at import only when `_only_copy_starting()` is true: `ATELIER_HOME` unset, `atelier.app` in `sys.orig_argv`, and no other copy running. So tests, scripts and the MCP server move nothing, and folders are not moved under a live copy. `scripts/dmg/Setup.swift` does the same move for Application Support only and does not rewrite `settings.json`; saved folders under the old name then keep working through the symlink.

### Uploads, posters, prompts

- **Upload names** are made by the server: `uuid4().hex[:12]` plus the lower-cased extension (`PUT /api/uploads/{name}`; the client's name supplies only the extension). HEIC/HEIF becomes PNG (`_heic_to_png`). `/use`, `/frame`, sample inputs and avatar face crops create the same kind of name. `server._upload` refuses any path outside `uploads/`.
- **Cleanup** covers only temporaries: a failed or oversized upload, the HEIC original, long-video anchor and tail files, avatar cut-out inputs. Nothing expires or prunes finished uploads.
- **Posters**: `posters.add` runs when a job finishes (also sets `params.duration`); the poster route makes a missing one. `_unlink` and `trash` take the poster along with the video.
- **Prompts**: built-ins are `atelier/prompts.json` (`image`, `video`, `styles`). `GET /api/prompts` puts the user's entries from `APP_DIR/prompts.json` first. `styles` come from the built-in file only; `presets` from the user's file only; `video_chips` from `prompt_helper.chips()`. An entry without a text `label` and non-empty `prompt` is skipped.
- **Broken user file**: reads return the built-ins and put the parse error in `error`; saving or deleting a preset returns 409 and leaves the file untouched.

### Delete, Trash, undo

| | `DELETE /api/jobs/{id}[?index=]` | `POST /api/jobs/{id}/trash` |
|---|---|---|
| Files | Unlinked for good | macOS Trash (`jobs.to_trash`), poster too |
| Running job | Cancels and removes it; with `?index=` removes only that output and the run goes on | Refused, 409 |
| `?index=` on a finished run with one output | Removes the whole run | Same as trashing every output |
| Undo | None | `/untrash` with the returned token |

Trashing every output removes the run from history until undo. The token lives in `Queue._undo`, in memory. `/untrash` answers 404 once the token is used up, the app has restarted, the token belongs to another job, or the run was deleted since; 410 if the Trash was emptied. A partly failed restore keeps the token for the files still in the Trash.

## Map

| path | responsibility | touch it when |
|---|---|---|
| `atelier/config.py` | Folder resolution, fallback, brand move, `settings.json`, running-copy locks | Adding a folder or setting, renaming |
| `atelier/jobs.py` | `Job`, history read/append/rewrite, delete, trash, undo, lost jobs | Anything stored per job |
| `atelier/server.py` | Uploads, `_create_job` checks, poster/favourite/use/frame routes, prompts and presets | New parameter or file route |
| `atelier/posters.py` | Poster path, creation, removal | Video result handling |
| `atelier/crashlog.py` | Logs, `running.json`, `shared()` | Crash recovery |
| `atelier/avatars.py` | Avatar store (`_save`, `set_refs`, `delete`) | Avatar data; see [avatars-and-face-swap](./avatars-and-face-swap.md) |
| `atelier/loras.py` | Reads `loras/` | See [image-engine-and-loras](./image-engine-and-loras.md) |
| `atelier/prompts.json` | Built-in examples and styles | Editing examples |
| `atelier/ui/brand/brand.json` | `name`, `previous_names` | Rename |
| `atelier/ui/js/views/studio.js`, `atelier/ui/js/views/monitor.js` | `RETRY_DROP`, `reusable()` (studio.js) | New parameter, retry/reuse (`queue.js` and `video.js` import the `studio.js` list; `monitor.js` has its own) |
| `tests/test_first_launch.py`, `tests/test_edge_queue.py`, `tests/test_edge_uploads.py`, `tests/test_brand.py`, `tests/test_api.py` | Guard rails | With every change here |

## Invariants

1. **Old history lines must still load.** Put new per-job values in `params`, not in a new `Job` field. `Job(**line)` raises on an unknown key or a missing field without a default, and the line is skipped silently: an older copy sharing the file cannot see new-field jobs, and a renamed, removed or default-less field hides the whole history. A value of an unexpected type passes the load and can fail later, including during start-up in `stop_unfinished` or `_record_lost_jobs`. Check: run `tests/test_edge_queue.py`, and load a copy of an old `jobs.jsonl` in a throwaway `ATELIER_HOME`.
2. **Hold `Queue._cv` and confirm the job still exists before changing a finished job.** Otherwise trash and delete act on a shifted index, or `update()` writes a deleted job back. Check: `Queue.trash`, `delete`, `restore`, `update`.
3. **Keep these undo and delete behaviours:** the token survives until every file is back; an unknown or used token is 404, not 500; undo in any order restores the run's output order; a video's poster moves with it; deleting a queued job removes it from `_pending`. Check: `tests/test_api.py -k "trash or undo"`.
4. **Stop keeps finished outputs.** A cancelled run keeps the images already made; a run that produced no file is an error, "Nothing was made. Try again." Check: `tests/test_edge_queue.py`.
5. **Write and rename the new file first, delete the old one last.** A full disk between delete and write loses the data (it happened to avatar reference photos and to an app update). Follow `avatars.set_refs`, `avatars._save`, `server._write_user_prompts`, `models._write_marker`, `updates._replace_code`. `config.save_settings` writes in place and does not follow this.
6. **Read history tolerantly.** Damaged bytes and junk lines must not stop the start: keep `errors="replace"` and the per-line `try`. Check: `tests/test_first_launch.py` and the junk-history tests in `tests/test_edge_queue.py`.
7. **The server names uploads and outputs; clients send names, not paths.** Check: `tests/test_edge_uploads.py`.
8. **Each step of a multi-step job needs its own output index.** `output_path` builds the name from job id and index, so two steps writing index 0 overwrite each other. Avatar heads start at 1 (`avatars._heads`). A fake engine with other file names will not catch this.
9. **Do not overwrite a user's broken `prompts.json`.** Return 409 (`server._user_prompts`). Presets take only finite plain values: NaN would break later reads. Check: `tests/test_api.py -k preset`.
10. **`server.py` sets `strength_changes`, clients do not.** `_create_job` pops it and stamps it on image jobs with `params.image`. A stored job with `strength` and no mark means "how much is kept": reuse it through `reusable()` (`1 - strength`). Any other client that replays stored params must do the same.
11. **Download copies, never moves or overwrites** (`server._save_files`): files get the brand's `short_name` prefix; several go to a folder with `-1`, `-2` on a clash. The single-file save panel asks before replacing. It needs the app window (501 otherwise).
12. **Type the product name only in `brand.json`, and keep the old-path symlinks** made by a rename. Other copies, agent tools and absolute paths inside a DMG install's `.venv` use them. Check: `tests/test_brand.py`.
13. **Set `ATELIER_HOME` before anything imports `atelier`** in tests and ad-hoc scripts (`tests/conftest.py` does it first). Importing `config` creates folders in the real location, and `models.remove` deletes real weights.
14. **The data folder must be creatable on a Mac that has never run the app.** `config.py` makes `APP_DIR` at import; check new screens with an empty `ATELIER_HOME`.
15. **Folders follow `brand.json` `name`.** A build with another name gets its own data and settings, and shares models only if `models_dir` points at the same folder. Keep `previous_names` free of any name that another installed build still uses: the move would rename that build's folders.

## Recipes

### Add a job parameter

1. Store it in `params`. Name it without a leading `_` (refused by `_create_job`; reserved for avatar steps).
2. Validate it in `server._create_job`; numbers go in `_NUMBERS` (and `_FRACTIONS` if not whole). Give engines a default for jobs that lack it.
3. If the run writes it (not the user), add it to `RETRY_DROP` in **both** `atelier/ui/js/views/studio.js` (exported; `queue.js` and `video.js` use it) and `atelier/ui/js/views/monitor.js` (its own copy).
4. Update the route docstring in `atelier/server.py` and `docs/API.md`; see [http-api-and-lan-security](./http-api-and-lan-security.md).

Done when: a job with the parameter and an older job without it both load, retry and reuse, and `uv run pytest` passes.

### Rename or change the meaning of a parameter (the `strength_changes` pattern)

1. Do not rewrite old lines. Keep reading the old form.
2. Add a marker param that only the server sets (`STRENGTH_MARK`: pop the client's value, then stamp it).
3. Convert at reuse in one function (`reusable` in `studio.js`) and call it from every replay path: `grep -rn "api.submit(" atelier/ui/js`. Keep the marker in both `RETRY_DROP` lists.
4. Keep an old name that other clients read beside the new one (example: `face_lock_note` next to `face_lock_notes`).

Done when: reusing a job stored before the change produces the same intent, checked with a hand-written old line in a throwaway home.

### Add a file or folder to the data folder

1. Define the path in `atelier/config.py` and add the folder to **both** `mkdir` loops (normal and fallback).
2. Write through a temporary file and rename.
3. Decide who removes it, including after a crash. Add the row to "What is where" and to `docs/ARCHITECTURE.md`.

Done when: a start with an empty `ATELIER_HOME` creates it and `tests/test_first_launch.py` passes.

### Change delete, trash or cleanup

1. Change `atelier/jobs.py` under `_cv`; remove posters with their video.
2. Keep tests off the real Trash by replacing `jobs.to_trash`, as the trash tests in `tests/test_api.py` do.

Done when: `uv run pytest tests/test_api.py -k "trash or undo"` and `tests/test_edge_queue.py` pass.

### Rename the brand

1. In `atelier/ui/brand/brand.json`, set the new `name` and append the old one to `previous_names`. Check `short_name` (download file prefix) and `bundle_id` too.
2. Run `scripts/apply_brand.sh` for the assets; see [configuration-brand-and-feature-switches](./configuration-brand-and-feature-switches.md).
3. Quit every copy, then start with `-m atelier.app` or the built app, not `uv run atelier` (see Gotchas).

Done when: `uv run pytest tests/test_brand.py` passes and the old path is a symlink to the new folder.

### Add or change built-in prompts and styles

1. Edit `atelier/prompts.json`, keeping `label`, `prompt`, `negative_prompt`, `params`; style entries need `label` and `suffix`.
2. The file is parsed without a `try`: invalid JSON makes `GET /api/prompts` fail.
3. The iPhone app ships its own copy, so it gets the change only on its next release.

Done when: `python3 -m json.tool atelier/prompts.json` succeeds and `uv run pytest tests/test_api.py -k prompt` passes.

### Run a separate copy with its own data

1. Make a throwaway folder and write `{"port": 7930, "keep_models_loaded": false}` to its `settings.json`.
2. `ATELIER_HOME=<folder> uv run python -m atelier.app --server`.
3. Read the real address from `<folder>/server.json`; stop only that process.

While it runs, the everyday app counts it as another copy (no brand folder move, no removal of old model files).

Done when: the folder holds `outputs/`, `logs/` and `server.json`, and the real history is unchanged.

## Gotchas

- **Symptom:** Gallery and models are empty, no warning. **Cause:** automatic folder and the external volume is not mounted. **Fix:** mount it and restart; keep the drive connected before making new work. (code)
- **Symptom:** app looks freshly installed although folders were chosen in Settings. **Cause:** `config._stored` treats unreadable or invalid `settings.json` as empty, and the next save overwrites it. **Fix:** copy the file aside and repair the JSON before changing any setting. (code)
- **Symptom:** after a rename the app is empty and the old folder is still a real directory. **Cause:** `uv run atelier` does not contain `atelier.app` in its arguments, so no move runs, and that start writes logs under the new name, which then blocks the move. A second running copy also postpones it. **Fix:** quit all copies, check what the new folder holds, set it aside (do not discard results), start with `-m atelier.app`. (code)
- **Symptom:** real data stayed under the old name after an early import of new code. **Cause:** empty folder trees under the new name. **Fix:** already handled in `config.py` and `Setup.swift`; keep the empty-tree removal. (code)
- **Symptom:** macOS asks again for removable-volume and local-network access after a rename. **Cause:** new bundle id. **Fix:** allow it on the Mac's screen. (unverified, from session 2026-12-05)
- **Symptom:** first launch sits for minutes with no window or port; `sample <pid> 1` shows it blocked opening the external volume. **Cause:** the macOS removable-volume permission prompt. **Fix:** click Allow. (unverified, from session 2026-12-05)
- **Symptom:** an app installed under the old name updates but keeps its old name in Applications. **Cause:** the updater does not rebuild the DMG setup app. **Fix:** reinstall from a new DMG; see [build-release-and-app-updates](./build-release-and-app-updates.md). (unverified, from session 2026-12-04)
- **Symptom:** with two copies on one folder, a finished job turns back to running/stopped, or a deleted job returns. **Cause:** `_rewrite_history` overlays this copy's in-memory jobs, including stale snapshots of the other copy's jobs, over the file (a `done` line can become `running` again). There is also no cross-process lock: both use `jobs.tmp`, and an append between read and rename is lost. **Fix:** run one copy per data folder when deleting or trashing; use a separate `ATELIER_HOME` for tests. (code)
- **Symptom:** running or queued jobs suddenly show "Stopped: ... restarted". **Cause:** something imported `atelier.server` (which builds `Queue()`) without `crashlog.start()`, so `shared()` is false. **Fix:** set `ATELIER_HOME` for any script that imports the server. (code)
- **Symptom:** files restored with Finder's Put Back after a restart do not show in the Gallery. **Cause:** their entries were already removed from `jobs.jsonl`, and nothing scans `outputs/`. **Fix:** use Undo while the app runs; afterwards the file is only on disk. (code)
- **Symptom:** retrying a stopped long video from the Monitor shows "Stopped" on the new job. **Cause:** the `RETRY_DROP` list in `monitor.js` lacks `long_note`, `kept_clips`, `segments`. **Fix:** make it match `studio.js`. (code)
- **Symptom:** Install or Remove in a scratch copy changed the real weights. **Cause:** its `models` folder was a symlink to the real one. **Fix:** do not install or remove there, and unlink links before deleting the scratch folder. Keep a long-lived demo home outside `/tmp`. (unverified, from session 2026-12-20)
- **Symptom:** a finished image is missing from history after a restart. **Cause:** two threads wrote `running.json.tmp` and a worker died. **Fix:** keep every write of the marker inside `_marker_lock`. (code)
- **Symptom:** "The disk is full" errors, or the first MLX video falls back to another path. **Cause:** prepared files need about 30 GB in the models folder. With too little room `prequant.ensure` raises `NoSpace` and that video runs on the slower torch path. **Fix:** free space or choose another folder; `/api/storage` reports free bytes. (code; see [mlx-video-low-memory-engine](./mlx-video-low-memory-engine.md))
- **Symptom:** a model installed by exact commit is not found by its engine. **Cause:** no `refs/main`. **Fix:** keep `models.heal_ref`, which repairs it from the `.installed` marker. (code)

## Verify

```bash
uv run pytest tests/test_first_launch.py tests/test_edge_queue.py tests/test_edge_uploads.py tests/test_brand.py
# 239 passed, about 10 s (run 2026-12-24)
uv run pytest tests/test_api.py -k "trash or undo or preset or prompt or poster or upload"
# 20 passed (run 2026-12-24)
```

These use fake engines and a temporary `ATELIER_HOME`. They do not exercise the real Trash, a real external volume or two real processes: check those by hand when you change them, with a throwaway home.

## Related

- [job-queue-and-engine-lifecycle](./job-queue-and-engine-lifecycle.md), [http-api-and-lan-security](./http-api-and-lan-security.md), [configuration-brand-and-feature-switches](./configuration-brand-and-feature-switches.md), [diagnostics-tools-and-troubleshooting](./diagnostics-tools-and-troubleshooting.md), [setup-testing-and-verify-loop](./setup-testing-and-verify-loop.md)
- `docs/ARCHITECTURE.md`: data folder table. Stale: names the settings folder after the old brand, and describes `logs/` as only failed-job and FaceFusion logs.
- `docs/API.md`: trash, preset and storage routes. Stale: the `server.json` path uses the old folder name and works only where the rename symlink exists.
- `AGENTS.md`: the folder paths under "Run" still use the old name. Trust `atelier/config.py`.
