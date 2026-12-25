# Gotchas by symptom

> Applies to DeNoir-Studio at 221048e (origin/main), checked 2026-12-25. If the code disagrees with this page, the code wins and the page needs fixing.

Find the symptom, then open the linked section for the cause, the fix and the evidence. The wording here is short on purpose; the owning page is the source. Each page's Gotchas section also holds rarer entries that are not listed here.

## Start, window and port

| Symptom | Usual cause | Section |
|---|---|---|
| The app sits for minutes at first launch with no window and no port | a macOS removable-volume permission prompt is waiting on screen | [data folder](./data-storage-and-migrations.md#gotchas) |
| First screens are blank or crash on a Mac that never ran the app | a missing folder or a missing empty-state text | [UI screens](./ui-screens.md#gotchas), [data folder](./data-storage-and-migrations.md#gotchas) |
| The app will not start after a hand edit of `settings.json` | valid JSON that is not an object | [configuration](./configuration-brand-and-feature-switches.md#gotchas) |
| The port is 7861 instead of 7860 | something else listens on 7860; read `server.json` | [diagnostics](./diagnostics-tools-and-troubleshooting.md#gotchas), [setup and testing](./setup-testing-and-verify-loop.md#gotchas) |
| A second launch waits about 8 s | it checks whether the first copy is only restarting | [diagnostics](./diagnostics-tools-and-troubleshooting.md#gotchas), [job queue](./job-queue-and-engine-lifecycle.md#gotchas) |
| "Quit unexpectedly" after you killed the app | `kill -9` leaves the crash marker; expected | [diagnostics](./diagnostics-tools-and-troubleshooting.md#gotchas) |
| The app vanishes without a traceback | a leftover watchdog, or macOS stopped it for memory | [memory guard](./memory-guard-and-low-memory-mode.md#gotchas), [diagnostics](./diagnostics-tools-and-troubleshooting.md#gotchas) |
| `uv run atelier` keeps failing after a cut-off update | recovery runs only under `python -m atelier.app` | [build and release](./build-release-and-app-updates.md#gotchas), [orientation](./orientation-and-architecture.md#gotchas) |

## Data, settings and models that look lost

| Symptom | Usual cause | Section |
|---|---|---|
| Gallery and models are empty | the external volume is not mounted, or a chosen folder could not be created | [data folder](./data-storage-and-migrations.md#gotchas), [configuration](./configuration-brand-and-feature-switches.md#gotchas) |
| All settings are back to default | `settings.json` is unreadable, and the next save overwrites it | [configuration](./configuration-brand-and-feature-switches.md#gotchas), [data folder](./data-storage-and-migrations.md#gotchas) |
| Everything is gone after a rename | the old name is missing from `previous_names`, or the app was started without `-m atelier.app` | [data folder](./data-storage-and-migrations.md#gotchas), [configuration](./configuration-brand-and-feature-switches.md#gotchas) |
| Running jobs suddenly read "Stopped: ... restarted" | a script imported `atelier.server` on the live data folder | [data folder](./data-storage-and-migrations.md#gotchas) |
| A deleted job returns, or a finished one goes back to running | two copies write one history file | [data folder](./data-storage-and-migrations.md#gotchas), [job queue](./job-queue-and-engine-lifecycle.md#gotchas) |
| Files restored with Finder's Put Back are not in the Gallery | their history entries are already gone; use the app's Undo | [data folder](./data-storage-and-migrations.md#gotchas) |
| Install or Remove in a scratch copy changed the real weights | the scratch `models` folder links to the real one | [model catalog](./model-catalog-and-downloads.md#gotchas), [data folder](./data-storage-and-migrations.md#gotchas) |
| A test script created folders in the real library | `ATELIER_HOME` was not set before the import | [setup and testing](./setup-testing-and-verify-loop.md#gotchas), [orientation](./orientation-and-architecture.md#gotchas) |

## Code changes that do not show

| Symptom | Usual cause | Section |
|---|---|---|
| An edit in the checkout does not reach the installed app | a DMG install runs its own copy | [build and release](./build-release-and-app-updates.md#gotchas), [orientation](./orientation-and-architecture.md#gotchas) |
| A UI edit seems ignored | the page was already open; reload it | [setup and testing](./setup-testing-and-verify-loop.md#gotchas), [HTTP API](./http-api-and-lan-security.md#gotchas) |
| Two copies with one version behave differently | `main` moves on without a version bump | [build and release](./build-release-and-app-updates.md#gotchas) |
| The app says "Up to date" although a newer release exists | its `.repo` file names the private code repository | [build and release](./build-release-and-app-updates.md#gotchas) |
| A new DMG keeps the old code | setup skips the copy when the version is the same | [diagnostics](./diagnostics-tools-and-troubleshooting.md#gotchas), [build and release](./build-release-and-app-updates.md#gotchas) |
| An MLX video change "works" but changes nothing | `_mlx_start` failed and the torch path ran instead | [MLX video](./mlx-video-low-memory-engine.md#gotchas) |

## Queue, Stop and progress

| Symptom | Usual cause | Section |
|---|---|---|
| A job stays "Waiting" and Cancel does nothing | a dead worker, or a job left by an earlier copy | [job queue](./job-queue-and-engine-lifecycle.md#gotchas), [diagnostics](./diagnostics-tools-and-troubleshooting.md#gotchas) |
| Stop is ignored, or turns into an error | an `except Exception` swallowed `Cancelled` | [job queue](./job-queue-and-engine-lifecycle.md#gotchas), [diagnostics](./diagnostics-tools-and-troubleshooting.md#gotchas) |
| Cancel does nothing for a while during an upscale | SeedVR2 reports no progress outside the `tiled` plan | [image tools](./image-tools-extend-control-upscale-cutout.md#gotchas) |
| Stop near the end leaves a file no job lists | the engine reports 1.0 after saving | [job queue](./job-queue-and-engine-lifecycle.md#gotchas) |
| "There is no Stream(gpu, 0) in current thread" | an engine was called off its own thread | [image engine](./image-engine-and-loras.md#gotchas), [job queue](./job-queue-and-engine-lifecycle.md#gotchas) |
| The time guess for a first x4 upscale is far too low | `queue.js` uses a fixed typical time until history exists | [job queue](./job-queue-and-engine-lifecycle.md#gotchas), [image tools](./image-tools-extend-control-upscale-cutout.md#gotchas) |
| A job steps back (done, running, done) after a reconnect | queued events are replayed after the job list | [HTTP API](./http-api-and-lan-security.md#gotchas), [diagnostics](./diagnostics-tools-and-troubleshooting.md#gotchas) |
| "Run again" in the Monitor carries old long-video notes | `RETRY_DROP` in `monitor.js` lacks three names (open) | [UI screens](./ui-screens.md#gotchas), [job queue](./job-queue-and-engine-lifecycle.md#gotchas) |
| The progress bar runs ahead of the GPU | Metal is asynchronous; synchronise before reporting | [diagnostics](./diagnostics-tools-and-troubleshooting.md#gotchas) |

## Memory, freezes and speed

| Symptom | Usual cause | Section |
|---|---|---|
| The whole server freezes when a job ends | `torch.mps.empty_cache()` holds the Python lock | [memory guard](./memory-guard-and-low-memory-mode.md#gotchas), [diagnostics](./diagnostics-tools-and-troubleshooting.md#gotchas) |
| Tens of GB stay after Unload or Cancel | the MLX buffer cache, or a traceback that holds arrays | [memory guard](./memory-guard-and-low-memory-mode.md#gotchas), [diagnostics](./diagnostics-tools-and-troubleshooting.md#gotchas) |
| An idle app holds 20 to 30 GB | "Keep models loaded" is on | [job queue](./job-queue-and-engine-lifecycle.md#gotchas), [memory guard](./memory-guard-and-low-memory-mode.md#gotchas) |
| Logged or shown memory is far too low | RSS and `ioreg` miss Metal buffers | [memory guard](./memory-guard-and-low-memory-mode.md#gotchas), [diagnostics](./diagnostics-tools-and-troubleshooting.md#gotchas) |
| LTX needs about 180 GB instead of 66 | the pipeline was loaded or derived in float32 | [memory guard](./memory-guard-and-low-memory-mode.md#gotchas), [diagnostics](./diagnostics-tools-and-troubleshooting.md#gotchas) |
| macOS is out of application memory | more than one process with models | [memory guard](./memory-guard-and-low-memory-mode.md#gotchas), [diagnostics](./diagnostics-tools-and-troubleshooting.md#gotchas) |
| A Metal timeout that passes on the next try | another program held the GPU memory | [memory guard](./memory-guard-and-low-memory-mode.md#gotchas), [diagnostics](./diagnostics-tools-and-troubleshooting.md#gotchas) |
| "Loading model" stands still for about 25 s | the move to the GPU reports nothing; normal | [job queue](./job-queue-and-engine-lifecycle.md#gotchas), [diagnostics](./diagnostics-tools-and-troubleshooting.md#gotchas) |
| Two jobs start together and run short of memory | parallel jobs do not reserve memory for each other | [memory guard](./memory-guard-and-low-memory-mode.md#gotchas) |
| A low-memory plan looks almost free on a big Mac | macOS keeps the weight files cached | [MLX video](./mlx-video-low-memory-engine.md#gotchas) |

## Downloads and installs

| Symptom | Usual cause | Section |
|---|---|---|
| A script starts a download of many GB | an ML library was imported before `atelier`, or a model was loaded by repo id | [model catalog](./model-catalog-and-downloads.md#gotchas), [setup and testing](./setup-testing-and-verify-loop.md#gotchas), [diagnostics](./diagnostics-tools-and-troubleshooting.md#gotchas) |
| An installed model is "not installed" for its engine | no `refs/main`; `heal_ref` repairs it | [model catalog](./model-catalog-and-downloads.md#gotchas), [data folder](./data-storage-and-migrations.md#gotchas) |
| A download hangs with no error | the Xet transfer; keep `HF_HUB_DISABLE_XET` | [model catalog](./model-catalog-and-downloads.md#gotchas) |
| Progress restarts after Pause | nothing resumes inside one file; expected | [model catalog](./model-catalog-and-downloads.md#gotchas) |
| "Request access on ..." or 403 | the repository is gated: accept the licence, sign in under Settings > Network | [video engine](./video-engine-and-long-video.md#gotchas), [model catalog](./model-catalog-and-downloads.md#gotchas) |
| "The disk is full", or the first MLX video uses the slow path | prepared files need about 30 GB | [data folder](./data-storage-and-migrations.md#gotchas), [MLX video](./mlx-video-low-memory-engine.md#gotchas) |

## Pictures

| Symptom | Usual cause | Section |
|---|---|---|
| 20% redraws everything and 80% changes nothing | the strength conversion was bypassed | [image engine](./image-engine-and-loras.md#gotchas), [diagnostics](./diagnostics-tools-and-troubleshooting.md#gotchas) |
| A reused old job changes the wrong amount | its `strength` predates `strength_changes` | [HTTP API](./http-api-and-lan-security.md#gotchas), [image engine](./image-engine-and-loras.md#gotchas) |
| The start image is ignored | an API job sent `image` without `strength` | [image engine](./image-engine-and-loras.md#gotchas) |
| The picture has the wrong shape | `shape: "original"` is computed on the server | [HTTP API](./http-api-and-lan-security.md#gotchas) |
| "Turbo runs without CFG" | guidance other than 1 was sent to a Turbo model | [image engine](./image-engine-and-loras.md#gotchas), [image tools](./image-tools-extend-control-upscale-cutout.md#gotchas) |
| A LoRA has no visible effect | the trigger phrase is missing | [image engine](./image-engine-and-loras.md#gotchas), [UI screens](./ui-screens.md#gotchas) |
| A LoRA is refused on a 64 GB Mac | Qwen-Image runs a low-memory plan above 1 megapixel | [image engine](./image-engine-and-loras.md#gotchas), [memory guard](./memory-guard-and-low-memory-mode.md#gotchas) |
| No live preview, or one static picture | only Qwen-Image models send step previews | [image engine](./image-engine-and-loras.md#gotchas), [image tools](./image-tools-extend-control-upscale-cutout.md#gotchas) |
| White areas in depth-controlled pictures | a control weight file newer than 2601 | [model catalog](./model-catalog-and-downloads.md#gotchas) |
| Pose is lost, or pictures turn muddy | strength 0.65 or lower, or a full-strength LoRA | [image tools](./image-tools-extend-control-upscale-cutout.md#gotchas) |
| Extend on a cut-out brings the background back | the edit path drops alpha (open) | [image tools](./image-tools-extend-control-upscale-cutout.md#gotchas) |
| Upscale says "source: upload not found" | a job id was sent as an upload name | [image tools](./image-tools-extend-control-upscale-cutout.md#gotchas), [UI screens](./ui-screens.md#gotchas) |
| A style chip draws an object, such as a lamp | the suffix is literal prompt text | [image engine](./image-engine-and-loras.md#gotchas), [UI screens](./ui-screens.md#gotchas) |

## Video

| Symptom | Usual cause | Section |
|---|---|---|
| A stopped long video ends as `done` | finished clips are joined on purpose, with `long_note` | [HTTP API](./http-api-and-lan-security.md#gotchas) |
| A video without a prompt still moves | `STILL_MOTION` is supplied for a start image | [MCP and helper](./mcp-server-and-prompt-helper.md#gotchas) |
| MLX and torch clips differ pixel by pixel | rounding differences grow over the steps; expected | [MLX video](./mlx-video-low-memory-engine.md#gotchas) |
| Decoding is several times slower than on torch | the MLX cache is held to the budget; expected | [MLX video](./mlx-video-low-memory-engine.md#gotchas) |
| Agents and avatars ignore a second video engine | `ltx-2.5` is hard-coded in two places | [MCP and helper](./mcp-server-and-prompt-helper.md#gotchas) |
| Thumbnails are blank or tiny in the app window only | WebKit behaves differently from Chrome | [UI screens](./ui-screens.md#gotchas), [UI kit](./ui-shell-kit-and-design-system.md#gotchas) |

## Avatars and Face Swap

| Symptom | Usual cause | Section |
|---|---|---|
| Face swap stops after "step 1 of 1" with no text | FaceFusion's content check; choose another target | [diagnostics](./diagnostics-tools-and-troubleshooting.md#gotchas) |
| Face swap runs on the CPU although Neural Engine is selected | "Sharpen face detail" forces it | [configuration](./configuration-brand-and-feature-switches.md#gotchas) |
| Several copies of the person appear although the score is high | only the largest face is scored; look at the picture | [avatars](./avatars-and-face-swap.md#gotchas) |
| An avatar is "not found" in a job with several avatars | it was made without FaceFusion and has no likeness data | [avatars](./avatars-and-face-swap.md#gotchas) |
| A `*.raw.*` file lies in outputs | the app died during a face lock | [avatars](./avatars-and-face-swap.md#gotchas) |
| Only some dropped photos arrive | the drop list empties after the first `await` | [avatars](./avatars-and-face-swap.md#gotchas), [UI kit](./ui-shell-kit-and-design-system.md#gotchas) |

## API, phone and agents

| Symptom | Usual cause | Section |
|---|---|---|
| The phone gets 403 on a new feature | the path is not in `_lan_allowed` | [HTTP API](./http-api-and-lan-security.md#gotchas) |
| The phone finds the Mac, but every request hangs | a firewall holds incoming connections | [HTTP API](./http-api-and-lan-security.md#gotchas) |
| Phones list a Mac that has quit | a `dns-sd` process outlived the app | [HTTP API](./http-api-and-lan-security.md#gotchas) |
| A clear error shows as "Something went wrong" | the sentence starts with a lowercase letter | [HTTP API](./http-api-and-lan-security.md#gotchas), [image engine](./image-engine-and-loras.md#gotchas) |
| Preset save answers 409 | the user's `prompts.json` is broken and is never overwritten | [HTTP API](./http-api-and-lan-security.md#gotchas) |
| DELETE of an unknown job answers 200 | deliberate | [HTTP API](./http-api-and-lan-security.md#gotchas), [job queue](./job-queue-and-engine-lifecycle.md#gotchas) |
| An agent sees `Error executing tool` | an exception other than `ToolError` | [MCP and helper](./mcp-server-and-prompt-helper.md#gotchas) |
| An agent cannot read a file in Documents or Downloads | macOS has not granted it access | [MCP and helper](./mcp-server-and-prompt-helper.md#gotchas) |
| A helper on this Mac is labelled Remote | the address is a name other than this Mac's; use `127.0.0.1` | [MCP and helper](./mcp-server-and-prompt-helper.md#gotchas) |

## Typing, focus and layout

| Symptom | Usual cause | Section |
|---|---|---|
| No letter can be typed in a box | an `onkeydown = ` handler returned `false` (one is still open, the Hugging Face token field) | [UI kit](./ui-shell-kit-and-design-system.md#gotchas), [UI screens](./ui-screens.md#gotchas) |
| "false", "null" or "undefined" on screen | native `append` printed an empty value | [UI kit](./ui-shell-kit-and-design-system.md#gotchas), [diagnostics](./diagnostics-tools-and-troubleshooting.md#gotchas) |
| Shortcuts die after clicking a tile | the strip's arrow handler took key combinations | [UI screens](./ui-screens.md#gotchas) |
| A video restarts every second | the view was rebuilt on a progress tick | [UI screens](./ui-screens.md#gotchas) |
| Settings appears late or blank | the page waits on the network | [configuration](./configuration-brand-and-feature-switches.md#gotchas) |
| A long name pushes the sidebar over the controls | a grid column without `minmax(0, 1fr)` | [UI screens](./ui-screens.md#gotchas) |

## Tests, scripts and release

| Symptom | Usual cause | Section |
|---|---|---|
| A job in a test fails with "no attribute 'used'" | a memory mock is incomplete once `crashlog.start` has run | [setup and testing](./setup-testing-and-verify-loop.md#gotchas), [diagnostics](./diagnostics-tools-and-troubleshooting.md#gotchas) |
| A timing or queue test fails only in the full run | earlier jobs are still queued, or the Mac is busy | [setup and testing](./setup-testing-and-verify-loop.md#gotchas), [job queue](./job-queue-and-engine-lifecycle.md#gotchas) |
| The suite is green but MLX tests did not run | they skip without `mlx`; read `-rs` | [setup and testing](./setup-testing-and-verify-loop.md#gotchas), [MLX video](./mlx-video-low-memory-engine.md#gotchas) |
| JavaScript behaviour tests pass without Node | they return early and count as passed | [setup and testing](./setup-testing-and-verify-loop.md#gotchas) |
| `release.sh` refuses to run or stops on tests | its preconditions, or a flaky test | [build and release](./build-release-and-app-updates.md#gotchas) |
| `bash -n scripts/release.sh` reports a syntax error | the script is zsh; use `zsh -n` | [build and release](./build-release-and-app-updates.md#gotchas) |
| macOS blocks a downloaded build or offers to delete it | the DMG was not signed and notarized | [build and release](./build-release-and-app-updates.md#gotchas), [diagnostics](./diagnostics-tools-and-troubleshooting.md#gotchas) |
| A fix in the setup app does not reach users | in-app updates replace only the app code | [build and release](./build-release-and-app-updates.md#gotchas) |
| No Update button right after publishing | that copy already has the version | [build and release](./build-release-and-app-updates.md#gotchas) |
| `build_marketing.sh` stops half way or shows private results | it reads a removed setting and uses port 7860 | [configuration](./configuration-brand-and-feature-switches.md#gotchas), [build and release](./build-release-and-app-updates.md#gotchas) |
| Your DMG install became a launcher | `build_app.sh --install` replaces the app | [build and release](./build-release-and-app-updates.md#gotchas) |

## Full entries that no page owns

### An unresponsive external volume stalls routes and tests that have nothing to do with it

- **Symptom:** `GET /api/storage`, the free-disk figure, an app start with automatic folders, or a test hangs without an error or CPU load, although data and models are elsewhere.
- **Cause:** several helpers look at every entry under the system's volumes folder: `server._drive` and `models._volume` find the startup disk's name that way, and `config.auto_folder` asks whether the default external volume exists. One stat of a volume that no longer answers blocks the thread for good; Python has no timeout for it.
- **Fix:** find the blocked call with `sample <pid> 1`, then remount or eject the volume and restart. In tests, setting `ATELIER_HOME` is not enough: `tests/test_api.py::test_automatic_folders_are_named_after_the_brand` still checks the default volume. Do not add another scan of the volumes folder to a route. (code; the hang itself was not reproduced for this page)

### A green run is not proof

- **Symptom:** the suite passes and the feature is broken in the app.
- **Cause:** engines, FaceFusion, GitHub and downloads are fakes; no test opens a browser or the native window; the gate and brand tests read files as text.
- **Fix:** run the real thing once for what you touched: one generation per engine, one click-through per screen, a second device for a sharing change, a rehearsal on a spare copy for an update change. Report what was not run. See [Check by hand what tests cannot](./setup-testing-and-verify-loop.md#check-by-hand-what-tests-cannot).

### One rule lives in two languages

- **Symptom:** the screen shows another size, time or option than the result has.
- **Cause:** some calculations exist in Python and again in JavaScript, and `RETRY_DROP` exists in two views.
- **Fix:** before you change a number or a list, read [Calculations repeated from Python](./ui-screens.md#calculations-repeated-from-python) and [Hard-coded ids and engine names](./ui-screens.md#hard-coded-ids-and-engine-names), and change every copy in the same commit.
