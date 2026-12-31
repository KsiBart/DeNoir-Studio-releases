# UI screens

> Applies to DeNoir-Studio at 221048e (origin/main), checked 2026-12-25. If the code disagrees with this page, the code wins and the page needs fixing.

## Read this when

- You add or change a control, a job parameter or a result action on Image, Video or Face Swap.
- "Reuse settings", "Try again", "Run again" or "Make the rest" restores or sends the wrong values.
- You add a model, or a model feature that must show or hide controls.
- You change the Gallery, Compare, Extend, the Queue, Models, Monitor, Settings or Avatars.
- You touch anything that deletes, trashes, downloads or hands a result to another screen.
- You change a calculation the browser repeats from Python (size, clip count, extend frame).

## How it works

The UI is plain ES modules with no build step. `atelier/ui/js/app.js` routes on `location.hash` to one view function per screen (`VIEWS`), calls the old root's `cleanup()` and mounts the new one. State comes from `atelier/ui/js/store.js` (`state`, `api`, `subscribe`); the websocket `/api/events` sends the full job list on every connection, then changes.

```
form (module object) --go.onclick--> params --generate()/api.submit--> POST /api/jobs
      ^                                                                    |
      | restore() <-- reuse <-- job.params (plus values the run wrote) <----+
      |
   lives as long as the window        retry: reusable(params) minus RETRY_DROP --> api.submit
```

`views/studio.js` is the shared layout. `studio(kind, controls, {onReuse, onInput, cleanup, look, actions, tile, busy, line, empty, overlay, failure})` gives Image, Video and Face Swap the settings column, stage, live preview, progress card, result toolbar, strip, failed-run card and keys. The same file also holds:

- Hand-offs: `useIn` and `openInStudio` (exported); `handoff`, `upscale`, `removeBg` (internal).
- Result actions and captions: `lightboxActions`, `badge`, `lockCard` (exported); `actionsFor`, `resultActions`, `derivedCaption` (internal).
- Form helpers (exported): `restore`, `reusable`, `RETRY_DROP`, `fit`, `aspectOf`, `modelPicker`, `recentPanel` (recent prompts and presets), `promptChips`, `withStyle`, `withChips`, `avatarPicker`, `makeOnKey`, `generate`.

What each screen adds:

| Screen | Adds |
|---|---|
| Image (`views/image.js`) | Its own model control (`useModel`), one photo well (Edit it = `edit_image`, Redraw it = `image` + `strength`, Pose/Depth = `control` + `control_image`), LoRA rows, style chips, avatars, a missing-model card. |
| Video (`views/video.js`) | Length chips with estimates, start image, Best/Fast, Camera and Motion chips, phase names parsed from `job.stage`, draft preview, a video player, a one-line bar for a clip you are not watching, "Continue clip", "Make the rest". |
| Face Swap (`views/faceswap.js`) | Face and Target wells with samples and a face check (`api.faces`), before/after slider, its own `actions`, `tile`, `busy`, `line`, `empty`, `failure`, and extra keys. |

The other screens have their own view files and do not use `studio()`: `gallery.js`, `compare.js`, `queue.js` (a drawer), `monitor.js`, `models.js`, `settings.js`, `avatars.js`. `extend.js` (`extendButton`) and `enhance.js` (prompt helper) plug into the studio screens. The former shared pages module and the `monitor_layout` setting no longer exist.

### Form to job params

Each studio screen builds `params` by hand inside `go.onclick`. Nothing is derived from the form automatically.

- Image sends only what applies: `image` and `control_image` are nulled for edit or avatar jobs, `strength` only with `image`, `negative_prompt` and `guidance` only when `can()` says the model has them, `shape: "original"` when a picture sets the shape.
- Video sends `frames = seconds * fps + 1`, never `seconds`. Camera and motion chips live in the `hint` object imported from `enhance.js`, not in `form`.
- Face Swap sends `source`, `target`, `enhance`, `source_name`, `target_name`. The names are only labels.
- The server range-checks the numbers listed in `_NUMBERS` (`atelier/server.py`, `_create_job`) and refuses keys starting with `_`. There is no list of allowed keys, so a misspelled parameter is silently ignored.

### Reuse and retry are different paths

- **Reuse** fills the form. `restore(form, params, sizes)` copies only keys that already exist in `form`. A `null` clears a text field (`seed` becomes `""`); a `null` for a number keeps the form's value. It then picks the shape chip.
- **Retry** resends params without touching the form: `reusable(job.params)` minus `RETRY_DROP`. It is used by the failed-run card's "Try again" and "Use Turbo" (`studio()`), the avatar `lockCard`, the Queue's "Try again" and the Monitor (`runAgain`: "Try again" on a failed job keeps `seed`, "Run again" drops it). "Make the rest" (`video.js`) drops `RETRY_DROP`, `shape` and `start_drawn`, adds `rest_of`, and does not call `reusable`. `monitor.js` has its own, shorter copy of `RETRY_DROP`.
- `RETRY_DROP` holds values **written by the run**, not chosen by the user: identity scores, face-lock notes, `extend_note`, `area_note`, `duration`, `favourite`, `long_note`, `kept_clips`, `segments`, and the `strength_changes` mark. The list is not complete: runs also write `low_memory`, `scale_used` and `start_drawn` (see Gotchas). `lockCard` additionally drops `seed` (and, when the app drew the start frame, `image` and `start_drawn`) so a new one is drawn.
- `reusable()` exists because jobs made before 2026-12-20 stored `strength` as the share of the photo **kept**. The server now marks jobs with `strength_changes`; unmarked ones with a start `image` are turned over (`1 - strength`, minimum 0.1) so the slider means "How much changes".

### What a model can do

Views read data from `state.models`; `features`, `fits`, `needs_gb`, `status.state`, `defaults`, `estimate_s`, `clip_seconds`, `single_clip_seconds`.

- `features` (from `atelier/models.py`) decides which controls Image shows (`can()`, `asks()`, `drop()`). The server refuses a job that needs a missing `avatars`, `extend`, `edit`, `image_to_image`, `lora` or `control` feature (`models.unsupported`); it does not refuse `negative_prompt` or `guidance`, so the UI simply does not send them.
- `fits === false` means the Mac cannot hold the model: `kit.tooBig` gives the reason, and it is never the default.
- `status.state === "installed"` gates pickers and buttons. Image switches to an installed model that fits and can do what the form asks, else clears the input and says so.
- Image remembers steps and guidance per model (`useModel`, `guidanceOf`). `modelPicker` (Video, Face Swap) assigns `m.defaults` onto the form when a model is clicked.
- Feature switches come from `atelier/ui/brand/features.json` into `state.features` (`face_swap`, `face_lock`, `avatar_photos`).

### Hard-coded ids and engine names

| Where | Hard-coded |
|---|---|
| `views/studio.js` | `seedvr2-7b` (upscale), `birefnet` (remove background), `qwen-image-2.1` to `qwen-image-2.1-turbo` ("Use Turbo" after a memory error), `facefusion` (face lock switch in `avatarPicker`) |
| `views/image.js` | `qwen-image-2.1` and `-turbo` (`MODEL_WORDS`, first estimate, missing-model card) |
| `views/faceswap.js` | `facefusion` |
| `views/avatars.js` | `facefusion` |
| `views/models.js` | `USED_BY`, `ESSENTIALS`, `ALSO`, `PICTURES` name catalogue ids; thumbnails are `ui/assets/models/<id>.jpg` |
| `views/monitor.js` | `ENGINE` labels for `mlx_image`, `ltx_video`, `facefusion`, `mlx_upscale`, `birefnet` |
| `views/queue.js` | the pattern `/turbo/` scales a time estimate |

`tests/test_fits.py` forbids the Z-Image Turbo and FLUX.2 klein ids in `models.js`, `image.js`, `video.js`, `studio.js`: use features.

### Calculations repeated from Python

| Browser | Python source | What |
|---|---|---|
| `fit()` in `studio.js` | `engines.fit`, `engines.GRID` | size for "Original" shape; the server recomputes it |
| `clipsOf()` in `video.js` | `long_video.is_long` / `plan`, `engines.overlap` | "Joined from n clips"; overlap = `max(1, round(fps/8))*8+1` |
| `LENGTHS` in `video.js` | `long_video.LONGEST_SECONDS` (90) | length chips |
| `frameOf()`, `MARGIN` in `extend.js` | `outpaint.canvas`, `outpaint.MARGIN` | extend preview frame |
| `MAX_TEAM` in `store.js`, `MAX_PHOTOS` in `avatars.js` | `avatars.MAX_TEAM`, `avatars.MAX_REFS` | 3 people, 4 photos |
| `MAX_PROMPT` in `enhance.js` | `prompt_helper.MAX_PROMPT` | 4000 characters |

No test compares these pairs. Change both sides together (`tests/test_api.py` checks only the Python `long_video.plan` / `engines.overlap`). Other API clients may hold their own copies.

### Runs in the strip and the Gallery

- One job is one tile. A run of several pictures is a stack with a count and, when finished, a "Compare n" button. The strip shows the newest 40 jobs of the screen (`screenOf` maps upscale and cut-out to Image, avatar to Avatars).
- While an image job runs (model loaded), the live preview is the last slide and the stage follows it until you move away; when it finishes, the stage lands on the finished picture. A running video shows its draft frame or start image instead (`busyStage` in `video.js`). A waiting run is a tile "Waiting #n" (on Face Swap: "Queued").
- A stopped run keeps its finished outputs. Only a long video stopped early (its `long_note` starts with "Stopped") gets a "Stopped" badge. A failed run with no output is a "Didn't finish" tile with its card; "Stopped…" errors are not failures.
- The Gallery lists `done` and `cancelled` jobs that have outputs, plus running and queued placeholders (not under Favourites).
- `app.js` marks a tab with a spinner while its job runs and a dot when one finished elsewhere (red after a failure); progress and the queue sit at the bottom of the sidebar.
- A failed run's card belongs to its own tile, never over an earlier good picture: "Didn't finish", cause, Try again, the job's own way out (`errorCard`, `friendlyError`), Open Monitor. A user's own stop says "Stopped", with no red card or toast.
- Download copies the file through a native save dialog (app window only; one file: the panel asks before replacing; several: never over an existing file). The original stays in the Gallery.
- Every output has an index. A file is `<job id>.<ext>`, then `<job id>-1`, `-2`; its seed is the run's seed + n (`nth()`; not for extends).

### Starting a new job from a result

| Action | What happens |
|---|---|
| Use in Face Swap, Animate, Edit, Refine | `useIn` calls `POST /api/jobs/{id}/use?index=` (the server copies the file into uploads), then opens the screen. Animate sets `image` and the "Original" shape and leaves Video's prompt box as it was; Refine sets `image`, `strength` 0.55, the old prompt and size; Edit sets `edit_image` with an empty prompt; Face Swap sets `target`. |
| Upscale ×2/×4, Remove background | `useResult`, then submit `upscale` / `remove_background` with `image` (the upload name). Starts at once; you stay on the screen. |
| Extend | Panel in `extend.js`. Uses the first **installed** model with feature `extend`, not the Image screen's model. Sends `{image, extend: {shape}, prompt, source_prompt}`. |
| Edit area | Editor in `area.js`: the picture on the stage becomes the thing you mark, the panel docks like Extend's. A change goes to the quickest installed model with `area`, *Background* marks everything but the subject (`{background: true}`) and turns Remove it off; a removal goes to the first with `area_remove` (then the typed text is not sent), else to the change model with the text as the thing's name. Sends `{image, area: {mask, remove?}, prompt, count, source_prompt}`. |
| Continue clip | `api.frameOf(jobId, index, "last" or seconds)`, then a new video from that frame. It does not join onto the old file. |
| Make the rest | The same call for the picture shown while it runs, and `params.rest_of` = the stopped job's id: the server goes on from its last second and its faces. A video of its own, not joined onto the old file. |
| Reuse settings, Gallery "Open in <screen>" | Fill the form; overwrites an unsent draft. |

Upscales, cut-outs, extends and area edits are "derived": Image's result toolbar offers no "Reuse settings" for them, and Image's `reuse` returns early for them.

**Hold for original** (`holdOriginal` in `studio.js`): over a result made from another picture (area edit, edit, upscale, cut-out) the stage shows the picture before while the button or M is held. While such a job waits or runs, its source stays on the stage (`workFrame`).

### Trash, undo, Compare

`api.trash(id, indices)` moves files to the macOS Trash and returns an undo token for `api.untrash` (tokens live only while the app runs). Queued or running jobs are refused. How much goes depends on where you act:

| Where | Files moved |
|---|---|
| Result toolbar, strip ⌘⌫, large view ⌘⌫ (also from the Gallery) | one output (`kit.trashResult(job, index)`) |
| Gallery tile menu, Info, grid ⌘⌫ | **every** output of the run (`trashRun`), even though Info shows one file; the label says "Move N images to Trash" |
| Gallery selection bar | every output of every picked run |
| Compare "Move the other N to Trash" | every output not marked Keep; the run also becomes a favourite |

`api.remove` (`DELETE /api/jobs/{id}`) erases for good. The only live use for jobs in the UI is Video's `removeRun` for a failed run without files (button labelled "Move to Trash"; the call is delayed 8.2 s so it can be undone). `ui.deleteButton` also erases and has no caller; do not revive it.

### What survives a change of screen or model

- `form` in `image.js`, `video.js`, `faceswap.js` is a module object: it survives screen switches and is lost when the window reloads. It is not saved to disk. Video's chip state (`hint`) is the same.
- Changing the Image model clears or moves what the new model cannot use (LoRAs, avatars, edit photo to redraw, control) and says so. "Things to avoid" and guidance stay in the form, hidden.
- A click on a strip tile calls `onReuse`, so it **overwrites the form** with that job's settings (Image ignores derived results).
- Saved user preferences belong in app settings, not browser storage: the port can differ between launches (first free from 7860) and storage is per port. (`localStorage` holds only disposable state: Gallery tile size, Info panel and last-seen time, and the measured download speed in `models.js`.)

## Map

| Path | Responsibility | Touch it when |
|---|---|---|
| `atelier/ui/js/views/studio.js` | shared layout, actions, reuse/retry helpers | anything common to Image, Video, Face Swap |
| `atelier/ui/js/views/image.js` | Image form | image parameters, model features, LoRA |
| `atelier/ui/js/views/video.js` | Video form | video parameters, length, clips |
| `atelier/ui/js/views/faceswap.js` | Face Swap form | swap inputs and results |
| `atelier/ui/js/views/gallery.js` | all results, Info, selection, bulk actions | listing, filtering, trash from Gallery |
| `atelier/ui/js/views/compare.js` | run side by side | keep-or-drop |
| `atelier/ui/js/views/extend.js`, `area.js`, `enhance.js` | Extend panel, Edit area, prompt helper | those features |
| `atelier/ui/js/views/queue.js`, `monitor.js` | queue drawer, system monitor and job table | waiting order, retry, job rows |
| `atelier/ui/js/views/models.js`, `settings.js`, `avatars.js` | Models, Settings, Avatars | downloads, settings, avatars |
| `atelier/ui/js/store.js` | state, `api`, `screenOf`, `jobsOf` | a new route or job kind |
| `atelier/ui/js/ui.js`, `kit.js` | `h()`, drop zones, lightbox; buttons, menus, errors, `fmt`, `trashResult` | see [ui-shell-kit-and-design-system](./ui-shell-kit-and-design-system.md) |
| `atelier/ui/assets/samples/` + `index.json` | example inputs, tagged `face`, `target`, `start`, `scene` | adding examples |
| `atelier/ui/style.css` | all styles | layout |

## Invariants

1. **Strength is converted once.** Every path that reads an image job's recorded params goes through `reusable()`. Break: an old redraw changes the opposite amount. Check: `uv run pytest tests/test_feature_gates.py`.
2. **Run-written params never go into a new job.** Add each to `RETRY_DROP` in `studio.js` **and** in `monitor.js`. Break: a new job carries old notes. Check: `grep -n "RETRY_DROP =" atelier/ui/js/views/*.js` and compare the two lists (no test compares them; today `monitor.js` lacks `long_note`, `kept_clips`, `segments`).
3. **Every action on one output takes `(job, index)`.** (The Gallery tile menu's hand-offs and "Open in" use the first output by design of `tileMenu`.) Break: only the first picture of a run is used. Check: `grep -n "outputs\[0\]" atelier/ui/js/views/*.js` and judge each hit.
4. **Actions send an uploaded file name, not a job id.** Call `api.useResult` first. Break: 400 "upload not found" although API tests pass. Check: press the button.
5. **Delete of a result means Move to Trash with Undo**, and the label states the number of files when more than one goes. (Video's `removeRun`, for a run with no files, is the exception: see above.) Break: files are lost. Check: act on a 3-picture run and count what left the Gallery.
6. **Do not rebuild what plays on a progress tick.** `studio.js` keys shown media and the toolbar; Gallery and Monitor compare a key first. Break: videos restart, focus is lost. Check: play a video while another job runs.
7. **Offer only what the model can do**, from `features`, and say why otherwise. Check: `uv run pytest tests/test_fits.py tests/test_feature_gates.py`.
8. **Each screen draws with no results and no settings folder** (`EMPTY[kind] || ["", ""]`). Break: blank screen. Check: start with an empty `ATELIER_HOME` and open every tab.
9. **`el.onX = ...` handlers must not return `false`.** Write `{ if (...) go(); }`. `h()` props use `addEventListener` and are not affected. Break: keys or clicks are cancelled.
10. **Never put empty values into native `append` / `replaceChildren`** (they print "false"). Use `h()` or `.filter(Boolean)`; write `length > 0 &&`, not `length &&`.
11. **Videos never autoplay or loop.** A still `<video>` uses `#t=0.1`; a video tile uses the poster route.
12. **Module imports are circular.** Use imported names only inside functions, never at load time.
13. **Use the kit's wording and order:** "Waiting #n" counts waiting jobs only; "Stop" stops a job, "Cancel" closes a dialog; order is open large, hand-offs, Favourite, Download, Finder, Trash last and apart; at most one primary per view; a disabled control says why in visible text; numbers and dates come from `fmt` (disk decimal, memory binary).
14. **Smallest window is 1024x680** (`atelier/app.py`). Grid children need `min-width: 0` or `minmax(0, 1fr)`.
15. **Examples are generated and fictional** (`NOTICE.md`) **and carry no product name in the picture.** Look at the originals, not thumbnails.
16. **Say "Improve prompt"**; only the user's "Use improved" writes into the box, with Undo that does not discard later edits.

## Recipes

### Add a parameter from control to reuse (Image; same shape elsewhere)

1. Add the key with its default to `form` in the screen file. Without this `restore` drops it.
2. Add the control; it writes `form[key]`. In `image.js`, hide it for models that cannot use it (`can()`). If it needs a new model feature, add it to the `Model(...)` entries' `features` in `atelier/models.py` (plus `unsupported()` and `_ASKS` if the server must refuse it) and handle `asks()` / `drop()` in `image.js`.
3. Add it to the `params` object in `go.onclick`.
4. Validate it in `atelier/server.py`: a number goes into `_NUMBERS` with its range (also into `_FRACTIONS` if it may be a non-integer); anything else needs a check in `_create_job`. Read it in the engine from `job.params`.
5. Reuse: if old jobs lack the key and must get a default rather than keep what is in the form, add that default to the object the screen's `reuse` (`image.js`, `video.js`; `onReuse` in `faceswap.js`) passes to `restore`. If the unit differs (video `frames` to `seconds`), convert there.
6. Saved presets (Image and Video only): add it to `settings()` in the screen's `recentPanel` call. Hand-offs: reset it in `onInput` if a new input should not inherit it.
7. If the run writes the key back, add it to both `RETRY_DROP` lists (`studio.js`, `monitor.js`).
8. Show it if users need it: the `caption` built in `resultActions` (`studio.js`; Video's `caption` in `video.js`), Info rows in `gallery.js`.
9. Expose it in `atelier/mcp_server.py` if agents should set it.

Done when: submit a job, change the control, press "Reuse settings" and see the old value; "Try again" on a failed one sends it; `node --check` passes.

### Add a result action

1. Add it to `actionsFor` in `studio.js` with `(job, index)`.
2. Place it in `resultActions` and `lightboxActions` (the large view and the Gallery Info pane use the latter). Video has its own list (`clipActions` in `video.js`), Face Swap too (`actions` in `faceswap.js`), and the Gallery tile menu is `tileMenu` in `gallery.js`.
3. To start a job, call `api.useResult` first.

Done when: on picture 2 of a 3-picture run the button acts on picture 2 in the result toolbar, the large view and the Gallery Info pane (the Gallery tile menu acts on picture 1).

### Change a repeated calculation

1. Change the Python source and the browser copy from the table above in one commit.
2. Update `docs/ARCHITECTURE.md` if it states the rule.

Done when: the number shown before Generate matches the finished job (size, "Joined from n clips", extend frame).

### Add a setting

1. In `atelier/config.py`, add the key to `DEFAULT_SETTINGS` (also `CHOICES` for a fixed list, `RESTART_KEYS` if applied at start), add a range check in `save_settings` if needed; read it with `config.settings()[key]`.
2. Add the control in `views/settings.js`.

Done when: the row shows "Saved" and the value survives a restart. Details: [configuration-brand-and-feature-switches](./configuration-brand-and-feature-switches.md).

### Check a UI change by hand

1. Copy JS files to `.mjs` and run `node --check` (see Verify). Do not import UI modules in Node without stubs: they run browser code and hang; use the [smoke import with stubs](./ui-shell-kit-and-design-system.md#verify).
2. Run the server with a scratch `ATELIER_HOME`; reload the page after a CSS change (responses are `no-cache`, an open page is not).
3. Layout: a browser, at 1024x680, 1280x800 and default, both themes, with real long and short text (include the "Waiting #n" label).
4. Typing, focus, keys, dialogs, previews, video stills: the native window, through the buttons. Use a test server, never a window someone is typing in.

Done when: each changed button does its job by click and by key.

## Gotchas

- "Run again" in the Monitor on a stopped long video sends the old `long_note` and `kept_clips`; `long_video.run` does not clear them, so a complete re-run can still read "Stopped" -> `monitor.js` has its own shorter `RETRY_DROP` -> add the missing names there. Keep a literal `RETRY_DROP = [...]` with `strength_changes` in `monitor.js`, or change `tests/test_feature_gates.py` with it (it reads that line). (code, not run)
- A retry or "Run again" of a low-memory job sends `low_memory: true` back; the engines only ever set it, so the new run stays labelled low-memory even if it was not -> it is in neither `RETRY_DROP` list. (code, not run)
- "Animate in Video" on a Face Swap or upscale result shows a square size under Generate: those jobs record no `width`/`height`, so `useIn` passes aspect 1. The job itself is sent with `shape: "original"` and the server sizes it from the picture. (code, not run)
- A retry once missed `face_lock_notes` -> the same duplicated list -> change both copies. (unverified, from session 2026-12-05)
- Pressing a strip tile loses the typed draft -> tile click calls `onReuse` -> expected today; do not add state to `form` that must survive it. (code)
- A new parameter is not restored by reuse -> key missing from `form` -> add it. (code)
- A picture run that failed after saving some images shows in the strip but not in the Gallery -> Gallery `finished` takes only `done` and `cancelled`, while the engine appends outputs as it goes. (code, not run)
- Typing or pasting a Hugging Face token in Settings is likely cancelled -> `token.onkeydown = (e) => e.key === "Enter" && signIn()` in `settings.js` returns `false` for other keys -> add braces. (code, not run)
- Prompt box could not be typed into; video controls ignored clicks -> handler returned `false` -> invariant 9. (session 2026-12-03; the fix is in the code)
- Face Swap, or all studio screens, blank on an empty history -> missing fallback -> invariant 8. (session 2026-12-05; the fix is in the code)
- Upscale always failed with 400 -> job id sent as input -> invariant 4. (session 2026-12-04; the fix is in the code)
- A video on the stage restarted every second; Gallery ran out of media players; a confirm button reset -> rebuild on progress -> patch text in place. (unverified, from session 2026-12-04)
- Previews tiny (about 100x74) in the window only -> WebKit reuses the thumbnail decode -> the large view keeps its own URL (`?view` in `ui.media`). (session 2026-12-03; the fix is in the code)
- Blank video thumbnail -> a paused video draws no frame -> `#t=0.1` or the poster. Stage sizing uses container units because percent heights do not resolve there. (session 2026-12-03; the fix is in the code)
- Selected tile outline clipped -> horizontal scroller -> keep the strip's top padding in `style.css`. (code)
- The waiting-video line was cut twice -> test left out the "Waiting #n" label -> container queries at 660 and 560 px, `pre-wrap`, separator dot kept with the upper line; not checked in WebKit for the last step. (session 2026-12-06; the fix is in the code)
- A long job name pushed the sidebar card over the controls -> grid column without `minmax(0, 1fr)`. (unverified, from session 2026-12-05)
- ⌘R, ⌘↑, ⌘⌫ dead after clicking a tile -> the strip's arrow handler took combinations -> `rovingFocus` ignores modifier keys; keep it so. (session 2026-12-05; the fix is in the code)
- Focus lost after an action, or Stop acted on the running job while a waiting one was selected -> rebuilt toolbar / wrong job -> return focus to the same control, pass the selected job. Arrow keys must select in option groups; an action that fills a field in a closed section opens it. (unverified, from session 2026-12-05)
- ⌘↩ did not work or unticked a Gallery-picker tile -> `makeOnKey` is off while a dialog, menu, large view or Extend is open; the picker stops the event itself. (code)
- Only one of several dropped photos arrived -> the drop's file list empties after the first `await` -> `files = [...files]`. (session 2026-12-20; the fix is in the code)
- A damaged or renamed file failed only at Generate -> `ui.refuseFile` checks when picked (HEIC, TIFF, AVIF are left to the server). (code)
- Picking from the Gallery for an input goes through `/use` with job id and index; the link is hidden while the Gallery is empty. (code)
- Z-Image Turbo shows no live preview; a pose or depth job shows the guide picture labelled "Live preview" -> only Qwen models send step previews; 404s on the preview route are harmless. (unverified, from session 2026-12-24)
- Video's live preview is the half-size draft in Best mode; errors in it are swallowed. (code)
- "How closely to follow" (pose, depth) is limited to 0.5-1, default 0.8: lower loses the pose. A full-strength LoRA with it can look muddy, hence the "try 0.60" hint. (unverified, from session 2026-12-24)
- "Original" shape: the whole size is scaled to the grid, not one side; the server applies it too when no size is sent. (code)
- With a start image the video prompt may be empty (`engines.STILL_MOTION`); without one Generate is off. (code)
- Style chips change the sent prompt, not the box (`plainPrompt` strips style, motion and camera for display); "softbox lighting" drew a lamp into a scene -> try a suffix on real pictures first. (unverified, from session 2026-12-05)
- Camera and motion chips appear in Video's composer only with the prompt helper off; with it on they are `hint` to the helper. (code)
- Command-E opens Improve prompt; it is off for photo edits and past 4000 characters, with the reason shown. (code)
- LoRA without its trigger phrase barely shows -> trigger chips put the phrase first; a reused job says which LoRA files are gone. (unverified, from session 2026-12-20)
- Video length is one chip row up to 1 min 30 s; a reused unusual length adds its own chip. A stopped long video keeps `duration` = kept length, a "Stopped" badge and "Make the rest · n clips". (code)
- A video from a cut-out sits on white and upscaling keeps transparency; this is intended. (code)
- Try chips come from `atelier/prompts.json` merged with the user's `prompts.json` (user entries first, broken ones skipped). (code)
- An upscale is a result of its own with a badge `Upscaled ×n`; n is `scale_used`, which can be lower than asked (long side capped at 4096 px). Its caption reads the size from the output file. (code)
- Improve prompt: closing the card aborts the request; keep it so, unfinished requests once stalled the app. (unverified, from session 2026-12-05)
- The Extend panel is limited to the window width (`max-width: calc(100vw - 16px)`); it once reached past the picture. (unverified, from session 2026-12-05)
- The face-lock card's "Try again" on an avatar video draws a new start frame only if the app drew the first one; the other retries and "Reuse settings" keep the old frame. (code)
- Avatar photos: the result is a draft until "Keep <name>" (`api.acceptAvatar`); a photo draft offers "Cut out again", not "Try again"; only photos showing the person count toward 4. (code)
- Settings must not wait for the network: the Hugging Face card fills in alone; folder changes apply after restart. (code)
- Models: a model the Mac cannot hold shows why and cannot be ticked; old version files are removed only on click. (code)
- Monitor job table shows 50 rows and hides the actions column only when no row has an action. (code)
- Looks wrong, is intended: Info puts "Seed · steps" on one line; hidden toasts stay in the page; Compare marks keepers pink (violet is focus and selection only); changing that is a visible design change. (unverified, from session 2026-12-20)
- Known small issues, not re-checked in a running app: "Edit in Image" from a Face Swap result shows the newest Image result on the stage; Video has no ⌘↑; identical upload names give identical captions; `style.css` repeats the switch focus rule. Not clicked in the native window: Models > Install for control weights, "Reuse settings" with pose or depth, the Avatars "Add photos" link. (unverified, from session 2026-12-24)
- Do not put `//` comments in the middle of a multi-line call: one swallowed a button's options. (unverified, from session 2026-12-06)
- keep it this way: floating controls stay out of the large view's details panel (an arrow once covered its delete button). (unverified, from session notes)
- keep it this way: bundled thumbnails and samples were repainted to remove a product name; check any replacement by eye. (unverified, from session notes)

## Verify

```
# syntax of every UI module (no browser needed)
d=$(mktemp -d); for f in atelier/ui/js/*.js atelier/ui/js/views/*.js; do cp "$f" "$d/$(basename "$f" .js).mjs"; node --check "$d/$(basename "$f" .js).mjs" || echo FAIL "$f"; done
```
Expected: no `FAIL` line (checked at 221048e).

```
uv run pytest tests/test_feature_gates.py tests/test_fits.py tests/test_loras.py tests/test_first_launch.py tests/test_brand.py
ATELIER_HOME=/tmp/atelier-dev uv run python -m atelier.app --server    # UI at http://127.0.0.1:7860 (or the next free port)
```
Expected: tests pass; every tab draws. There are no browser tests: these tests read JavaScript as text or run small helpers in Node (without Node those return early and count as passed), so a pass does not show that a screen works. Follow "Check a UI change by hand". Stop the server you started.

## Related

- [ui-shell-kit-and-design-system](./ui-shell-kit-and-design-system.md): shell, `h()`, kit, styles.
- [http-api-and-lan-security](./http-api-and-lan-security.md): routes and validation.
- [job-queue-and-engine-lifecycle](./job-queue-and-engine-lifecycle.md): job states, trash, previews.
- [image-engine-and-loras](./image-engine-and-loras.md), [image-tools-extend-control-upscale-cutout](./image-tools-extend-control-upscale-cutout.md), [video-engine-and-long-video](./video-engine-and-long-video.md), [avatars-and-face-swap](./avatars-and-face-swap.md)
- [model-catalog-and-downloads](./model-catalog-and-downloads.md), [configuration-brand-and-feature-switches](./configuration-brand-and-feature-switches.md), [mcp-server-and-prompt-helper](./mcp-server-and-prompt-helper.md), [setup-testing-and-verify-loop](./setup-testing-and-verify-loop.md)
- `docs/ARCHITECTURE.md` describes the view files (row `atelier/ui/js/views/*.js`). One stale wording: its prompt helper paragraph says "Use enhanced"; the button in `enhance.js` is "Use improved".
