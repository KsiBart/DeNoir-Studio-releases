"""App updates from GitHub releases.

Atelier runs either from a git checkout (scripts/build_app.sh), where an update fast-forwards the checkout to the
release tag, or from the folder the DMG's setup app installed (scripts/build_dmg.sh, marked by .installed-version),
where an update replaces the code with the release's source tarball. Both then run `uv sync` and restart. A git
checkout with local edits or commits that the release doesn't contain is never touched: it says so and leaves
updating to the developer.

Releases are read from the public releases repository (brand.json `releases_repo`): one snapshot commit, tag and
GitHub release per version, made by scripts/publish_snapshot.sh. The code itself may live in a private repository;
a git checkout still fast-forwards from its own origin, where the same tag exists.

A release is a GitHub release whose tag is `v<version>` (e.g. v0.2.0) and whose version is newer than
pyproject.toml's. Checks run on launch and every 6 hours while `check_updates` is on; nothing is downloaded until
the user presses Update.

A failed update puts the previous version back. The new code is unpacked in a folder next to the app's (stage()) and
changes places with the old one by renames, so the app folder always holds a whole version; the old code stays there
until the packages are in too. recover() finishes the way back when the Mac or the app stopped in between.
"""

import contextlib
import ctypes
import errno
import fcntl
import gzip
import http.client
import importlib.metadata
import json
import os
import shutil
import subprocess
import tarfile
import threading
import time
import urllib.error
import urllib.request
import zlib
from pathlib import Path

from . import config

ROOT = Path(__file__).resolve().parent.parent  # the folder the app runs from
CHECK_EVERY = 6 * 3600
RETRY_AFTER = 60  # seconds after a failed check (the app often starts before Wi-Fi is up); doubles up to CHECK_EVERY
INSTALLED = ROOT / ".installed-version"  # written by the DMG's setup app: this copy updates from tarballs
RESTARTED = "ATELIER_RECOVERED"  # set for the one restart after recover(), so a start never restarts twice
JOURNAL = 1  # journal.json's format. The release being installed reads what this one wrote: keep reading old formats
START_WAIT = 180  # seconds a start waits for packages to download: there is no window yet. The next start goes on with it
BUSY_WAIT = 20  # seconds a start waits for another copy that is replacing the code
KEEP = {".venv", ".repo", ".installed-version"}  # survive a tarball update


def _repo_from_origin() -> str:
    """The GitHub owner/name whose releases this copy follows: .repo (DMG installs), else the brand's public releases
    repository when this is a checkout of the brand's own code (that repository may be private), else the checkout's
    origin, so a fork follows its own releases."""
    if (ROOT / ".repo").exists():
        return (ROOT / ".repo").read_text().strip()
    public = config.BRAND.get("releases_repo") or config.BRAND["repo"]
    try:
        url = subprocess.run(["git", "remote", "get-url", "origin"], cwd=ROOT, capture_output=True, text=True, timeout=10).stdout.strip()
        if "github.com" in url:
            origin = url.split("github.com", 1)[1].lstrip(":/").removesuffix(".git")
            return public if origin.lower() == config.BRAND["repo"].lower() else origin
    except (OSError, subprocess.SubprocessError):
        pass
    return public


REPO = _repo_from_origin()
_state = {"checked": 0.0, "latest": None, "error": None, "updating": False}
_lock = threading.Lock()


def current() -> str:
    try:
        return importlib.metadata.version(config.APP_PKG)
    except importlib.metadata.PackageNotFoundError:
        return "0.0.0"


def _parse(v: str) -> tuple[int, ...]:
    v = v.lstrip("v").split("-")[0].split("+")[0]
    return tuple(int(p) for p in v.split(".") if p.isdigit())


def newer(a: str, b: str) -> bool:
    """True when version a is newer than b."""
    return _parse(a) > _parse(b)


def _git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=120)


def _fetch_latest() -> dict | None:
    req = urllib.request.Request(
        f"https://api.github.com/repos/{REPO}/releases/latest",
        headers={"Accept": "application/vnd.github+json", "User-Agent": f"{config.BRAND['short_name']}-updater"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 404:  # no releases published yet
            return None
        raise
    return {"version": data["tag_name"].lstrip("v"), "tag": data["tag_name"], "notes": data.get("body") or "",
            "url": data["html_url"], "published": data.get("published_at")}


def check(force: bool = False) -> dict:
    """Ask GitHub for the latest release (cached for CHECK_EVERY unless forced)."""
    with _lock:
        fresh = time.time() - _state["checked"] < CHECK_EVERY
    if force or not fresh:
        try:
            latest = _fetch_latest()
            with _lock:
                _state.update(latest=latest, error=None, checked=time.time())
        except Exception as e:  # offline is normal for a local app: report it, never raise
            with _lock:
                _state.update(error=f"Could not reach GitHub ({type(e).__name__})")  # `checked` stays: the next check asks again
    return status()


def status() -> dict:
    with _lock:
        s = dict(_state)
    latest = s["latest"]
    return {
        "current": current(),
        "latest": latest,
        "available": bool(latest and newer(latest["version"], current())),
        "checked": s["checked"],
        "error": s["error"],
        "updating": s["updating"],
        "blocked": _blocked(),
    }


def _blocked() -> str | None:
    """Why this copy can't be updated in place, or None."""
    if not (ROOT / ".git").exists():
        if INSTALLED.exists():
            return None
        return f"This copy of {config.DISPLAY_NAME} is not a git checkout. Download the new version from GitHub."
    if _git("status", "--porcelain", "--untracked-files=no").stdout.strip():
        return "This checkout has local changes. Commit or stash them, then update with git."
    return None


def _uv() -> str:
    return config.uv()


def stage() -> Path:
    """Where a tarball update is unpacked, and where the old code waits until it is done: next to ROOT, so on its volume."""
    return ROOT.parent / f".{ROOT.name}-update"


def _inode(path: Path) -> int | None:
    try:
        return path.lstat().st_ino
    except FileNotFoundError:
        return None


def _exchange(a: Path, b: Path) -> None:
    """Swap two paths in one step (there is no moment without an app folder), or move the only one that exists."""
    if not os.path.lexists(b):
        a.rename(b)
    elif not os.path.lexists(a):
        b.rename(a)
    elif ctypes.CDLL(None, use_errno=True).renamex_np(os.fsencode(a), os.fsencode(b), 2):  # 2: RENAME_SWAP (APFS)
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(a))


def _replace_code(src: Path) -> None:
    """Swap this copy's code for the release in src, keeping KEEP (the venv, the repo name, the install marker). The old
    code ends up in src, and journal.json next to src says what to put back: _put_back, here or at the next start."""
    old = {i.name: _inode(i) for i in ROOT.iterdir() if i.name not in KEEP}
    new = [i.name for i in src.iterdir() if i.name not in KEEP and not os.path.lexists(ROOT / i.name)]
    journal, pending = src.parent / "journal.json", (src.parent / "resync").exists()  # pending: an earlier update's
    with open(journal.with_suffix(".tmp"), "w") as f:
        json.dump({"format": JOURNAL, "src": src.name, "old": old, "new": new}, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, journal)
    try:
        for name in [*old, *new]:
            _exchange(ROOT / name, src / name)
    except Exception:
        _put_back(journal)
        if not pending:  # the packages were not touched yet
            (src.parent / "resync").unlink()
        raise


def _put_back(journal: Path) -> None:
    """Undo _replace_code, however far it got. Old items are told by their inode, so doing it twice is harmless. The
    journal becomes `resync`: the old code is back, its packages may not be (_resync)."""
    j = json.loads(journal.read_text())
    if j["format"] != JOURNAL:
        raise ValueError(f"journal format {j['format']}")
    src = journal.parent / j["src"]
    for name, inode in j["old"].items():
        if _inode(src / name) == inode:
            _exchange(ROOT / name, src / name)
    for name in j["new"]:
        if os.path.lexists(ROOT / name):
            _exchange(ROOT / name, src / name)
    (journal.parent / "installed").unlink(missing_ok=True)  # the new version's number
    journal.replace(journal.parent / "resync")


def _clear_stage() -> None:
    """Remove what an update left, but not a `resync` still to do."""
    if not stage().exists():
        return
    for item in stage().iterdir():
        if item.name != "resync":
            shutil.rmtree(item, ignore_errors=True) if item.is_dir() else item.unlink(missing_ok=True)
    with contextlib.suppress(OSError):  # not empty: resync
        stage().rmdir()


def _download_release(tag: str) -> None:
    """Download the release's source tarball from GitHub and put it in place of the current code."""
    url = f"https://github.com/{REPO}/archive/refs/tags/{tag}.tar.gz"
    req = urllib.request.Request(url, headers={"User-Agent": f"{config.BRAND['short_name']}-updater"})
    _clear_stage()  # an earlier try's; recover() has used what it needed
    stage().mkdir(exist_ok=True)
    archive = stage() / "release.tar.gz"
    with urllib.request.urlopen(req, timeout=60) as r, open(archive, "wb") as f:
        shutil.copyfileobj(r, f)
    with gzip.open(archive) as g:  # tarfile takes an archive cut off near its end; gzip's own checksum does not
        while g.read(1 << 20):
            pass
    with tarfile.open(archive) as t:
        t.extractall(stage() / "src", filter="data")
    (top,) = (stage() / "src").iterdir()  # GitHub wraps the tree in <repo>-<version>/
    if not (top / "pyproject.toml").exists() or not (top / Path(__file__).parent.name).is_dir():
        raise RuntimeError("The download is not a release of this app.")
    code = stage() / "code"
    top.rename(code)
    _replace_code(code)


class Busy(RuntimeError):
    pass


@contextlib.contextmanager
def _only_one():
    """One update (or recovery) at a time for this folder, over every running copy of the app. A restart frees it."""
    fd = os.open(ROOT, os.O_RDONLY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Busy("An update is already running.") from None
        yield
    finally:
        os.close(fd)


_stuck = False  # this start found an unfinished update and could not undo it


def _finish() -> None:
    """After the journal is gone: the new version's number, then the leftovers. A crash in between ends here too."""
    number = stage() / "installed"
    try:
        if number.exists():
            number.replace(INSTALLED)
        _clear_stage()
    except OSError as e:  # the update itself is in
        _log(f"after the update: {e!r}")


def recover() -> bool:
    """At start, before anything outside the standard library is imported: an update that was cut off (a crash, a power
    cut) goes back to the previous version; a finished one's leftovers go. True when the code changed: this process then
    has to start again, once (RESTARTED). Never raises, as the app should start if it can; but it exits while another
    copy is replacing the code, which would mix two versions in this one."""
    global _stuck
    if os.environ.pop(RESTARTED, None) or not stage().exists():
        return False
    journal, deadline, waited = stage() / "journal.json", time.monotonic() + BUSY_WAIT, False
    while True:
        try:
            with _only_one():
                if not journal.exists():
                    if (stage() / "resync").exists():
                        _resync(START_WAIT)
                    _finish()
                    return waited
                _put_back(journal)
                try:
                    _clear_stage()  # in here: whatever it trips over, the code changed and this process has to start again
                    _resync(START_WAIT)  # the packages may be the new version's already
                    _clear_stage()
                except Exception as e:
                    _log(f"after an unfinished update: {e!r}")
                return True
        except Busy:
            if not journal.exists():  # it only downloads so far, or it is done
                return waited
            if time.monotonic() > deadline:
                raise SystemExit(f"Another copy of {config.DISPLAY_NAME} is updating. Open this one again when it is done.") from None
            waited = True
            time.sleep(0.2)
        except Exception as e:
            _stuck = journal.exists()
            _log(f"could not recover from an unfinished update: {e!r}")
            return waited


def _installed_launcher() -> bool:
    """Is there an app in /Applications whose launcher runs this checkout? (Found by content: works for any app name.)"""
    for exe in Path("/Applications").glob("*.app/Contents/MacOS/*"):
        try:
            if exe.stat().st_size < 4096 and f'cd "{ROOT}"' in exe.read_text(errors="ignore"):
                return True
        except OSError:
            continue
    return False


def _rebuild() -> None:
    """Rebuild the launcher app so a new icon or name arrives with the update. The code is already updated, so a
    failure here is logged, not raised: the app still runs."""
    script = ROOT / "scripts/build_app.sh"
    if not script.exists():
        return
    args = [str(script), "--install"] if _installed_launcher() else [str(script)]
    env = os.environ | {"PATH": f"{Path(_uv()).parent}:{os.environ.get('PATH', '/usr/bin:/bin')}"}
    try:
        r = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=300, env=env)
    except (OSError, subprocess.SubprocessError) as e:
        return _log(f"{script.name}: {e}")
    if r.returncode:
        _log(r.stdout + r.stderr)


def _log(text: str) -> None:
    with contextlib.suppress(OSError):  # a full disk must not stop the way back
        (config.LOGS / "update.log").write_text(text)


def _sync(*more: str, timeout: int = 1800) -> None:
    r = subprocess.run([_uv(), "sync", "--frozen", *more], cwd=ROOT, capture_output=True, text=True, timeout=timeout)
    if r.returncode:
        _log(r.stdout + r.stderr)
        raise RuntimeError(f"Updating Python packages failed. See {config.LOGS / 'update.log'}.")


def _online() -> bool:
    """Does the package index answer? Known within 5 seconds: a name lookup can hang far past urlopen's timeout."""
    answers = []

    def ask():
        with contextlib.suppress(OSError, http.client.HTTPException):
            try:
                urllib.request.urlopen(urllib.request.Request("https://pypi.org/simple/", method="HEAD"), timeout=4).close()
            except urllib.error.HTTPError:  # it answered
                pass
            answers.append(True)

    t = threading.Thread(target=ask, daemon=True)
    t.start()
    t.join(5)
    return bool(answers)


def _resync(wait: int = 600) -> None:
    """The packages of the code that is back. uv's cache nearly always still has them, so that comes first: an offline
    Mac is not kept waiting. `resync` stays until it worked, and the next start tries again."""
    try:
        _sync("--offline", timeout=60)  # under a second on an M5 Ultra
    except (RuntimeError, OSError, subprocess.SubprocessError):
        if not _online():
            raise
        _sync(timeout=wait)
    (stage() / "resync").unlink(missing_ok=True)


def _words(e: Exception) -> str:
    """What went wrong, for Settings."""
    if isinstance(e, RuntimeError):
        return str(e)
    if isinstance(e, subprocess.TimeoutExpired):
        return f"{Path(e.cmd[0]).name} {e.cmd[1]} took too long."
    if isinstance(e, urllib.error.HTTPError):
        return f"GitHub answered {e.code} to the download."
    if isinstance(e, (tarfile.TarError, EOFError, zlib.error, gzip.BadGzipFile)):
        return "The download was incomplete or damaged. Try again."
    if isinstance(e, (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException)):
        return "Could not download the update from GitHub. Check the connection and try again."
    if isinstance(e, OSError) and e.errno == errno.ENOSPC:
        return "Not enough disk space for the update."
    return f"The update failed ({type(e).__name__}: {e})."


def _head() -> str:
    return _git("rev-parse", "HEAD").stdout.strip()


def _undo(before: str, after: str) -> str:
    """Back to the previous version after a failed update; says what it left. before, after: the checkout's commits
    around the merge ("" for a tarball update; after is "" when the merge did not finish)."""
    journal, again = stage() / "journal.json", f"If it does not start, run uv sync in {ROOT}."
    if journal.exists():
        _put_back(journal)
        again = "That is tried again at the next start."
    elif before and (after := after or _head()) != before:
        # only what the merge itself did: never over an edit or a commit made meanwhile (--keep refuses those too)
        if _head() != after or _git("status", "--porcelain", "--untracked-files=no").stdout.strip() or _git("reset", "--keep", before).returncode:
            return f"The checkout changed meanwhile, so it stays on the new version ({after[:7]}; it was {before[:7]}). Run uv sync in {ROOT} to finish."
    else:
        return "Nothing was changed."
    try:
        _resync()  # usually nothing to do: uv installs only once everything is downloaded
    except Exception:
        return f"The previous version is back, but its packages could not be checked. {again}"
    return "The previous version is back."


def begin() -> bool:
    """Mark an update as running; False when one already is. The server does it before apply, with its own checks."""
    with _lock:
        if _state["updating"]:
            return False
        _state["updating"] = True
        return True


def end() -> None:
    with _lock:
        _state["updating"] = False


def updating() -> bool:
    return _state["updating"]


def apply() -> None:
    """Fast-forward to the latest release, sync dependencies and rebuild the app. Raises RuntimeError with a readable
    message on any problem, with the previous version back in place."""
    with _only_one():
        mine = begin()
        try:
            _apply()
        finally:
            if mine:
                end()


def _apply() -> None:
    st = check(force=True)
    if st["error"]:
        raise RuntimeError("Could not reach GitHub. Check the connection and try again.")
    if not st["available"]:
        raise RuntimeError("Already up to date.")
    if st["blocked"]:
        raise RuntimeError(st["blocked"])
    tag, before, after = st["latest"]["tag"], "", ""
    _uv()  # not there: say so before anything changes
    journal, number = stage() / "journal.json", stage() / "installed"
    if journal.exists() and _stuck:  # this start tried to go back and could not: opening it again won't help
        raise RuntimeError("An earlier update was cut off and could not be undone. Download the newest version from "
                           f"https://github.com/{REPO}/releases/latest and open it: it installs over this one. Your models, "
                           "pictures and settings stay.")
    if journal.exists():  # going back failed since this start: the next one tries it again
        raise RuntimeError(f"An earlier update was cut off. Quit {config.DISPLAY_NAME} and open it again, then update.")
    try:
        if (ROOT / ".git").exists():
            before = _head()
            for args in (("fetch", "--tags", "origin"), ("merge", "--ff-only", tag)):
                r = _git(*args)
                if r.returncode:
                    raise RuntimeError(f"git {' '.join(args)} failed: {(r.stderr or r.stdout).strip()[:300]}")
            after = _head()
        else:
            _download_release(tag)
        _sync()
        if INSTALLED.exists():
            stage().mkdir(exist_ok=True)
            number.write_text(st["latest"]["version"])
        (stage() / "resync").unlink(missing_ok=True)
        journal.unlink(missing_ok=True)  # from here on the new version stays, and only then gets its number
    except Exception as e:
        try:
            left = _undo(before, after)
        except Exception as e2:
            _log(f"{e!r}\nand going back: {e2!r}")
            left = f"Going back to the previous version failed too: quit {config.DISPLAY_NAME} and open it again."
        if not journal.exists():
            _clear_stage()
        raise RuntimeError(f"{_words(e)} {left}".strip()) from e
    _finish()
    if not INSTALLED.exists():
        _rebuild()  # the DMG's setup app needs no rebuild: it runs whatever code is installed


def _check_forever() -> None:
    retry = RETRY_AFTER
    while True:
        failed = bool(config.settings()["check_updates"] and check()["error"])
        time.sleep(retry if failed else CHECK_EVERY)
        retry = min(retry * 2, CHECK_EVERY) if failed else RETRY_AFTER


def start_background_checks() -> None:
    threading.Thread(target=_check_forever, daemon=True, name="update-check").start()
