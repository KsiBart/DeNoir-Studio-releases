# Build, release and app updates

> Applies to DeNoir-Studio at f521e9c (origin/main), checked 2026-12-25. If the code disagrees with this page, the code wins and the page needs fixing.

A published release reaches every installed copy that checks for updates within about 6 hours, and the code that installs it is the OLD copy's `atelier/updates.py`. Treat changes here as changes you cannot take back.

## Read this when

- You are asked to publish a release, or a publish stopped halfway.
- You change `atelier/updates.py`, the top of `atelier/app.py`, anything under `scripts/dmg/`, or `scripts/release.sh`, `build_dmg.sh`, `build_app.sh`.
- You add a runtime file, rename a top-level folder or the `atelier` package, or change dependencies.
- A user's app does not start after an update, or Update is refused or fails.
- A DMG install does not show your change, or says "Up to date" when you expect an update.
- You build a DMG for yourself or check its signature.

## How it works

### Two repositories: private code, public releases

| | Code | Releases |
|---|---|---|
| Repository | `repo` in `atelier/ui/brand/brand.json` (`KsiBart/DeNoir-Studio`), private since 2026-12-25 | `releases_repo` in the same file (`KsiBart/DeNoir-Studio-releases`), public |
| Holds | History, branches, pull requests, every `v*` tag | One snapshot commit per release with the same `v*` tag, the GitHub Release (notes, DMG) and the public issues |
| Written by | You, through `main` | `scripts/release.sh --publish` only: `scripts/publish_snapshot.sh` pushes the commit and tag, then `gh release` adds notes and DMG |
| Read by | A checkout of the code (`git fetch`, `git merge`) | Installed copies (update check and source tarball), the website, new users |

A snapshot is `git archive <tag>`: everything committed at the tag except the `export-ignore` paths in `.gitattributes`. So `docs/` (this handbook too), `AGENTS.md` and `scripts/` become public with each release, although the repository they are written in is private. Never commit or push to the releases repository by hand: the next snapshot replaces its files.

### Two kinds of installed copy

| | Git checkout install | DMG install |
|---|---|---|
| Made by | `scripts/build_app.sh --install` (or `Install DeNoir Studio.command`, which runs `uv sync` then that) | `scripts/build_dmg.sh`; the user drags the app to Applications |
| What is in Applications | A small zsh launcher: `cd <checkout> && exec .venv/bin/python -m atelier.app` | A Swift setup app (`scripts/dmg/Setup.swift`) with `uv`, `payload.tar.gz` and `repo` in Resources |
| Code that runs | The checkout's working tree, uncommitted edits included | A copy in `~/Library/Application Support/<name>/app` with its own `.venv` |
| Marker | `.git` | `app/.installed-version` |
| Update | `git fetch --tags`, `git merge --ff-only <tag>` | Download the tag's source tarball and swap it in |
| After the update | `uv sync --frozen`, rebuild the launcher, restart | `uv sync --frozen`, restart. The app in Applications is not touched |
| Launch log | `$ATELIER_HOME` or `~/Library/Logs`, `<name> launch.log` | `~/Library/Logs/<name> launch.log` (setup: `<name> setup.log`) |

`<name>` is `name` in `atelier/ui/brand/brand.json`; it contains a space, so quote every path. To tell the two apart, look for `Contents/Resources/payload.tar.gz` inside the app bundle: present means DMG.

### DMG first launch

`Setup.swift` starts the installed code at once when `.venv/bin/python` and `.installed-version` exist and the DMG's version is not newer. Otherwise it shows a window and runs `scripts/dmg/setup.sh`: delete `.app-update`, delete everything in `app/` except `.venv`, unpack the payload, write `.repo`, install the bundled `uv` next to `app/`, `uv sync --frozen`, then write `.installed-version` last. A setup cut off midway therefore runs again on the next launch.

### Finding and applying an update

```
start_background_checks -> check() -> GET api.github.com/repos/<REPO>/releases/latest
   (launch, then every 6 h; a failed check retries after 60 s, doubling)
UI: Settings > About > "Update and Restart" -> POST /api/updates/apply   (server.apply_update)
   refuse if jobs run or wait -> updates.apply():  flock on ROOT, check again, blocked?
     git:     fetch --tags, merge --ff-only <tag>
     tarball: _download_release -> stage()/src -> stage()/code -> _replace_code (journal.json)
   _sync() -> write stage()/installed -> delete resync and journal.json   <- commit point
   failure anywhere before that -> _undo()
   _finish() -> (git only) _rebuild() -> server._restart_soon()
next start after a crash: app.py -> updates.recover() -> _put_back -> _resync -> exec again
```

- `REPO`, the repository whose releases a copy follows (`_repo_from_origin`): `.repo` (DMG installs); else, for a checkout whose git `origin` is the brand's own `repo`, `releases_repo`; else the `origin` itself, so a fork follows its own releases; with no `origin`, `releases_repo`. Without a `releases_repo` in `brand.json`, `repo` takes its place.
- A checkout asks `releases_repo` whether there is an update, but fetches and merges the tag from its own `origin`. Both repositories carry the tag; the commits differ.
- "Newer" compares the release tag with `current()`, the version of the installed package `atelier` in `.venv` metadata (not the text of `pyproject.toml`).
- Only GitHub Releases published in the releases repository count. A repository the copy cannot read answers 404, which `_fetch_latest` takes for "no releases yet": the app says it is up to date and shows no error. A pushed commit or bare tag is invisible to installed copies. Release notes are shown in the app (`aboutBody` in `atelier/ui/js/views/settings.js` shows up to 5 bullet lines).
- Nothing downloads until the user presses Update.
- The download is checked for completeness (gzip's checksum) and shape (`pyproject.toml` and `atelier/` present). There is no signature check of the source tarball.

### The swap and what its files mean

`stage()` is `.<app folder>-update` beside the app folder (`.app-update` for DMG installs), on the same volume so renames are atomic. `_exchange` swaps each top-level item with `renamex_np`, so there is never a moment without a folder; between items the two versions can be mixed, which the journal covers.

| Name | Where | Meaning |
|---|---|---|
| `journal.json` | `.app-update/` | A swap is in progress or not yet confirmed. Holds `format`, `src`, the old items with inodes, the new names. Present at start = go back |
| `resync` | `.app-update/` | The old code is back, its packages may not be. It is the renamed journal; only its existence matters. Removed when `uv sync` works |
| `installed` | `.app-update/` | The new version number, waiting. `_finish` moves it onto `.installed-version` after the journal is gone, so code and number stay together |
| `.installed-version` | `app/` | Marks a DMG install and records its version; `Setup.swift` compares it with the DMG's |
| `.repo` | `app/` | `owner/name` the copy follows |
| `.venv` | `app/` | Packages. `.venv`, `.repo` and `.installed-version` are `KEEP`: a swap never touches them |

### Recovery

`atelier/app.py` calls `updates.recover()` before importing `uvicorn`, because a cut-off update can leave third-party packages missing or out of step. So `recover()` and everything it imports (`atelier/__init__.py`, `config.py`, `updates.py`) may use only the standard library at import and on the recovery path. `config._only_copy_starting` imports `psutil` inside a `try` for the same reason.

With a journal it puts the old code back, then syncs packages: `uv sync --frozen --offline` (60 s limit), and only if that fails and `pypi.org` answers within 5 s, online (`START_WAIT`, 180 s). There is no window yet, so a start waits minutes at most and the next start continues. If code changed, the process execs itself once (`ATELIER_RECOVERED`). A second copy waits `BUSY_WAIT` (20 s) for one that is replacing code, then exits with a message. `recover()` otherwise never raises.

A git install has no journal. A failed update goes back with `git reset --keep` only if the checkout is clean and still at the merged commit. A crash during a git update is not undone; press Update again or run `uv sync`.

## Map

| Path | Responsibility | Touch it when |
|---|---|---|
| `scripts/release.sh` | Dry run and publish | Changing the release process |
| `scripts/publish_snapshot.sh` | One tag's files as one commit and tag in the releases repository | What goes public, or how |
| `atelier/ui/brand/brand.json` `repo`, `releases_repo` | Where the code lives and where releases go | Moving or renaming either repository |
| `atelier/updates.py` | Check, apply, swap, undo, recover | Any update behaviour |
| `atelier/app.py` | Recovery first, then server and window | Anything near its first lines |
| `atelier/server.py` | `apply_update`, `_GATE`, `_refuse_while_updating`, `_restart_soon`, `/api/restart` | Update/restart refusals |
| `scripts/build_dmg.sh` | Payload, setup app, signing, notarization, `dist/<Name>.dmg` | DMG contents or signing |
| `scripts/dmg/Setup.swift`, `setup.sh` | First launch of a DMG install | Install steps |
| `scripts/dmg/settings.py`, `background.html`, `background.tiff` | DMG Finder window | DMG look |
| `scripts/build_app.sh` | Launcher app for a checkout | Info.plist, launch command |
| `Install DeNoir Studio.command` | Double-click install or repair of a checkout | Install from source |
| `.gitattributes` | What source archives, DMG payloads and public snapshots leave out | Adding top-level folders |
| `pyproject.toml`, `uv.lock` | Version and dependencies | Releases, dependencies |
| `atelier/config.py` `uv()` | Find `uv` from a Finder-started app | Calling `uv` |
| `tests/test_update_safety.py`, `tests/test_updates.py` | Rollback, crash, full disk, git path, DMG swap | Any updater change |
| `tests/test_installer_edges.py` | FaceFusion and model installs; `other_copies` | The running-copy locks (rest belongs to [model pages](./model-catalog-and-downloads.md)) |

## Invariants

1. **Keep the recovery path standard-library only.** Breaks: an app with missing packages cannot repair itself. Check: `test_recovery_needs_no_packages`; no third-party import above `import uvicorn` in `app.py`.
2. **Assume the old updater installs the new release.** A fix to `updates.py` protects users only from the update AFTER the one that ships it. Keep reading journal `format` 1; if you change `JOURNAL`, teach `_put_back` both formats. Breaks: a crash mid-swap cannot be undone. Check: `test_a_journal_that_cannot_be_read`, and read `_put_back`.
3. **Keep the fixed names the old copies and the old setup app depend on:** package folder `atelier/`, `pyproject.toml`, module `atelier.app` (run by the launcher, `Setup.swift`, both restarts), `.venv/bin/python`, `.installed-version`. Breaks: `_download_release` rejects the release, or an installed app cannot start it. Check: `grep -rn "atelier.app" scripts atelier/app.py atelier/server.py`.
4. **Change shared names in both files at once.**

   | Name | `updates.py` | `scripts/dmg/setup.sh` | Also |
   |---|---|---|---|
   | `.app-update` | built by `stage()` as `.<app folder>-update` | literal `rm -rf "$SUPPORT/.app-update"` | the folder name `app` in `Setup.swift` |
   | `.venv` | `KEEP` | `! -name .venv` | `Setup.swift` `python` path, `build_app.sh` |
   | `.repo` | `KEEP`, `_repo_from_origin` | `cp "$RES/repo" "$APP/.repo"` | `build_dmg.sh` writes `Resources/repo` |
   | `.installed-version` | `INSTALLED`, `KEEP` | written last | `Setup.swift` `installed()` |

   Breaks: a new DMG install is undone by an old recovery, or the copy stops recognising itself. Check: `test_dmg_setup_drops_an_unfinished_update`.
5. **Write the new thing before removing the old.** A full disk in between once emptied an installed app folder. Keep the unpack-then-exchange order. Check: `test_a_full_disk_midway_changes_nothing`.
6. **No new work while updating or restarting.** New jobs go through `_submit` (under `_GATE`); avatar creation and `/api/restart` call `_refuse_while_updating`. Route any new way of starting work through one of these. Breaks: the work is accepted, then killed. Check: `test_jobs_and_avatars_are_refused_while_updating`.
7. **Never overwrite a developer's work.** `_blocked` refuses tracked edits, `merge --ff-only` refuses diverged commits, the way back uses `reset --keep`. Keep all three. Check: `test_git_never_goes_back_over_work_made_meanwhile`.
8. **Runtime files stay out of `export-ignore` paths** (`marketing`, `site`, `tests`, `scripts/dmg/*.png`). Breaks: the file is missing from every DMG payload and update, while your checkout works. Installed copies also have no tests to run. Check: `git archive HEAD | tar -t | grep <your file>`.
9. **Commit `uv.lock` with every dependency change.** The updater runs `uv sync --frozen`, which installs from the lock without re-resolving. Check: `uv lock --check`.
10. **Call `uv` through `config.uv()`.** A Finder-started app has a minimal PATH. Check: `grep -rn '"uv"' atelier`.
11. **The launcher stays under 4096 bytes and keeps `cd "<checkout>"`.** `_installed_launcher` and `build_app.sh --install` find it that way. Breaks: updates stop refreshing the app in Applications.
12. **Publishing needs the owner's explicit yes, each time,** after they have seen the notes and the bump. The code repository being private changes nothing here: a release is public. Release notes claim only what was verified for real. "Tell me how to release" is not a yes. The script checks only that the notes file is non-empty.

13. **Whatever is committed at a release tag becomes public, unless `.gitattributes` leaves it out.** Keep machine paths, signing details and private plans out of tracked files, or add the path to `export-ignore`. Breaks: the next snapshot publishes it, and deleting it later leaves it in that repository's history. Check: `git archive HEAD | tar -t`.
14. **Do not rename, delete or make private the releases repository.** Every DMG install has its name in `.repo`, which updates never change. Breaks: those copies stop seeing updates without any message, as happened to installs from the first v0.8.0 DMG (Gotchas). Check: `curl -sI https://github.com/KsiBart/DeNoir-Studio-releases` answers 200 without a login.

## Recipes

### Do a dry run

1. In the checkout that has `main`: `scripts/release.sh patch` (or `minor`, `major`). Git allows `main` in one worktree at a time; `git worktree list` shows which. The script refuses any other branch, so a feature worktree cannot release. If that checkout has uncommitted or unpushed work, stop and ask its owner; do not commit, stash or push it to get past the check.
2. It checks, in order: argument; current branch is `main`; no tracked changes (untracked files are ignored); after `git fetch --tags`, `HEAD` equals `origin/main`; `v<new>` is not already tagged; there are commits since the last tag; `uv run pytest -q` passes.
3. It prints `<releases repository>: old -> new` and the non-merge commit subjects since the last tag, then `Dry run: nothing changed.` It edits and publishes nothing (the fetch updates remote refs, `uv run` may update `.venv`).
4. The suite it runs includes `tests/test_gil.py`, which queues about a second of GPU work and loads no model. The script has no switch to leave it out, and running it here is intended: run the release when no other GPU job is running.

Done when: the output ends with `Dry run: nothing changed.`

### Choose patch, minor or major

From the header of `release.sh`: patch = fixes only, minor = new features, major = breaking change (old settings, data or API no longer work). Read the commit list (`git log --no-merges --format='%h %s' <last tag>..HEAD`; `docs/BACKLOG.md` and `docs/STATUS.md` say what the larger ones do) and `git diff <last tag>..HEAD -- atelier/server.py docs/API.md` for API changes, then propose one with a reason and let the owner decide.

A request for a "patch" does not settle it: if the list holds a new feature, say so before the dry run and propose minor. At 221048e that is the case: 87 commits since `v0.8.0` include FLUX.2 klein, Z-Image, LoRAs, and pose and depth, so the rule gives 0.9.0, not 0.8.1. A release always ships everything on `main`; the script cannot pick out the fixes.

Done when: the owner has named the bump.

### Publish

1. Run the dry run above.
2. Before asking: if this release should ship a newer FaceFusion, `VERSION` in `atelier/engines/facefusion.py` must be changed, tested and on `origin/main` first, then repeat the dry run; check that `README.md` (and the website) still describe the app and that the `AGENTS.md` rule on screen changes is met; generate once with each model changed since the last tag (`AGENTS.md` "Tests"; over the HTTP API on a separate data folder and port, one job at a time); try one real update from the previous release on a spare copy if the updater or dependencies changed.
3. Check the iPhone app against API changes. At this commit the meaning of image `strength` differs from v0.8.0 (`STRENGTH_MARK` in `server.py`); whether the released phone app handles it is (unverified, from session 2026-12-24).
4. Write user-facing notes (New / Fixed / Breaking, `- ` bullets) in `build/release-notes.md` (`mkdir -p build`; `build/` is ignored by git). One line per change a user can see, in plain words, without file names or internals. Cover every visible change in the commit list, and only what was verified for real. The app shows only the first five lines that start with `- `, `* ` or `• `, without headings, so put the five most important first and make each clear on its own; the rest is behind "Full release notes". Shape:

   ```markdown
   **New**
   - <what the user can do now, and where>

   **Fixed**
   - <what went wrong before, now right>
   ```

5. Show the owner the full notes text, the old and new version, and what the yes covers (push of `main` and the tag to the private repository, a snapshot of the tag's files and a GitHub Release in the public one, DMG upload; installed copies offer it within about 6 hours). Name anything not verified. Wait for the yes.
6. `scripts/release.sh <bump> --publish build/release-notes.md`. It runs the dry-run checks again, then:
   1. rewrites `version` in `pyproject.toml`;
   2. `uv lock` and `uv sync` (so this copy reports the new version);
   3. commits `Release v<new>` and tags `v<new>`;
   4. `git push origin main v<new>`;
   5. `scripts/publish_snapshot.sh v<new>`: the tag's files as one commit, with the same tag, in the releases repository (skipped when a copy's releases repository is its own `origin`, as in a fork);
   6. `gh release create` in the releases repository (from here installed copies can update);
   7. `scripts/build_dmg.sh v<new>` (several minutes);
   8. `gh release upload` of the DMG;
   9. prints the iPhone reminder.
7. `gh release view v<new> -R KsiBart/DeNoir-Studio-releases`: not a draft, DMG listed. Check the signature (recipe below); the script does not stop for an unsigned or unnotarized DMG.
8. The iPhone app follows this version number: the script prints a reminder. Pass it on to the owner in the final report ("set the phone app's version to `<new>` before its next build"); it is not part of the yes for this release. That step, and refreshing its copy of `atelier/prompts.json` if the file changed, happens in that app's own codebase; maintainer-local notes are kept outside this repository.

Done when: a copy still on an older version, after **Check for updates** in Settings > About, says `<Name> <new> is available`. The publishing checkout's own app shows "Up to date", which is correct.

### Finish a publish that stopped halfway

Do not rerun `release.sh`: it refuses (dirty tree, `main` differs from `origin/main`, or nothing new since the tag), and that refusal protects you from a double bump. Find the stage, then continue by hand. Publishing steps still need the owner's yes. `<releases>` is `KsiBart/DeNoir-Studio-releases`; without `-R`, `gh` looks at the private repository and finds nothing.

| State | Check | Continue |
|---|---|---|
| Version edited, no commit | `git status` shows `pyproject.toml` | `git restore pyproject.toml uv.lock && uv sync`, then start again |
| Commit and tag local only | `git ls-remote --tags origin v<new>` is empty | `git push origin main v<new>`, then the "Tag pushed, no snapshot" row |
| Push rejected because `origin/main` moved | `git fetch origin`, `git log --oneline main..origin/main`, `git ls-remote --tags origin v<new>` (the push is not atomic: the tag may be up while `main` was rejected) | Stop and ask the owner; the local commit and tag, and a pushed tag, need redoing |
| Tag pushed, no snapshot | `git ls-remote --tags https://github.com/<releases> v<new>` is empty | `scripts/publish_snapshot.sh v<new>` (safe to repeat: it stops when the tag is there), then the next row |
| Snapshot there, no release | `gh release view v<new> -R <releases>` fails | `gh release create v<new> -R <releases> --title "<Name> <new>" --notes-file build/release-notes.md`, then the next row |
| Release exists, DMG missing | `gh release view v<new> -R <releases>` lists no asset | `scripts/build_dmg.sh v<new>`, then `gh release upload v<new> -R <releases> "dist/DeNoir-Studio.dmg"` |

With the DMG missing, installed copies still update (they use the source tarball), but new users have nothing to download. `build_dmg.sh v<new>` takes the payload and version from the tag but the setup scripts and brand from the working tree, so run it on a clean checkout at that release. To replace a bad asset add `--clobber`.

Done when: `gh release view v<new> -R <releases>` lists the DMG and it passes the signature check.

### React to a bad release

1. Tell the owner first. Copies already updated do not go back: only a HIGHER version is offered.
2. Ship a fix as a new patch release.
3. To stop further installs meanwhile, the owner can turn the release into a draft or delete it in the releases repository. Running apps may keep showing the offer for up to 6 hours, but pressing Update asks GitHub again first (`check(force=True)` in `_apply`), so the withdrawn release is not installed.
4. If an installed app no longer starts, use "Repair an installed copy".

Done when: `releases/latest` of the releases repository names the good version.

### Repair an installed copy

- DMG install: download the newest DMG and open its app. It reinstalls only if its version is newer than `.installed-version` or the marker or `.venv` Python is missing. For the same version, quit the app and move `~/Library/Application Support/<name>/app/.installed-version` aside first. Settings, models and results are outside `app/` and stay.
- Checkout install: in the checkout `git status`, then `uv sync`, or double-click `Install DeNoir Studio.command`.
- Log of a failed update: `update.log` in the data folder's `logs/` (overwritten each time).

Done when: the app opens and Settings > About shows the expected version.

### Build a DMG and check signing

Needs: `.venv` in the checkout, `uv` on PATH, `swiftc`, network for `uvx dmgbuild`. It packs the committed `HEAD` (or the ref you pass), so commit first.

1. `scripts/build_dmg.sh` (output `dist/DeNoir-Studio.dmg`, not `build/`).
2. Signing uses the first "Developer ID Application" identity in the keychain (hardened runtime and timestamp on `uv`, the app and the DMG). Without one, the app is ad-hoc signed and the script prints no warning.
3. Notarization and stapling run only if the keychain profile named in `scripts/build_dmg.sh` answers `notarytool history`. Otherwise it prints `signed but not notarized` and still succeeds; this also happens if that probe fails for network reasons.
4. `spctl -a -t open --context context:primary-signature -vv dist/DeNoir-Studio.dmg` and `xcrun stapler validate dist/DeNoir-Studio.dmg`.
5. Payload commit: attach with `hdiutil attach -nobrowse -noautoopen -readonly`, then `gzip -dc "<app>/Contents/Resources/payload.tar.gz" | git get-tar-commit-id`.

Without signing and notarization a downloaded copy is quarantined: the first open needs System Settings > Privacy & Security > Open Anyway. Maintainer-local notes on certificates are kept outside this repository.

Done when: `spctl` says accepted and the payload commit is the one you meant.

### Install an unreleased build over a DMG install

1. Build as above and confirm the app is inside the DMG **before** removing anything.
2. Wait until no job runs (today's `logs/app-YYYY-MM-DD.log` in the data folder gets a `memory-log: running ...` line every 5 s while one does), then quit the app and wait for `python -m atelier.app` to exit.
3. In a backup folder, put the old app from Applications (move it), a copy of `~/Library/Application Support/<name>/app` without `.venv`, and a copy of `~/Library/Application Support/<name>/settings.json`. Copy the new app into Applications with `ditto`.
4. Move `~/Library/Application Support/<name>/app/.installed-version` into the backup folder. Same version number means the old code is otherwise kept.
5. Open the app.

Done when: the installed `app/atelier/` contains a string that only your change has. The version number does not tell you.

### Test a DMG install in isolation

1. To rehearse an update, build from an older release tag (`scripts/build_dmg.sh v<old>`): a DMG built from `HEAD` has the latest version number (or a later commit under the same one), so nothing newer is offered. Attach the DMG read-only (flags above).
2. With a temporary `HOME`, `UV_CACHE_DIR` and `UV_PYTHON_INSTALL_DIR`, run `zsh <Resources>/setup.sh <Resources> <tmp>/support <version> "DeNoir Studio"`. It downloads Python and packages (GBs); ask before doing that.
3. Create `<tmp>/data`, put `{"port": 7870}` in `<tmp>/data/settings.json` (if 7870 is taken, the app picks another free port), then from `<tmp>/support/app`, with the same temporary `HOME` and `UV_*` values: `ATELIER_HOME=<tmp>/data .venv/bin/python -m atelier.app --server`.
4. To exercise a real update, call `curl -X POST http://127.0.0.1:7870/api/updates/apply` while a newer release exists (the server restarts itself on the new code). Then stop your server, detach, delete the temporary folders.

`ATELIER_SETUP_HOME` redirects only `Setup.swift`'s install folder: the app it then starts still uses the real home for settings and data.

Done when: `GET /api/updates` on your port reports the expected `current`, and your normal install is unchanged.

### Change the DMG window

1. Show the owner the design before changing files; keep it the project's own look.
2. Edit `scripts/dmg/background.html`. Icon positions and window size are in `scripts/dmg/settings.py`; the 660 x 420 render size is also written in `scripts/apply_brand.sh`, so change all of them together. Then run `scripts/apply_brand.sh` to render `background.tiff` (needs headless Chrome; it also regenerates brand assets, see [brand](./configuration-brand-and-feature-switches.md)).
3. Keep the light plates under the icon names: Finder draws them in black over a background picture.

Done when: the built DMG, opened in Finder, shows readable names and nothing cut off.

## Gotchas

1. Symptom: Update is refused. -> Cause and fix, by message (code):
   - "a job is running or waiting" (409): finish or cancel jobs.
   - "An update is already running": another request or another copy holds the lock on the app folder.
   - "This checkout has local changes": commit or stash.
   - "git merge --ff-only ... failed": local commits or a diverged branch; merge by hand.
   - "Could not reach GitHub" / "Could not download": network.
   - "Updating Python packages failed": read `update.log`.
   - "Not enough disk space": there is no space check beforehand; free space and retry.
   - "not a git checkout": no `.git` and no `.installed-version`; download a new DMG.
   - "uv not found": install `uv`.
   - "The update is installed, but a job is still running": restart the app when the job is done.
   - "An earlier update was cut off": quit and reopen; if it says it could not be undone, use "Repair an installed copy".
2. Symptom: you edit the checkout and the installed app does not change. -> It is a DMG install with its own copy. `docs/STATUS.md` says the installed app is a launcher, which is true only for `build_app.sh --install`. -> Check the bundle for `payload.tar.gz`. (code)
3. Symptom: the DMG install is replaced by a launcher. -> `build_app.sh --install` (also the `.command` file) deletes `/Applications/<name>.app` before copying. -> On a DMG-installed Mac use `build_dmg.sh`. (code)
4. Symptom: a restart of the checkout app shows unfinished work, or Update cannot fast-forward. -> The launcher runs the live checkout. -> Keep that checkout on `main`; do feature work in a separate worktree. (code)
5. Symptom: no Update button right after publishing. -> That copy already has the version. -> Check a copy that is still on an older version. (code)
6. Symptom: two copies with the same version behave differently. -> `main` moves past a release without a version bump. -> Compare code, not the number. (code)
7. Symptom: `uv run atelier` does not repair an interrupted update. -> `recover()` runs only when `app.py` is `__main__`. -> Start with `python -m atelier.app`. (code)
8. Symptom: a fix in `Setup.swift`, `setup.sh` or the bundled `uv` does not reach users. -> In-app updates replace only `app/`. -> Users need a new DMG; do not make a release depend on a newer setup app or `uv`. (code)
9. Symptom: after a rename, a DMG install keeps the old app name and icon. -> Only a launcher made by `build_app.sh` is rebuilt (`_rebuild`). -> Reinstall from a new DMG. (code)
10. Symptom: after a rename, folders move; after a new bundle id, macOS may ask again for permissions, and the process may sit with no window on a removable-drive prompt (unverified, from session 2026-12-04). -> `move_previous_folders` (also in `Setup.swift`) moves folders once and leaves links; empty new folders are removed first. -> Keep `previous_names`; click Allow on the Mac. (code for the folder move)
11. Symptom: `release.sh` fails on tests. -> It runs the whole suite. `test_the_queue_waits_for_each_clip_of_a_long_video_by_its_own_length` in `tests/test_low_memory.py` has failed under load (unverified, from session 2026-12-24). -> Run that test alone and compare with `main` before calling it a regression; never skip the check.
12. Symptom: `bash -n scripts/release.sh` reports a syntax error. -> The script is zsh. -> `zsh -n`. (code)
13. Symptom: `release.sh` hangs on a pager after you edit it. -> The `--no-pager` flag was dropped. -> Keep `git --no-pager log`. (code)
14. Symptom: a second DMG setup fails copying `uv` after you edit `setup.sh`. -> The older copy can be read-only. -> Keep `install -m 755`, not `cp`. (code)
15. Symptom: macOS blocks a downloaded app. -> The DMG was not signed and notarized. -> Publish only one that passes the signature check. (code)
16. Symptom: you look for a Mac App Store or TestFlight build of the Mac app. -> There is none: first launch downloads Python and engines, which a sandboxed app cannot do (the reason is unverified, from session 2026-12-04). -> Ship the Developer ID DMG.
17. Symptom: `scripts/build_marketing.sh` fails or changes a running app. -> It uses port 7860, where your own app may be; after six screenshots it reads a `monitor_layout` setting that no longer exists and stops with `KeyError`. -> Repair it and point it at a test server before use (recipe in [brand](./configuration-brand-and-feature-switches.md)). (code)

18. Symptom: a DMG install says "Up to date" although a newer release exists. -> `app/.repo` names the code repository, which is private since 2026-12-25: installs from the v0.8.0 DMG published before that date, and from DMGs built before f521e9c. -> Quit the app, put `KsiBart/DeNoir-Studio-releases` into `~/Library/Application Support/<name>/app/.repo`, open it again; or install the DMG of a HIGHER version, whose setup writes `.repo` anew. The republished v0.8.0 DMG does not help: `Setup.swift` skips the setup when the installed version is the same. (code)

## Verify

```bash
uv run pytest -q tests/test_updates.py tests/test_update_safety.py tests/test_installer_edges.py   # all pass
zsh -n scripts/release.sh scripts/build_dmg.sh scripts/build_app.sh scripts/dmg/setup.sh          # silent
uv lock --check                                                                                  # lock matches pyproject
git archive HEAD | tar -t | grep -E '^(tests|marketing|site)/|scripts/dmg/.*png'                  # prints nothing
```

These tests use temporary folders and stand-ins for GitHub and mostly for `uv`. They do not prove a real update: for updater or dependency changes, also rehearse one on a spare copy. [`docs/STATUS.md`](../STATUS.md) records rehearsals on DMG-style copies: failures and a crash (2026-12-20), and a full update from the public releases repository of a copy installed by the DMG's `setup.sh` (2026-12-25).

## Related

- [Orientation and architecture](./orientation-and-architecture.md), [Local setup and tests](./setup-testing-and-verify-loop.md)
- [Data folder, history and migrations](./data-storage-and-migrations.md), [HTTP API and network access](./http-api-and-lan-security.md) (updates are never reachable from the LAN)
- [Job queue](./job-queue-and-engine-lifecycle.md), [Model updates](./model-catalog-and-downloads.md), [Brand](./configuration-brand-and-feature-switches.md), [Diagnostics](./diagnostics-tools-and-troubleshooting.md)
- [`docs/ARCHITECTURE.md`](../ARCHITECTURE.md) "Updates" and "Releasing": mostly right, but "Updates" compares the tag with `pyproject.toml` (the code uses the installed package version) and "Releasing" leaves out the `uv sync`, DMG build and upload steps of `release.sh`.
- Stale: `README.md`, `docs/ARCHITECTURE.md` and comments in the build scripts say "Settings > Updates"; the screen is Settings > About. [`docs/STATUS.md`](../STATUS.md) "installed app is a launcher" holds only for checkout installs, and its test count, date and roadmap are old.
