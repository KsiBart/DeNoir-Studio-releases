# UI shell, shared kit and design system

> Applies to DeNoir-Studio at 221048e (origin/main), checked 2026-12-24. If the code disagrees with this page, the code wins and the page needs fixing.

## Read this when

- You add or remove a screen, a nav link or a job kind.
- You add or change a button, menu, dialog, card, status line, empty state or error message.
- You touch `style.css`, a colour token, a theme or a breakpoint.
- The window is blank after a change, or shows "null", "false" or "[object HTMLElement]".
- Keys stop working, typing is cancelled, or focus jumps away after an action.
- A layout breaks in a narrow window, or looks right in Chrome and wrong in the app.
- You finished a visible change and need to know what else must be updated.

The logic of single screens is in [ui-screens](./ui-screens.md).

## How it works

A no-build UI: plain ES modules served as static files by `atelier/server.py` (the `ui` mount) into a pywebview (WebKit) window. UI files are sent with `Cache-Control: no-cache` (`_revalidate_ui`) because WebKit kept serving old scripts.

**Shell.** `atelier/ui/index.html` holds the sidebar (brand, `<nav>`, `#mini-monitor`), `<main id="view">`, `#crash` and `#toast`. `body` is a grid `224px minmax(0, 1fr)`; `main` is `overflow: hidden`, so each view scrolls itself (`.studio` or `.page`).

**Routing** (`js/app.js`, `route`). The URL hash picks an entry of `VIEWS`; an unknown hash falls back to the `start_view` setting, then `image`. `route` calls `main.firstChild.cleanup()` (if set), then `main.replaceChildren(VIEWS[name]())`. A view is a function that returns one element. Every navigation builds the screen afresh, so what must survive lives at module level (for example `form` in `views/faceswap.js`).

**State** (`js/store.js`). One mutable object `state`: `models`, `avatars`, `jobs` (a Map by id), `system`, `history`, `settings`, `updates`, `brand`, `waiting` (queued ids in run order); `boot` adds `features`. `subscribe(fn)` returns an unsubscribe function. `emit` is private and synchronous; every listener gets every event and filters:

| event passed to the listener | emitted when |
|---|---|
| `"models"` | `api.models()` answered |
| `"jobs"` | any change of `state.jobs` |
| `"queue"` | the waiting order was read or changed |
| `"settings"` / `"updates"` / `"avatars"` | the matching `api` call answered |
| `"system"` | a monitor sample (`history` or `system` websocket message) |
| `{ finished: job }` | a job left `running` (live message, or a newer full list) |

Change `state` through `api.*` in `store.js`, which emits for you.

**Websocket** (`connect`, `/api/events`). On every connect the server starts listening, sends the monitor history, then all jobs (one `history` and one `jobs` message), then live `job`, `deleted` and `system` messages, so a reconnect needs no extra request. A closed socket reconnects after 1 s; ten seconds of silence also reconnects. Known small gap, from reading the code: an event queued before the snapshot is replayed after it, so a job can briefly step back. Model downloads are not pushed: `store.js` polls `api.models()` every 1.5 s while one runs.

```
boot(): brand.json, features.json, models/jobs/settings/updates/avatars -> connect()  ->  then route()
websocket / api.*  ->  state  ->  emit  ->  subscribers patch the DOM
location.hash      ->  route  ->  old.cleanup()  ->  VIEWS[name]()
```

**Helpers.** `js/ui.js`: `h`, `toast`, `dropZone`, `media`, `mediaUrl`, `downloadButton`, `pickFromGallery`, `galleryLink`, `chooseLine`, `slider`, `lightbox`, `refuseFile`. `js/kit.js`: the shared UX kit; its header comment documents each helper, so read it first. CSS for the kit starts at the "UX kit" comment in `style.css`, but later blocks refine it.

**Import cycles.** `ui.js` imports `kit.js` and `views/studio.js`; `kit.js` imports `ui.js`; views import each other. ES modules allow this: function declarations are usable at once, while `const` / `let` exports (for example `fmt`, `ICONS`, `icon`, `kindLabel`, `modelName` in the kit; `pct`, `isVideo`, `mediaUrl`, `duration`, `hasGallery` in `ui.js`) throw until their module body has run. `store.js` imports nothing and runs first, so its exports are always ready. Because `app.js` imports `kit.js` first, the evaluation order at this commit is: `store`, then `settings`, `enhance`, `image`, `queue`, `video`, `compare`, `gallery`, `avatars`, `extend`, `studio`, then `ui`, `kit`, then `faceswap`, `monitor`, `models`, `app`. So most views run **before** `ui.js` and `kit.js` do. `views/faceswap.js` calls `button()` at top level and works only because no module in the cycle imports it.

**Theme.** `:root` in `style.css` is dark. `applyTheme` (`store.js`) sets `<html data-theme="dark|light">` from the `theme` setting, or removes it for `system`, where `@media (prefers-color-scheme: light)` decides.

## Map

| path | responsibility | touch it when |
|---|---|---|
| `atelier/ui/index.html` | shell, nav links and their duotone icons, toast and crash nodes | adding a screen |
| `atelier/ui/js/app.js` | `VIEWS`, `route`, nav spinners and dots, sidebar monitor, crash note | adding a screen or job kind |
| `atelier/ui/js/store.js` | `state`, `subscribe`, `api`, websocket, `screenOf`, theme, `boot` | new endpoint, event or job kind |
| `atelier/ui/js/kit.js` | buttons, menus, sheets, pills, empty states, errors, formats, keyboard, player | any shared look or behaviour |
| `atelier/ui/js/ui.js` | `h`, toast, inputs, Gallery picker, large view | DOM basics, lightbox |
| `atelier/ui/js/views/` | one file per screen; `studio.js` is the shared layout of Image, Video and Face Swap | see [ui-screens](./ui-screens.md) |
| `atelier/ui/style.css` | tokens, then all styles, later blocks overriding earlier ones | any visual change |
| `atelier/ui/brand/` | name, logo, feature switches | see [configuration](./configuration-brand-and-feature-switches.md) |
| `atelier/ui/assets/` | model thumbnails and example inputs (`samples/index.json`) | new model or example |

## Invariants

1. **At module top level, do not read a `const` or `let` imported from `ui.js`, `kit.js` or a view, and do not call a function that does.** Put it inside the view function. Breaks: `ReferenceError` while loading, blank window. Check: the smoke import in Verify.
2. **Every view that subscribes, sets a timer or observer, listens on `document` / `window`, or appends to `document.body` sets `root.cleanup` to undo all of it.** When wrapping a view that already has one, call the old one too (see `views/faceswap.js`). Breaks: duplicate key handlers, orphan dialogs, players still running. Check: `grep -rn "cleanup" atelier/ui/js`.
3. **Every key of `KINDS` in `app.js` has a matching `nav a[data-view]`.** `activity()` calls `.classList` on it without a null check. Check: compare with `index.html`.
4. **Build shared controls from the kit** (table under Recipes). Use `.bt-*` via `button()`; `.btn` is the older class, still used in `views/queue.js` and `views/studio.js`. Check: `grep -rn '"btn' atelier/ui/js` must not grow.
5. **Button rules** (`kit.js` header): `make` only for the job-starting button; at most one `primary` per view, card or sheet; `danger` is red text, never filled, last and apart; a disabled control says why in visible text; "Stop" (`stopButton`) stops a job, "Cancel" only closes a dialog. Action order everywhere: Open large, hand-offs, Favourite, Download, Show in Finder, Move to Trash (`actionsFor` / `resultActions` in `views/studio.js`).
6. **Removing a result means Move to Trash with Undo** (`trashResult`). Ask with `confirmSheet` only for things that are not files. `ui.deleteButton` (permanent, two clicks) has no caller; do not revive it. One exception exists, do not copy it: `removeRun` in `views/video.js` (removing a video run that didn't finish) says "Moved to the Trash" but calls `api.remove` 8.2 s later, which deletes the job and any output files for good.
7. **Patch the page on progress, do not rebuild it.** Rebuild a list only when its set of items changes (the sidebar monitor `mm` is built once and patched). Breaks: videos restart every second, "too many media players", focus and half-made clicks are lost.
8. **A video never plays or loops by itself** (owner, 2026-12-06). Use `media()` and `player()`; no `autoplay`, no `loop`.
9. **First paint waits for local data only.** `boot` awaits local calls; anything that needs the network loads after the screen is drawn (`api.hf()` in `views/settings.js`). A rejected call inside `boot` leaves the window blank.
10. **Status words and numbers come from one place:** `pill`, `statusText` (use it for new status lines; `views/video.js`, `views/avatars.js`, `views/monitor.js` and `app.js` also parse `job.stage` for their own progress displays, so a changed stage string must be checked with `grep -rn "\.stage\b" atelier/ui/js`), `waitingIndex` ("Waiting #n" counts waiting jobs only), `queueLine`, `fmt`. Disk sizes are decimal, memory binary. Do not format by hand.
11. **Sentences meant for users start with a capital letter.** `friendlyError` treats lowercase-first text, `XError:` prefixes and hex addresses as technical and replaces them with "Something went wrong". This also hides server texts in the `key: message` form, except the photo fields that `plainDetail` in `store.js` (`FIELDS`) rewords first (see [http-api](./http-api-and-lan-security.md)).
12. **Colour meaning** (`:root` in `style.css`):
    - `--primary` / `--on-primary`: the one filled violet primary button.
    - `--make`: gradient, job-starting button only.
    - `--keep` / `--on-keep`: kept or favourite, filled. `--keep-ring` (pink): rings and icons only, never under text. Pink for keepers is deliberate even where a design board shows violet.
    - `--run` (blue): running pills, spinner, running tile. `--run-fill`: running fill under white text, same in both themes.
    - `--accent` / `--focus` (violet): selection and focus. Do not use violet for running or kept.
    - `--ok`, `--warn`, `--err`: success, waiting for memory or caution, failure and destructive text.
    - `--accent-grad`: progress bars and the active nav marker. `--accent-2`: the "news" dot and "new" tag (also the external-drive icon in Settings).
    - Surfaces: `--bg`, `--panel`, `--panel-2`, `--border`, `--text`, `--muted`, `--tile-edge`, plus `--radius` and `--font`.
13. **A token or light-only override is written twice:** in `@media (prefers-color-scheme: light) { :root:not([data-theme="dark"]) ... }` and in `:root[data-theme="light"]`. Breaks: one of "System on a light Mac" or "Light" looks wrong. The same pairs exist for single rules (`.q-cancel-all`, `.settings-link .tag.new`, `.vseg button.on`, the Compare and Gallery dimming). Check: choose each theme in Settings. Light colours need 4.5:1 on white (`#a78bfa` is 2.7:1, hence `#6d28d9`).
14. **Hex colours repeated outside the tokens** must follow a palette change: the gradient in `app.js` (`mm-grad`); in `style.css` `nav a.active::before`, the Gallery hearts (`.g-fav`, `.g-heart`, `.g-bb`), the pink shadows of `.bt-make` and `.btn.primary.make` (`#ec4899` with alpha) and `.pl-btn:focus-visible`; and `MEM_COLORS`, `ENGINE_COLORS` and the graph gradient in `views/monitor.js`. Check: `grep -rnE "#8b5cf6|#a78bfa|#ec4899" atelier/ui`.
15. **The smallest window is 1024x680** (`min_size` in `atelier/app.py`; default 1440x920). Check widths 1024, 1180, 1279, 1280 and 1440, and heights 680, 800 and 920. Faults seen only below 1024 px do not count.
16. **Sidebar width 224 px is repeated** in `body`, `.compare` (`inset`), `.crash` (`left`) and `dialog.sheet.av-view`. Change all (`grep -n "224" atelier/ui/style.css`), and check `body:has(.lightbox) .toast` (380 px) if the 360 px lightbox panel changes.
17. **The product name is never typed in code;** use `brandName()` in the UI (`config.DISPLAY_NAME` in Python). Check: `uv run pytest tests/test_brand.py`.
18. **Every visible or behavioural change also updates the design canvas** (`AGENTS.md`, "Rules"; recipe below).

## Recipes

### Which kit component to use

| need | use |
|---|---|
| button | `button(kind, label, opts)`; icon only: label `""` plus `title` |
| the composer's Generate / Swap | `button("make", ..., { kbd: "⌘↩" })` inside `makeRow`, reason through `row.setReason` |
| ⋯ menu / right-click | `moreMenu(items, { trash, remove })`, `contextMenu(el, btn)`, `openMenu(anchor, items)` |
| confirmation | `confirmSheet({ title, text, ok, danger })` (Cancel gets focus). Not `window.confirm` |
| result actions | `resultToolbar(job, ...)` |
| failed job | `errorCard(job, { onRetry, extra })` on the failed run's own tile; `didntFinish` / `failedToast` elsewhere |
| error text | `friendlyError(e).reason` in a `toast(..., true)` |
| empty state | `emptyState({ icon, title, text, actions })` (two actions at most, first is primary) |
| model not installed | `missingModel({ screen, model })` |
| card | `card(...)` is the kit helper, but it has no caller at this commit; Settings and Monitor use the `.card` class, Avatars builds its own. Match the screen you are in |
| status, pills, switches, saved, close | `statusLine`, `pill`, `switchRow`, `savedTick`, `closeEsc` |
| photo input | `dropZone` or `chooseLine` / `galleryLink` |

Done when: no new copy of a kit behaviour exists and the header comment of `kit.js` still describes what you changed.

### Add a screen

1. Create `atelier/ui/js/views/<name>.js` exporting `<name>View()`, returning one element with class `page` or `studio`, with `root.cleanup` (invariant 2).
2. In `app.js`, import it and add it to `VIEWS`.
3. In `index.html`, add `<a href="#<name>" data-view="<name>">` with an inline SVG (`.ac` parts take the accent).
4. To offer it as a start screen, add its name to `CHOICES["start_view"]` in `atelier/config.py` and its shown label to the label map at the top of `atelier/ui/js/views/settings.js` (next to `gallery: "Gallery"`).
5. If jobs run there, do the next recipe as well.
6. Update `docs/ARCHITECTURE.md` and the design canvas.

Done when: the nav link opens the screen, gets the active marker, leaving and returning twice leaves no duplicate behaviour, and the smoke import passes.

### Add a job kind

Server side is in [job-queue](./job-queue-and-engine-lifecycle.md). In the UI:

1. `screenOf` in `store.js`: map the kind to an existing screen (as `upscale` -> `image`), or leave it to be its own screen.
2. `app.js`: `WHAT` (crash note); `KINDS` only if the kind has its own nav link.
3. `kit.js`: `KINDS`, `WHAT`, and `SCREENS` for a new screen.
4. Screen name and icon maps in `views/gallery.js` (`KINDS`, `SCREENS`, tile pill), `views/queue.js` (`KIND`, `ICON`, `TYPICAL`), `views/monitor.js` (`SCREEN`, `ENGINE`), `views/models.js` (`GROUPS`, `USED_BY`, `SCREENS`, `MAKE`, `SCREEN_NAME`).
5. If the run writes values into `params` that a retry must not resend, add them to `RETRY_DROP` in both `views/studio.js` and `views/monitor.js`.

Done when: a job of the new kind shows a readable name in the sidebar, queue, Monitor, Gallery and toasts (`grep -rn "remove_background" atelier/ui/js` lists the places to compare).

To remove a screen or kind, reverse both lists. To hide one behind a switch, follow `face_swap` in `route` and `boot().then` in `app.js`.

### Change or add a colour token

1. Define it in the `:root` block at the top of `atelier/ui/style.css`.
2. Add the light value in both light blocks below it, unless it must be the same in both themes (say so in the comment, with the contrast).
3. Run the check of invariant 14.

Done when: Dark, Light and System (with macOS light) all read well.

### Change a shared component

1. `grep -rn "<helper>(" atelier/ui/js` to list callers. 2. Change `kit.js` and its header comment. 3. Run the source-reading tests (Verify). 4. Look at every calling screen at 1024 and 1440 px.

Done when: each caller was opened and behaves as before apart from the intended change.

### After a visible change

1. Follow the design-canvas rule in `AGENTS.md` ("Rules"): the matching boards must show the new screens.
2. If you were not told to publish or push (a subtask, a review), report which boards need updating.
3. A new visual direction (not a fix) is shown to the owner and applied only after an explicit choice (unverified, from session 2026-12-04).
4. Update `README.md` for a user-visible feature, `docs/BACKLOG.md` for a finished request and `docs/ARCHITECTURE.md` for an added or moved file. A changed API field or wording also concerns the iPhone app.

Done when: the boards match the app, or your report says which are missing. Maintainer-local notes are kept outside this repository.

### Several people changing the UI at once

Land shared helpers first, then one screen per worktree with its own port, then merge one after another. Expect conflicts in `studio.js`, `style.css` and `docs/ARCHITECTURE.md` and keep both sides (unverified, from session 2026-12-05). After merging, run Verify and open all eight screens.

Done when: smoke import and `uv run pytest` pass on the merged tree.

## Gotchas

### DOM and `h()`

- "null", "false", "0" or "[object HTMLElement]" on screen -> native `append` / `replaceChildren` print empty values and arrays -> pass nodes only (`cond ? node : ""`, or filter), use `length > 0 &&`. `h()` itself flattens any depth and drops `null` and `false`. (code)
- `aria-pressed`, `aria-checked` or `aria-selected` missing or empty -> `h()` skips `false` and writes `true` as `""` -> pass `String(flag)`. (code)
- Markup or script injected -> `h()`'s `html` key is `innerHTML` -> use it only for constant markup such as the icon strings, or markup you built from numbers. Prompts, file names, avatar and model names, and server errors go in as children (text nodes). This includes `icon(name)` and `emptyState({ icon })`, which fall back to the raw string. At this commit every `html` value is a constant or a fixed label; `faceBox` in `views/faceswap.js` sets `innerHTML` from numbers. (code)
- A wrong button option or a dead caption with no error -> a `//` comment inside a long one-line call swallowed the rest -> put comments at the end of the line and look at the result. (unverified, from session 2026-12-06)
- A `[hidden]` element still shows -> an author `display:` rule beats the attribute -> add `.x[hidden] { display: none; }` as `nav a[hidden]` and `.crash[hidden]` do. (code)

### Keys and focus

- No letter can be typed, or Command-V fails -> `el.onkeydown = (e) => e.key === "Enter" && go()` returns `false` for other keys, which cancels them -> use a braced body with `if`. Handlers passed through `h()` use `addEventListener` and are safe. (DOM rule for `on*` properties; unverified in this app, from session 2026-12-03)
- Open issue: `views/settings.js` still has this pattern on the Hugging Face token field (`token.onkeydown`); its effect was not tested in the app. (code)
- Command shortcuts dead after clicking a tile -> an arrow helper took all arrows -> `rovingFocus` ignores Command, Option and Control; do the same in your handlers. (code)
- Command-Return fires behind a dialog or menu -> `makeOnKey` (`views/studio.js`) and the Face Swap handler check a selector of open overlays -> add a new overlay type to them (also to the key handlers in `views/enhance.js` and `views/gallery.js`, which have their own). In the Gallery picker the event is stopped before it toggles a tile. (code)
- Focus lost after Move to Trash or a toolbar rebuild; Escape goes nowhere after an arrow step -> the opener was replaced -> refocus the same control, pass `back` through as `lightbox` does. Also test: option groups select with arrows, an action that fills a field in a closed section opens it, Stop on a waiting job does not stop the running one. (unverified, from session 2026-12-05)
- A `kbd` label does nothing -> `button` and menu `kbd` only display (the button also sets `aria-keyshortcuts`) -> bind the key yourself. (code)
- `dropZone` has `tabindex` but no key handler -> Enter and Space do nothing unless the view adds `onkeydown` (as `image.js` and `video.js` do). (code)

### How accessibility is handled (keep it)

- Focus ring: global `:focus-visible` using `--focus`. (code)
- Grids and strips are one tab stop (`rovingFocus`, call after each render); menus take arrows, Home, End, Escape, and return focus to their button. (code)
- Modals: native `<dialog>` with `showModal` (`confirmSheet`, picker, avatar sheets). Custom overlays (lightbox, Compare, Queue drawer) use `role="dialog"`, `aria-modal`, their own Tab trap and focus return. (code)
- Screen readers: icon-only buttons get `aria-label` from `title`; the toast is `role="status"`; `errorCard` is `role="alert"`; live text uses `.sr-only` or `aria-live`; nav dots and counts are mirrored in `aria-description`; pills and checks pair a word with the colour. (code)
- Motion: several animations have a `prefers-reduced-motion` rule, not all (the nav spinner has none); add one with every new animation. (code)

### Layout and WebKit

- Result tiny in the app, fine in Chrome -> WebKit reuses the thumbnail's decode -> the large view uses `?view` (`media(path, { large: true })`) and container units, since percentage heights do not resolve in the stage grid. `naturalWidth` is the small decode's too: Edit area painted a 91x120 mask for an 896x1184 picture and captions said 91x120, in the app only. Anything shown large, measured or drawn on takes `wholeUrl(url)` from `ui.js`. (2026-12-31) A paused video draws no frame without `#t=0.1`. (code comments)
- Pinch does nothing in the app, zooms in Chrome -> WebKit sends `gesturestart` and `gesturechange`, not ctrl + wheel, to a page that takes them -> handle both (`views/area.js`). (seen with `scripts/webkit_probe.py`, 2026-12-31)
- Window or sidebar pushed sideways by a long name -> a `1fr` column cannot shrink below its content -> `minmax(0, 1fr)` and `min-width: 0` on every level down. (code)
- Selected tile's highlight cut off -> a horizontal scroller clips vertically too -> keep top padding on `.strip`. (code comment)
- Jagged chip borders -> fractional heights -> give line heights in whole pixels; judge on a Retina screen. (unverified, from session 2026-12-03)
- Video's waiting line cut at 1280x800 -> the test left out the "Waiting #n" label -> test with real neighbours, long and short prompts. `.vline` uses container queries at 660 and 560 px and `pre-wrap` keeps the space before the dot; its last step was not tested in WebKit. (CSS comments; the test history is unverified, from session 2026-12-06)
- Broke before at narrow widths: the Image result bar (Remove background moves into ⋯ below an 820 px container; divider goes below 640 px), Models rows (two lines below 1280 px, button column at least 136 px), Gallery toolbar (icons only below 1120 px container), Monitor tiles (two columns below 1100 px), result captions (wrap below 1180 px), Generate pushed off screen (short windows, `max-height: 860px`). (code)
- A rule has no effect -> a later "R4" block in `style.css` overrides it -> search the whole file for the selector before editing. (code)

### Behaviour that surprises

- A change does not show in an open window -> old page -> reload once. (unverified, from session 2026-12-03)
- Upscale and cut-out results appear on Image, avatar drawings on Avatars -> `screenOf` decides for strip, spinner, Gallery filter and opening. (code)
- Dropping several files adds only some -> the browser empties the list when the event ends -> copy with `[...files]` before the first `await` (`views/avatars.js`). (code)
- A broken or renamed file fails only at Generate -> pass chosen files through `refuseFile`, as every photo slot does. (code)
- A job run again from Monitor carries an old long-video note -> `RETRY_DROP` in `views/monitor.js` lacks `long_note`, `kept_clips`, `segments` that `views/studio.js` has. Open issue; `queue.js` imports the `studio.js` list. (code)
- While a run is going the view follows the live preview until the user picks another picture, and stays on the finished one. (unverified, from session 2026-12-03)
- Not faults: toasts stay in the DOM, hidden by class; 404s for previews are harmless; update controls live in Settings > About; Info shows seed and steps on one line. ("404s are harmless" unverified, from session 2026-12-05; the rest from code)
- Known small issues: the switch focus rule exists twice in `style.css`; two uploads with one name show the same caption; the Image form is taller than a 1280x800 window on purpose, with Generate pinned. (the duplicate rule from code; the other two unverified, from session 2026-12-05)

### Product decisions to keep

- A result shows: a spinner on the working tab, a dot when something finished elsewhere (red on failure), a run as one stack with a count, arrows inside a run, progress and queue at the bottom left; every output of a job is reachable by index. (unverified as a decision, from session 2026-12-03)
- Every photo slot can also take a Gallery result; the server copies it (`POST /api/jobs/{id}/use?index=`). (code)
- Example inputs are generated and show fictional people only (`assets/samples/`). Keep it that way. (code)
- Download copies through the save dialog and leaves the result in the Gallery. (code)
- Page titles are plain text; the logo sits in the sidebar (40 px), not before titles. (unverified, from session 2026-12-03)
- New designs, the DMG window included, are shown to the owner before repository work. (unverified, from session 2026-12-04)

## Verify

No test runs the UI in a browser. Some Python tests read UI sources as strings, so a rename can fail them.

```bash
uv run pytest                          # expected: all pass
uv run pytest tests/test_brand.py tests/test_fits.py tests/test_feature_gates.py tests/test_loras.py tests/test_first_launch.py tests/test_installer_edges.py tests/test_update_safety.py   # the files that read UI sources
```

Smoke import (needs `node`; catches syntax errors, bad imports and import-cycle errors; it does not render anything). Do not import the UI modules in Node without the stubs.

```bash
d=$(mktemp -d); cp -R atelier/ui/js "$d/js"; echo '{"type":"module"}' > "$d/package.json"
cat > "$d/smoke.mjs" <<'EOF'
const any = () => new Proxy(function () {}, { get: (_, k) => k === Symbol.toPrimitive ? () => "" : k === "then" ? undefined : k === Symbol.iterator ? [][Symbol.iterator].bind([]) : any(), apply: () => any(), construct: () => any(), set: () => true });
for (const k of ["document", "window", "location", "navigator", "Node", "MutationObserver", "ResizeObserver", "WebSocket", "Image", "HashChangeEvent"]) Object.defineProperty(globalThis, k, { value: any(), configurable: true });
globalThis.fetch = () => new Promise(() => {});
globalThis.setInterval = () => 0;
await import("./js/app.js");
console.log("module graph loaded");
EOF
node "$d/smoke.mjs"                    # expected: module graph loaded
```

Then look at it:

```bash
ATELIER_HOME=/tmp/atelier-dev uv run python -m atelier.app --server   # http://127.0.0.1:7860 (the next free port if taken; uvicorn prints it), stop it afterwards
```

- Use an empty `ATELIER_HOME` once: first-run screens have crashed or been blank before.
- A browser is enough for layout measurement. Judge typing, shortcuts, thumbnails and video in the app window (`uv run atelier`), which is WebKit. Keep automated input on a separate test server, away from a window someone is using.
- Open every changed screen at 1024x680 and 1440x920, in dark and light, and use it with the keyboard only.

## Related

- [ui-screens](./ui-screens.md), [configuration, brand and feature switches](./configuration-brand-and-feature-switches.md), [HTTP API](./http-api-and-lan-security.md), [job queue](./job-queue-and-engine-lifecycle.md), [setup and verify loop](./setup-testing-and-verify-loop.md).
- `docs/ARCHITECTURE.md`: useful UI table. Partly stale: it describes `atelier/ui/assets/` as the app icon only (it holds `models/` and `samples/`), and its "new kind" step names only a view and a nav link.
- `AGENTS.md`: says spacing comes from CSS variables; `style.css` has none for spacing (only colours, `--radius`, `--font`).
- `CONTRIBUTING.md`: "the browser is enough" for UI work does not hold for keys, thumbnails and video (see Verify).
