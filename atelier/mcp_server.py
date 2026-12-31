"""MCP server: lets any agent (Claude Code, Codex, Cursor, …) generate images and video with the running Atelier.

Run by the agent over stdio:  uv --directory <repo> run atelier-mcp
(that command runs in the repo folder, so every path an agent passes must be absolute)
It is a thin client of the local REST API (see server.py): jobs go into the same queue as the app's, show up live
in the app and its Gallery, and run one at a time. Atelier must be open (or `--server` running); the address is read
from <settings folder>/server.json, which the app writes at every start.
"""

import asyncio
import http.client
import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError  # the only exception whose text reaches the agent

from . import config

mcp = MCPServer(config.DISPLAY_NAME, instructions=(
    "Local image and video generation on this Mac. Each call waits for the result and returns absolute file paths. "
    "Jobs run one at a time; a video can take a few minutes."
))


class _TimedOut(ToolError):
    """The app did not answer in time (a poll may be repeated, the job is still there)."""


class _Gone(ToolError):
    """The app is not there (not started, quit, or crashed)."""


def _not_running() -> ToolError:
    return _Gone(f"{config.DISPLAY_NAME} is not running: open the app (or `uv run python -m atelier.app --server`).")


def _base() -> str:
    try:
        return json.loads((config.APP_DIR / "server.json").read_text())["url"]
    except (OSError, ValueError, KeyError, TypeError):
        raise _not_running() from None


def _call(method: str, path: str, body=None, raw: bytes | None = None, timeout: float = 30):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(_base() + path, data=data, method=method,
                                 headers={"Content-Type": "application/octet-stream" if raw else "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read() or b"{}").get("detail")
        except (ValueError, AttributeError):  # an HTML or plain-text error page, or a JSON list
            detail = None
        raise ToolError(detail if isinstance(detail, str) and detail else f"HTTP {e.code}") from None
    except (TimeoutError, urllib.error.URLError) as e:
        if isinstance(e, TimeoutError) or isinstance(e.reason, TimeoutError):
            raise _TimedOut(f"{config.DISPLAY_NAME} did not answer in {timeout:g} s") from None
        raise _not_running() from None
    except (ConnectionError, http.client.HTTPException):  # the app quit or crashed with our request open
        raise _Gone(f"{config.DISPLAY_NAME} closed the connection: it quit or crashed. Open it again; "
                        "a job that was running is lost.") from None


async def _upload(path: str) -> str:
    file = Path(path).expanduser()
    if not file.is_file():
        raise ToolError(f"not a file: {path} (give the absolute path of a file on this Mac)")
    try:
        data = file.read_bytes()
    except OSError as e:  # macOS keeps Desktop, Documents and Downloads from an agent that was not allowed in
        raise ToolError(f"can't read {path}: {e.strerror or type(e).__name__}") from None
    name = urllib.parse.quote(file.name, safe="")  # spaces and non-ASCII (macOS screenshots) must not break the URL
    return (await asyncio.to_thread(_call, "PUT", f"/api/uploads/{name}", raw=data, timeout=600))["name"]


async def _run(kind: str, model: str, params: dict, ctx: Context) -> dict:
    try:
        job = await asyncio.to_thread(_call, "POST", "/api/jobs", {"kind": kind, "model": model, "params": params})
    except _TimedOut as e:  # it may have arrived: an agent that simply tries again would make it twice
        raise ToolError(f"{e}. The job may be in its queue all the same: look in the app before you try again.") from None
    return await _run_existing(job, ctx)


POLL_TIMEOUT = 30  # seconds one poll may take (it asks the app to wait 2 s); a busy app can be slower
POLL_RETRIES = 5  # timed-out polls in a row before the job is given up


async def _cancel(job_id: str) -> None:
    try:
        await asyncio.to_thread(_call, "POST", f"/api/jobs/{job_id}/cancel", timeout=10)
    except ToolError:  # the app is gone or the job already ended: nothing left to stop
        pass


async def _run_existing(job: dict, ctx: Context) -> dict:
    jid, slow = job["id"], 0
    try:
        while job["state"] in ("queued", "running"):
            try:
                job = await asyncio.to_thread(_call, "GET", f"/api/jobs/{jid}?wait=2", timeout=POLL_TIMEOUT)
                slow = 0
            except _TimedOut:  # a busy app (a model loading) answers late: ask again, the job goes on
                slow += 1
                if slow >= POLL_RETRIES:
                    await _cancel(jid)
                    raise ToolError(f"{config.DISPLAY_NAME} stopped answering while the job was running; "
                                    "it was asked to cancel the job. Look in the app before you try again.") from None
                continue
            except _Gone:  # the app quit or crashed: the job cannot be followed (and did not finish)
                raise ToolError(f"{config.DISPLAY_NAME} quit while the job was running, so it did not finish. "
                                "Open the app and run it again.") from None
            await ctx.report_progress(job["progress"], 1.0, job["stage"] or job["state"])
    except asyncio.CancelledError:  # the agent gave up: don't leave the GPU busy for nobody
        await _cancel(jid)
        raise
    if job["state"] != "done":
        raise ToolError(job["error"] or f"job {job['state']}")
    return {"job_id": job["id"], "files": job["files"], "seed": job["params"].get("seed"),
            "seconds": round(job["finished"] - job["started"], 1)} | ({"identity": job["params"]["identity"]} if "identity" in job["params"] else {})


@mcp.tool()
async def generate_image(
    prompt: str,
    ctx: Context,
    width: int | None = None,
    height: int | None = None,
    count: int = 1,
    negative_prompt: str = "",
    seed: int | None = None,
    steps: int | None = None,
    model: str = "qwen-image-2.1",
    image_path: str | None = None,
    strength: float | None = None,
    edit_path: str | None = None,
    avatar: str | None = None,
    avatars: list[str] | None = None,
    vary_expression: bool | None = None,
    vary_hair: bool = False,
    loras: list[dict] | None = None,
    pose_path: str | None = None,
    depth_path: str | None = None,
    control_strength: float | None = None,
) -> dict:
    """Generate 1-8 images from a text prompt and return their PNG paths.

    width/height: 64 to 8192, snapped to the model's grid (e.g. 1360x768 for 16:9; big sizes need a lot of memory);
    default 1024x1024, or with image_path the start image's own shape at about 1 MP. With image_path give both or
    neither: one alone is refused (the other side would be a guess).
    model: "qwen-image-2.1" (best), "qwen-image-2.1-turbo" (fast, 8 steps), "flux2-klein-4b" (small and quick, 4 steps),
    "z-image-turbo" (photoreal, strong text, 8 steps) or "z-image" (the full Z-Image, 28 steps, ~45 s); see list_models.
    The two Qwen models do everything below; beyond text to image, flux2-klein-4b: edit and area and image_to_image and lora
    (edit_path, image_path + strength, loras; a marked area only in the app and the HTTP API); z-image-turbo: image_to_image and lora and control
    (image_path + strength, loras, pose_path or depth_path);
    z-image: image_to_image and negative_prompt and guidance and lora. What a model lacks is refused with
    "<model> can't edit photos / draw avatars". A model the Mac has too little memory for is refused with
    "<model> needs a Mac with N GB of memory or more" (list_models: fits, needs_gb).
    image_path + strength (0.05-1, default 0.6): image to image, starting from that local file (always an absolute
    path: relative ones resolve against the app's repo folder, not yours); strength is how much
    of it changes (0.2 stays close, 1.0 a new picture). Below 0.05 is refused: nothing would change.
    edit_path: edit that local photo (absolute path) instead, never together with image_path or strength; the prompt is the instruction ("change her jacket to a red raincoat")
    and the rest of the photo (person, pose, background) is kept. width/height then follow the photo.
    avatar: an avatar id or name (see list_avatars): the image shows that same person, the prompt is the scene ("on a
    beach at sunset, white linen shirt"). The result also has "identity": each image's face match (0-1, >0.5 = same person).
    avatars: 2-3 avatar ids or names in one picture; name them in the prompt ("Mira and Tomas play chess in a cafe").
    "identity" is then {avatar id: match} per image. With edit_path the avatars are put into that photo.
    vary_expression (one avatar): by default each image gets a random expression and head angle unless the prompt names
    one; True: every image after the first gets its own even then; False: none added. vary_hair: each its own hairstyle.
    loras: up to 3 of {"name": a file from list_loras, "scale": strength, -2 to 2, default 1}: LoRA files from the app's
    LoRA folder, for a model whose features include lora and that the file fits (list_loras: fits). Never a path. Works
    with image_path and edit_path, not with avatars. They are baked into the model when it loads, so a job with other
    LoRAs or strengths loads the model again first (about 4 s on flux2-klein-4b, about 10 s on the others, files in the cache).
    A file for another model is refused ("The LoRA <file> is made for <base>, not for <model>"). Most LoRAs do little
    without their trigger phrase in the prompt: put one of list_loras' triggers in it (start the prompt with it); when
    a file names none, its model card says which.
    pose_path / depth_path (z-image-turbo only; one of them, not with image_path, edit_path or avatars): an absolute path
    to a local photo whose people's pose, or whose layout in depth, the new picture follows; the prompt decides everything
    else. Without width and height the result takes the photo's shape. control_strength (0.1-1, default 0.8): how
    closely. Needs the model z-image-turbo-control installed (list_models: state).
    """
    image_path, edit_path = _given(image_path), _given(edit_path)
    if image_path and edit_path:
        raise ToolError("image_path and edit_path together: pick one (image_path redraws a photo, edit_path edits it)")
    if strength is not None and not image_path:
        raise ToolError("strength only goes with image_path (image to image); it does nothing without it")
    pose_path, depth_path = _given(pose_path), _given(depth_path)
    if len(guides := [p for p in (pose_path, depth_path) if p]) > 1 or (guides and (image_path or edit_path)):
        raise ToolError("pose_path, depth_path, image_path and edit_path: pick one")
    if control_strength is not None and not guides:
        raise ToolError("control_strength only goes with pose_path or depth_path")
    if (image_path or guides) and not edit_path:
        _both_sizes(width, height)
    params = {"prompt": prompt, "width": width or 1024, "height": height or 1024, "count": count,
              "negative_prompt": negative_prompt, "seed": seed}
    if loras:
        params["loras"] = loras
    if steps:
        params["steps"] = steps
    if who := await _team(avatar, avatars):
        params |= who | {"vary_expression": vary_expression, "vary_hair": vary_hair}
    if edit_path:
        params["edit_image"] = await _upload(edit_path)
    elif image_path:
        params |= {"image": await _upload(image_path), "strength": strength if strength is not None else 0.6}
        if width is None and height is None:
            params["shape"] = "original"
    elif guides:
        params |= {"control": "pose" if pose_path else "depth", "control_image": await _upload(guides[0]),
                   "control_strength": control_strength if control_strength is not None else 0.8}
        if width is None and height is None:
            params["shape"] = "original"
    return await _run("image", model, params, ctx)


@mcp.tool()
async def generate_video(
    ctx: Context,
    prompt: str = "",
    seconds: int = 5,
    width: int | None = None,
    height: int | None = None,
    fast: bool = False,
    negative_prompt: str = "",
    seed: int | None = None,
    image_path: str | None = None,
    end_image_path: str | None = None,
    avatar: str | None = None,
    avatars: list[str] | None = None,
) -> dict:
    """Generate a 2-90 s video with sound (MP4) from a prompt, optionally starting from a local image (image_path:
    an absolute path). seconds outside 2-90 is moved to the nearest end. Longer than
    15 s: clips of up to 15 s made one after another, each starting from the last frame, joined into one MP4
    (a 60 s video takes about four times as long as a 15 s clip).

    prompt: required without image_path. With image_path it may be empty: the photo comes to life with natural,
    subtle motion and a steady camera.

    end_image_path: a picture the video ends on (up to 15 s), with image_path as its first one or without.

    width/height: 1280x704 (16:9, the default), 704x1280 (9:16) or 960x960 (1:1); give both or neither (one alone is
    refused). With image_path and no width/height the video keeps the start image's shape (a 3:4 photo stays portrait) at about the same pixel count.
    fast=True: one pass, quicker, lower quality.
    avatar: an avatar id or name (see list_avatars): the video shows that same person. Without image_path a start frame
    of the avatar in the scene is drawn first (about a minute more). avatars: 2-3 of them, named in the prompt.
    """
    image_path = _given(image_path)
    _both_sizes(width, height)
    fps = 24
    params = {"prompt": prompt, "width": width or 1280, "height": height or 704, "fps": fps, "frames": max(2, min(90, seconds)) * fps + 1,
              "fast": fast, "negative_prompt": negative_prompt, "seed": seed}
    params |= await _team(avatar, avatars)
    if image_path:
        params["image"] = await _upload(image_path)
        if width is None and height is None:
            params["shape"] = "original"
    if end_image_path := _given(end_image_path):
        params["end_image"] = await _upload(end_image_path)
    return await _run("video", "ltx-2.5", params, ctx)


def _given(path: str | None) -> str | None:
    """Some agents send "" for an optional argument they leave out."""
    return path if path and path.strip() else None


def _both_sizes(width: int | None, height: int | None) -> None:
    if (width is None) != (height is None):
        raise ToolError("give both width and height, or neither: with only one the other side would be a guess")


async def _team(avatar: str | None, avatars: list[str] | None) -> dict:
    names = list(avatars or []) + ([avatar] if avatar else [])
    return {"avatars": [await _avatar_id(n) for n in names]} if names else {}


async def _avatar_id(avatar: str) -> str:
    found = await asyncio.to_thread(_call, "GET", "/api/avatars")
    for a in found:
        if avatar in (a["id"], a["name"]) or avatar.lower() == a["name"].lower():
            return a["id"]
    raise ToolError(f"no avatar {avatar!r}; have: {', '.join(a['name'] for a in found) or 'none'}")


@mcp.tool()
async def list_avatars() -> list[dict]:
    """Avatars: reusable people to put in images and videos (generate_image / generate_video with avatar=...)."""
    found = await asyncio.to_thread(_call, "GET", "/api/avatars")
    return [{"id": a["id"], "name": a["name"], "description": a["description"], "state": a["state"], "error": a["error"]} for a in found]


@mcp.tool()
async def create_avatar(name: str, ctx: Context, description: str = "", photo_paths: list[str] | None = None,
                        person: int | None = None) -> dict:
    """Create an avatar: a fictional person to reuse in images and videos. An avatar is always one person.

    description: what the person looks like (age, face, hair, eyes, marks); the app draws a front portrait, a side view
    and a full body (about a minute or two); it is ready at once.
    photo_paths: 1-4 local photos (absolute paths) of a fictional or consenting person (others may be in them too). The app finds the
    people; with more than one it returns {"people": [{index, face_file, photos}]} and draws nothing: show the faces to
    the user, then call again with person=<index> (0 or more, below the number of people). The chosen person's head is cut out of each photo they are in
    (background removed); that returns a draft with those pictures and their likeness to the photos. Show them to the user and call
    accept_avatar(id) only when they agree; otherwise pick another person, or use clearer photos.
    """
    if not photo_paths:
        made = await asyncio.to_thread(_call, "POST", "/api/avatars", {"name": name, "description": description})
    else:
        photos = [await _upload(p) for p in photo_paths]
        found = await asyncio.to_thread(_call, "POST", "/api/avatars/detect", {"photos": photos})
        people = found["people"]
        if person is not None and not 0 <= person < len(people):
            raise ToolError(f"person: 0 to {len(people) - 1}")
        if person is None and len(people) > 1:
            return {"people": [{"index": i, "face_file": p["file"], "photos": p["photos"]} for i, p in enumerate(people)],
                    "next": "Ask the user which one is the avatar, then call create_avatar again with person=<index>."}
        pick = people[person or 0]
        made = await asyncio.to_thread(_call, "POST", "/api/avatars", {"name": name, "detection": found["detection"], "person": pick["id"]})
    await _run_existing(made["job"], ctx)
    a = await asyncio.to_thread(_call, "GET", f"/api/avatars/{urllib.parse.quote(made['avatar']['id'], safe='')}")
    if a["state"] not in ("ready", "draft"):
        raise ToolError(a.get("error") or f"avatar {a['state']}")
    out = {"id": a["id"], "name": a["name"], "state": a["state"], "references": a["files"]}
    if a["state"] == "draft":
        out |= {"likeness": a.get("likeness"), "note": a.get("error"),
                "next": "Show the references to the user; call accept_avatar(id) if they are the person, else try again."}
    return out


@mcp.tool()
async def accept_avatar(avatar_id: str) -> dict:
    """Accept an avatar drawn from photos (create_avatar returned it as a draft) once the user agrees it is the person."""
    if not avatar_id or not avatar_id.strip():
        raise ToolError("avatar_id is empty: use the id create_avatar or list_avatars returned")
    a = await asyncio.to_thread(_call, "POST", f"/api/avatars/{urllib.parse.quote(avatar_id.strip(), safe='')}/accept")
    return {"id": a["id"], "name": a["name"], "state": a["state"]}


@mcp.tool()
async def list_loras() -> list[dict]:
    """LoRA files in the app's LoRA folder (.safetensors the owner put there; Settings > Storage shows where), for
    generate_image's loras: name (pass it as is), size_mb, base (the base model the file says it was made for, or
    None), fits (the image model ids it runs on; None when the file does not say: then any model with the lora
    feature may try it) and triggers (the trigger words its metadata names, [] when none: put one in the prompt, or the
    LoRA does little). A file the app cannot read has an error and cannot be used."""
    found = await asyncio.to_thread(_call, "GET", "/api/loras")
    return [{"name": e["name"], "size_mb": round(e["size"] / 1e6), "base": e["base"], "fits": e["fits"], "triggers": e.get("triggers", [])}
            | ({"error": e["error"]} if e.get("error") else {})
            for e in found["loras"]]


@mcp.tool()
async def list_models() -> list[dict]:
    """Models the app knows, with kind (image/video/faceswap), whether each is installed (state), what an image model
    takes beyond a prompt (features: edit, extend, avatars, image_to_image, negative_prompt, guidance, lora, control) and whether this
    Mac can run it at all (fits; needs_gb: the smallest Mac that can)."""
    found = await asyncio.to_thread(_call, "GET", "/api/models")
    return [{"id": m["id"], "name": m["name"], "kind": m["kind"], "state": m["status"]["state"], "features": m["features"],
             "fits": m["fits"], "needs_gb": m["needs_gb"]} for m in found]


def main():
    mcp.run()


if __name__ == "__main__":
    main()
