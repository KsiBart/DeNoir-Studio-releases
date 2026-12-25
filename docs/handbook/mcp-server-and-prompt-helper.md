# MCP server, prompt helper and other integrations
> Applies to DeNoir-Studio at 221048e (origin/main), checked 2026-12-24. If the code disagrees with this page, the code wins and the page needs fixing.

## Read this when

- You add, rename or change an MCP tool or one of its parameters, or add a model that agents should know about.
- An agent sees only `Error executing tool <name>`, waits forever, starts a job twice, or leaves a job running.
- An agent reports "is not running" while the app is open, or a job reaches the wrong copy of the app.
- You touch Improve prompt: what is sent, where, how the answer is cleaned, what the card shows.
- A helper error shows the wrong card, or the prompt box text changes unexpectedly.
- You add an example prompt, a style chip or a Camera / Motion / Sound choice.
- You change something another program reads: `server.json`, tool names, result keys, `prompts.json`, `GET /api/prompts`.

## How it works

Three integrations: the MCP server, the prompt helper and the example prompts. The MCP server holds no engine code; every job runs in the app, through its REST API.

```
agent --stdio--> atelier-mcp (atelier/mcp_server.py)
                     | reads <settings folder>/server.json   (written by atelier/app.py _announce at every start)
                     v
                 REST API on 127.0.0.1 (atelier/server.py) --> the same job queue as the screens
UI card (enhance.js) --POST /api/prompts/enhance--> server.py --> prompt_helper.enhance --HTTP--> helper server (not part of the app)
screens, companion app --GET /api/prompts--> atelier/prompts.json + <settings folder>/prompts.json
```

### MCP server

- Command: `uv --directory <repo> run atelier-mcp` (script `atelier-mcp` in `pyproject.toml`, `mcp_server.main`), stdio. Registration lines for Claude Code and other agents are in [`docs/API.md`](../API.md).
- The server name is `config.DISPLAY_NAME`, built on `mcp.server.MCPServer` (mcp 2.x; `pyproject.toml` requires `mcp>=2.3`).
- It finds the app only through `config.APP_DIR / "server.json"` (`_base`). `APP_DIR` is `$ATELIER_HOME` when set, so the MCP process and the app must see the same `ATELIER_HOME`. The app (window or `--server`) must be running; the MCP server never starts it.
- It is not counted as a copy of the app (`config.other_copies`).
- Seven tools: `generate_image`, `generate_video`, `list_avatars`, `create_avatar`, `accept_avatar`, `list_loras`, `list_models`. No tool for face swap, upscale or Remove background. `generate_video` always uses model `ltx-2.5`.
- A generate call uploads input files (`PUT /api/uploads/{name}`), posts the job, then polls `GET /api/jobs/{id}?wait=2`, forwarding progress. It returns `{job_id, files, seed, seconds}`, plus `identity` for avatar jobs.

### What happens to the job

| Event | What the code does (`_run`, `_run_existing`, `_call`) | What the agent gets |
|---|---|---|
| Agent cancels during polling | `asyncio.CancelledError` -> `_cancel` (`POST /api/jobs/{id}/cancel`) | the cancellation |
| Agent cancels during upload or job submit | no job id yet, so nothing is cancelled; a sent POST may still queue the job | the cancellation |
| Agent's MCP process is killed | nothing; the job keeps running in the app | nothing |
| Submit gets no answer in 30 s | no retry | "... The job may be in its queue all the same: look in the app before you try again." |
| One poll gets no answer in `POLL_TIMEOUT` (30 s) | retries; the job continues | nothing yet |
| `POLL_RETRIES` (5) timeouts in a row | cancels the job | "stopped answering while the job was running; it was asked to cancel the job" |
| App quits or crashes while polling | `_Gone` | "quit while the job was running, so it did not finish" |
| Job ends `error` or `cancelled` | raises the job's `error` or `job <state>`, even if some files were made | the message, no file list |

Uploads wait up to 600 s. The retry logic covers only job polling: a slow `create_avatar` POST or face detection fails after 30 s without the "may be in its queue" warning, so check the app before repeating it.

### Why paths must be absolute

`uv --directory <repo>` runs the process inside the repo folder, so a relative path resolves there, not in the agent's folder. The code does not enforce it: `_upload` only does `expanduser()` and `is_file()`, so a relative path that happens to exist in the repo is uploaded silently. Keep the "absolute" wording in the docstrings.

### Refused combinations (checked before any upload)

| Call | Refused |
|---|---|
| `generate_image` | `image_path` + `edit_path` |
| `generate_image` | `strength` without `image_path` |
| `generate_image` | two of `pose_path` / `depth_path`, or one of them with `image_path` or `edit_path` |
| `generate_image` | `control_strength` without `pose_path` or `depth_path` |
| `generate_image` with `image_path`, `pose_path` or `depth_path`; every `generate_video` | only one of `width` / `height` (`_both_sizes`) |

A path of `""` or spaces counts as not given (`_given`). A text-to-image call with one side only is allowed (the other becomes 1024). The server refuses more (`avatars` with `image`, LoRAs with avatars, a model lacking a feature): see [http-api-and-lan-security.md](./http-api-and-lan-security.md). The tool merges `avatar` into `avatars` (`_team`) instead of refusing both.

### Prompt helper

Optional, off by default (`prompt_helper`), and external: any OpenAI-compatible chat server the user runs. Default address `http://127.0.0.1:47831/v1` (`config.DEFAULT_SETTINGS`). The app never loads or unloads a model there.

What `prompt_helper.enhance` sends, to `prompt_helper_url` only, through an opener with no system proxy (`_OPENER`):

- `GET <address>/models` first, only when `prompt_helper_model` is `""` (the first listed model is used; none listed: the chat is sent without `model`, for servers that load on demand). It has its own wait of at most 10 s, on top of the chat's.
- `POST <address>/chat/completions`: two messages (the system prompt `SYSTEM[kind]` plus the chip line `hint_line(hint)`; the user's prompt, stripped), `temperature` 0.7, `max_tokens` 1024, `stream` false, `model`. No auth header; `user:password@` in an address is refused by `check_address`.

A prompt that `safety.blocked` flags is refused before anything is sent.

A warning is produced when the address is not `is_local`: not `localhost`, not this Mac's host name (with or without `.local`), not a loopback IP and not one of this Mac's own interface IPs. Any other DNS name counts as remote even if it points here. For a local helper the only warning is low memory (under `LOW_MEMORY`, 32 GB, free after `memory.RESERVE`). A successful answer and the Settings test carry `warnings`; an error answer does not. Settings also shows a "Remote address" banner (`settings.js` `helperBody`, from `helper_local`).

Cleaning (`clean`): drop `<think>` blocks (also a lone closing tag), code fences, "Here is ..." and "Prompt:" labels, a trailing notes section, list bullets; collapse to one paragraph; remove quotes only when they wrap the whole text. Over `KEEP[kind]` words (200 image, 190 video; the model is asked for `WORDS`, 160 / 150) the text is cut, at a sentence end when one lies past the middle. Then: empty -> error `empty`; `safety.blocked(answer)` -> 422 `blocked`.

The prompt box is never overwritten by itself: the server only reads the prompt, and the card shows the answer beside "Yours". In `enhance.js` only `use()` (button "Use improved" or ⌘↩) passes new text to `set`; its Undo restores the old text only if the box was not edited since. The reason: the text is the user's, and the helper can drop or add things.

`prompt_helper_timeout` (default 60, 1 to 600 s) is also a deadline for reading the answer body, not only a per-read socket timeout (`_call`): a server that drips bytes cannot run on. The helper routes use their own thread pools (`_HELPER_POOL`, `_STATUS_POOL` in `server.py`), because Stop only aborts the browser's fetch and the server call runs on. Both routes are Mac-only (not in `_lan_allowed`), so another device cannot use the helper.

### States and codes the UI expects

`POST /api/prompts/enhance` success: `{enhanced, model, ms, address, local, warnings}`. Failure: `{detail, state}` (plus `wait` for a timeout).

| `state` | HTTP | When | Card (`STATES` in `enhance.js`) |
|---|---|---|---|
| `off` | 409 | setting off | "The prompt helper is off" |
| `no_model` | 409 | 404/409 from the helper whose text says no model | "No model loaded" |
| `unreachable` | 502 | nothing answers, or an unusable address | "Can't reach the helper" |
| `error` | 502 | helper HTTP error, cut-off, closed or unreadable answer | "The helper's answer can't be used" |
| `empty` | 502 | nothing left after `clean` | no own entry: falls to `error` |
| `timeout` | 504 | deadline passed | "No answer in ..." |
| `blocked` | 400 / 422 | prompt / answer refused by `safety` | "Not used" |
| none | 400 | bad `kind`, `prompt` (empty or over `MAX_PROMPT` 4000) or `hint` | `error` |

`GET /api/prompts/helper` (`status`) answers 200 and puts `state` in the body: `ok`, `no_model`, `unreachable`, `timeout` or `error` (`TESTED` in `settings.js`). It works while the helper is off.

### Example prompts, styles and chips

`GET /api/prompts` (`server.prompts`) returns `image` and `video` (user entries from `<settings folder>/prompts.json` first, then `atelier/prompts.json`), `styles` (built-in file only), `video_chips` (from `prompt_helper.chips()`, not from the JSON), `presets` (user file) and `user_file` / `error`. The screens show examples as **Try** chips (`promptChips` in `views/studio.js`).

### What other programs rely on

- `server.json` = `{"url", "pid"}` in the settings folder.
- The command `atelier-mcp`, tool names, parameter names and result keys.
- The REST contract, including `GET /api/jobs/{id}?wait=` (max 600 s) and the fields `params.prompt` and `state`: [http-api-and-lan-security.md](./http-api-and-lan-security.md).
- The companion iPhone app (separate codebase, not checked here) reads `video_chips`, `clip_seconds`, `single_clip_seconds`, job params such as `camera`, `motion`, `kept_clips`, `long_note`, `face_lock_note`, stage strings and error sentences shown word for word (the list: unverified, from session 2026-12-06). Treat a change to any of them as a change to that app.
- `atelier/prompts.json` itself: the companion app ships a copy.

## Map

| path | responsibility | touch it when |
|---|---|---|
| `atelier/mcp_server.py` | the tools, their docstrings (the agent's only manual), polling, cancel, errors | a tool or parameter changes |
| `atelier/prompt_helper.py` | address check, system prompts, `HINTS`, request, cleanup, states, warnings | anything Improve prompt sends or accepts |
| `atelier/ui/js/views/enhance.js` | button, compare card, `CHIPS`, `STATES`, Use / Undo, shortcuts | the card or its states |
| `atelier/server.py` | `/api/prompts*`, `_HELPER_POOL`, preset saving, `_lan_allowed` | route behaviour |
| `atelier/prompts.json` | built-in examples and styles | new example or style |
| `atelier/ui/js/views/studio.js` | `promptChips`, `withStyle`, `withChips`, `plainPrompt` | how chips and styles apply |
| `atelier/ui/js/views/video.js` | Camera / Motion rows when the helper is off | chip behaviour |
| `atelier/ui/js/views/settings.js` | `helperBody`, `testHelper` | helper settings |
| `atelier/config.py` | `prompt_helper*` settings and their validation | a helper setting |
| `docs/API.md` | agent-facing documentation | every tool or route change |
| `tests/test_mcp_errors.py`, `tests/test_prompt_helper.py`, `tests/test_fits.py` | what an agent sees; a fake helper server; docs match the model table | every change here |

## Invariants

1. **Every problem in `mcp_server.py` is a `ToolError` with a full sentence.** mcp 2.x shows the client only a `ToolError`'s text; anything else becomes `Error executing tool <name>`. Wrap new I/O (`OSError`, HTTP) as `_upload` and `_call` do. A non-JSON 2xx body is not wrapped today. Check: `tests/test_mcp_errors.py`.
2. **Never retry a job submit automatically**; tell the agent the job may exist. A retry makes it twice. Check: `test_a_job_sent_to_an_app_that_answers_late_may_be_queued`.
3. **A tool that gives up on a job cancels it** (agent cancel, stuck polls), or the GPU works for nobody. Keep the `CancelledError` and `POLL_RETRIES` branches of `_run_existing`.
4. **Refuse contradicting arguments before uploading or queueing**; never drop one silently. Check: `test_contradicting_arguments_are_refused_in_words_before_anything_runs` asserts no request was made.
5. **Quote every user- or agent-supplied value put into a URL path** (`urllib.parse.quote(..., safe="")`): file names with spaces or non-ASCII broke uploads, and an avatar id could walk the path.
6. **Tool docstrings match `models.py`.** `generate_image` names every image model and writes each limited model as `<id>: feature and feature`; `list_models` mentions `fits` and `needs_gb`; `docs/API.md` the same. Check: `uv run pytest tests/test_fits.py`.
7. **Type the product name nowhere under `atelier/`**; use `config.DISPLAY_NAME` / `brandName()`. Check: `tests/test_brand.py` (it scans `.py .js .html .css`, not `.json`).
8. **Send the helper only the system prompt, the chip line and the typed prompt, only to the configured address, without a proxy.** A new field (images, file names, avatar descriptions) would leave the Mac for a remote helper. Check: `_call` callers; `test_ok_returns_the_rewrite_beside_the_prompt`.
9. **Only the user's Use writes into the prompt box.** Check: every `set(` call in `enhance.js`.
10. **The UI picks the card from `state`, never the status code** (409 and 502 each mean several things). A new state needs an entry in `STATES` (and `TESTED` for the Settings test), else it shows as `error`.
11. **The safety check runs on both the helper's input and its output**, and no switch turns it off. For jobs, pass all texts that reach the model together (avatar name and description with the prompt). Check: `tests/test_safety.py`, `test_blocked_answer_is_not_shown`.
12. **Helper calls stay off the event loop and out of the default thread pool**; otherwise abandoned calls stall uploads and new jobs. Check: `test_helper_calls_the_client_gave_up_on_leave_threads_for_uploads_and_jobs`.
13. **Chip values are one set in three places**: `HINTS` (`prompt_helper.py`), `CHIPS` (`enhance.js`), and `cameraChip`'s results. `test_video_chips_match_the_helpers_hints` checks only `/api/prompts` against `HINTS`; compare `CHIPS` by eye.
14. **With the helper off, the sent video prompt is typed text, then camera suffix, then motion suffix** (`withChips`), with `params.camera` / `motion` recorded. `plainPrompt` strips style, motion, camera from the end; keep the orders matched. With the helper on, chips go as `hint` and nothing is appended. Sound exists only as a hint.
15. **A broken user `prompts.json` is never overwritten**: reading skips it (built-ins stay, `error` set), saving a preset answers 409. Other devices get `user_file: null` (the path holds the user name).

## Recipes

### Add or change an MCP tool or parameter

1. `atelier/mcp_server.py`: change the signature. The docstring is what the agent reads: state ranges, defaults, which models take it, what it cannot be combined with, "absolute path" for files.
2. Validate in the tool before any `_upload` / `_call`, raising `ToolError`. Pass file paths through `_given` and `_upload`; send only the upload name.
3. Put the value into `params` under the name the server expects. Server-side validation lives in `server.py` (`_NUMBERS` and the job submit checks): [http-api-and-lan-security.md](./http-api-and-lan-security.md).
4. If the agent should see a new result field, add it to the dict `_run_existing` returns.
5. `docs/API.md`: the tool table and the paragraphs under it (refusals, paths).
6. `tests/test_mcp_errors.py`: the refusal text and, for a combination, a row in the parametrized test. A success path goes through a real client, as in `test_mcp_tool_generates_through_the_running_server` (`tests/test_api.py`).
7. `docs/ARCHITECTURE.md` only if you add or move a file.

Done when: the commands under Verify pass, and a test calls the tool through `mcp.Client` and reads your refusal text back.

### Add an image model agents can use

1. Follow [model-catalog-and-downloads.md](./model-catalog-and-downloads.md).
2. Add the id and its limits to the `generate_image` docstring and to `docs/API.md` in the wording invariant 6 needs.
3. If the model does not fit some Mac size, add it to the `REFUSED` table in `tests/test_fits.py`, from measured memory figures.

Done when: `uv run pytest tests/test_fits.py` passes. Do not loosen its assertions to get there.

### Run the MCP server without touching your real app

1. Start a server with its own data: `ATELIER_HOME=/tmp/atelier-dev uv run python -m atelier.app --server`. To fix the port, set `port` in that folder's `settings.json` (unknown flags are ignored, and without `--server` a window opens).
2. Give the MCP process the same `ATELIER_HOME`, or it reads the everyday app's `server.json` and jobs land in the real gallery.
3. Check `/tmp/atelier-dev/server.json` and `lsof -iTCP:<port> -sTCP:LISTEN`: a busy port moves the server to the next one.

Done when: `list_models` called through that MCP process answers with the models of the empty folder (not installed, unlike your real app). A generate call then fails with "... is not installed yet" until that folder has a model, and nothing appears in the real gallery.

### Register the server in an agent

1. Use the command in [`docs/API.md`](../API.md) with the checkout's real path.
2. Give the client a long tool timeout (videos take minutes; a client that gives up and sends a cancel also cancels the job) and restart its session, so it reads the tool list.
3. Moving or renaming the checkout breaks the registration.

Done when: `list_models` returns models while the app is open, and says "is not running" when it is closed. Machine-specific registrations: maintainer-local notes are kept outside this repository.

### Change what Improve prompt asks for or accepts

1. Instructions: `SYSTEM` / `_RULES`; length: `WORDS` and `KEEP`; cleanup: `clean`.
2. Add a case to `tests/test_prompt_helper.py` with the `Fake` server; no real model is needed.
3. A new failure: raise `HelperError(status, state, message)` with a sentence, then add `state` to `STATES` / `TESTED` and to `docs/API.md`.
4. A change to `MAX_PROMPT`: also `MAX_PROMPT` in `enhance.js`.

Done when: `uv run pytest tests/test_prompt_helper.py` passes and the card shows the intended title for the new case.

### Add a Camera, Motion or Sound choice

1. Add it to `HINTS` in `prompt_helper.py` (Camera and Motion words also become the appended suffix).
2. Add the same value to `CHIPS` in `enhance.js`; for a camera move, consider `cameraChip`.

Done when: `uv run pytest tests/test_api.py -k video_chips` passes and the choice appears both with the helper on (card) and off (Video composer, Camera / Motion only).

### Add an example prompt or a style

1. `atelier/prompts.json`, under `image` or `video`: `{"label", "prompt", "negative_prompt"?, "params"?}`. An entry without a text `label` and non-empty `prompt` is skipped silently; `label` is cut at 80 characters. `params` keys must be names in the screen's form (`restore` ignores others).
2. Keep people fictional and the product name out of the prompt (it gets painted into pictures; no test reads this file for it).
3. A style: `styles` entry `{"label", "suffix"}`, suffix starting with `", "`. Update the label list in `test_style_chips_have_suffixes`. Try it on real pictures first: a "softbox" wording drew a lamp into the scene (unverified, from session 2026-12-05).
4. Keep the file valid JSON: the built-in file is parsed without a guard, so a typo breaks `GET /api/prompts`.
5. The companion app's copy: nothing to run here. It bundles this file and refreshes it from its own codebase (see `docs/ARCHITECTURE.md`); the change reaches the phone at its next release. Maintainer-local notes are kept outside this repository.

Done when: `uv run pytest tests/test_api.py -k "example_prompts or style_chips"` passes and `curl -s $URL/api/prompts` (with `$URL` from your dev `server.json`) lists the entry.

A personal example needs no repo change: put it in `<settings folder>/prompts.json` with the same shape.

## Gotchas

- Symptom: the agent sees `Error executing tool <name>`. Cause: an exception other than `ToolError`. Fix: raise `ToolError`. (code)
- Symptom: `from mcp.server.fastmcp import FastMCP` fails. Cause: mcp 2.x; most examples are older. Fix: `mcp.server.MCPServer` and `mcp.server.mcpserver.exceptions.ToolError`. (code)
- Symptom: a video stopped early, or a face was not locked, and the agent does not know. Cause: the job ends `done` and `_run_existing` does not return `long_note` or `face_lock_note`. Fix: read the job (`GET /api/jobs/{id}`) or add the keys to the result. (code)
- Symptom: "can't read <path>: Operation not permitted". Cause: macOS keeps Desktop, Documents and Downloads from an agent not granted access. Fix: grant it or move the file. (code)
- Symptom: a second video engine is ignored by agents or avatars. Cause: `ltx-2.5` / `ltx_video` are hard-coded in `generate_video` and `avatars.py`; sizes and the helper's video system prompt are LTX-specific too. Fix: change them all together. (code)
- Symptom: avatar pictures keep or lose the expression you wrote. Cause: `avatars.vary`: with `vary_expression` true (the app's default) later pictures drop phrases naming an expression or angle, including ones the helper added; the tool's default (`None`) adds only where none is named. Fix: pass `vary_expression` explicitly. (code)
- Symptom: typing while the card is open, then "Use improved", replaces the newer text. Cause: the answer belongs to the text as sent. Fix: press Undo. (code)
- Symptom: Improve prompt is disabled. Cause: an edit photo is set ("Works on new pictures, not edits") or over 4000 characters. Fix: expected. (code)
- Symptom: a helper on this Mac is labelled Remote. Cause: the address is a DNS name other than this Mac's host name. Fix: use `127.0.0.1`. (code)
- Symptom: a video with a start image and no prompt still moves. Cause: `engines.video_prompt` supplies `STILL_MOTION`; without an image an empty prompt is refused. Fix: expected. (code)
- Extend jobs: keep it this way: `params.source_prompt` is stored as sent and used only for the result's caption. (code: `extend.js`, `derivedCaption` in `studio.js`; `docs/API.md`)
- Helper threads: keep it this way: separate pools and a deadline on the answer, or calls the user gave up on leave no threads for uploads and jobs (code comment in `server.py`). That this once stalled the app is (unverified, from session 2026-12-05).
- Helper locality and Undo: keep it this way: the Mac's own LAN address counts as local, preambles and reasoning are stripped, and Undo never discards later edits. (code, `tests/test_prompt_helper.py`; Undo: `use` in `enhance.js`)

## Verify

```bash
uv run pytest tests/test_mcp_errors.py tests/test_prompt_helper.py tests/test_fits.py
# 79 passed at 221048e, under a minute, no models
uv run pytest tests/test_api.py tests/test_loras.py -k "mcp or example_prompts or style_chips or video_chips or preset"
# 7 passed at 221048e
```

The tests use a temporary `ATELIER_HOME` and local fake servers. They do not run a real language model or drive the card: after a UI change, open the app with a real helper and check ⌘E, Use, Undo, Esc and one error state. `enhance.js` has `console.assert` self-checks for `diffWords`, `keptDropped` and `cameraChip`; watch the console.

## Related

- [http-api-and-lan-security.md](./http-api-and-lan-security.md): routes, validation, LAN guard.
- [video-engine-and-long-video.md](./video-engine-and-long-video.md), [avatars-and-face-swap.md](./avatars-and-face-swap.md), [model-catalog-and-downloads.md](./model-catalog-and-downloads.md), [ui-screens.md](./ui-screens.md), [configuration-brand-and-feature-switches.md](./configuration-brand-and-feature-switches.md).
- [`docs/API.md`](../API.md): stale in one place, it gives the settings folder of `server.json` under the old name `Atelier`; the folder follows the brand name (`config.APP_DIR`). The old path exists only where the app moved an old folder and left a link (`config.move_previous_folders`).
- [`docs/ARCHITECTURE.md`](../ARCHITECTURE.md), "Prompt helper": stale in two places, the button is "Use improved" (not "Use enhanced") and answers are cut at 200 / 190 words (160 / 150 is what the model is asked for).
- [`docs/STATUS.md`](../STATUS.md), lessons for the installer, the queue and MCP.
