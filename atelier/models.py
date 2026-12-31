"""The model catalog and its downloader.

To add a model: append a Model to CATALOG with the engine that runs it (see atelier/engines/__init__.py).
Downloads go to config.HF_CACHE (the Atelier drive) and are tracked per model in `<models>/<id>.installed`.
"""

import contextlib
import errno
import fcntl
import fnmatch
import json
import os
import re
import shutil
import threading
import time
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath

from huggingface_hub import HfApi, hf_hub_download
from huggingface_hub.errors import GatedRepoError

from . import config


@dataclass(frozen=True)
class Model:
    id: str
    name: str
    kind: str  # "image" | "video" | "faceswap" | "upscale" | "remove_background" | "control" (an add-on of an image model) | "select" (Edit area's Object tool): these two run no jobs of their own
    engine: str  # key in engines.ENGINES
    description: str
    repo: str | None = None  # Hugging Face repo; None for engines that install themselves (FaceFusion)
    size_gb: float = 0
    ignore: tuple[str, ...] = ()  # glob patterns of repo files we never need
    defaults: dict = field(default_factory=dict)  # default generation settings shown in the UI
    license_url: str | None = None
    peak_gb: float = 0  # memory a job takes at its peak, model load included (M5 Ultra, bf16); engines/memory.py waits for it
    gb_per_mp: float = 0  # more memory per output megapixel above the first, on top of peak_gb (memory.need, engines.output_megapixels)
    gb_per_s: float = 0  # video: more memory per second of clip above the default length, on top of peak_gb (memory.need, engines.clip_seconds)
    # low-memory mode (docs/LOW_MEMORY.md, engines/stream.py): (plan, peak_gb, gb_per_mp) best quality first, measured
    # like peak_gb; memory.low_plan picks the first that fits the Mac. () = no low-memory path
    low_plans: tuple = ()
    # image models: the measured peak at 1 MP with a LoRA baked in at load, where that stays inside peak_gb's own
    # margin (memory.full_need then adds nothing for a LoRA). 0 = not measured below peak_gb: the LoRA's GB are added
    lora_peak_gb: float = 0
    # first time estimate before this Mac has run the model, per mode ("full" or a low plan): seconds at the defaults on
    # the reference Mac (M5 Ultra, 64 GPU cores, weights in RAM) and GB read from the drive per run. Video: {"best", "fast"}.
    # ((megapixels, seconds), ...): measured at those output sizes, in between on a straight line (estimate)
    seconds: dict = field(default_factory=dict)
    drive_gb: dict = field(default_factory=dict)
    clip_seconds: float = 0  # video: the longest single clip; a longer video is joined clips (long_video.py). 0 = no limit
    # image models: what a job may ask of this model beyond a prompt (the UI and the server read it, the engine trusts
    # it): "edit" (edit_image), "area" (a marked area), "area_remove" (removes what is
    # marked without being told what it is; the others need its name in the prompt), "extend", "avatars", "image_to_image" (image + strength), "negative_prompt", "guidance",
    # "lora" (params.loras: files from the LoRA folder, atelier/loras.py), "control" (control + control_image: follow a
    # photo's pose or depth; needs CONTROL_MODEL installed too)
    features: tuple[str, ...] = ()
    # small helper models installed and removed with this one: (repo, commit, GB), PART_FILES of each. Pinned, so they have
    # no updates of their own; size_gb counts them
    parts: tuple[tuple[str, str, float], ...] = ()


QWEN_LORA_PEAK_GB = 40  # 2026-12-20, Turbo, bf16, 1024²: 39.1-40.0 GB with a LoRA (37.5 without), well inside peak_gb 48
QWEN_FEATURES = ("edit", "area", "area_remove", "extend", "avatars", "image_to_image", "negative_prompt", "guidance", "lora")

CATALOG: list[Model] = [
    Model(
        id="qwen-image-2.1",
        name="Qwen-Image 2.1",
        kind="image",
        engine="mlx_image",
        description="Best quality. Photoreal, sharp text, follows long prompts.",
        repo="Qwen/Qwen-Image-2.1",
        size_gb=33.1,
        peak_gb=48,  # up to 1 MP, with mlx_image.CACHE_GB: 2026-12-05 peaks 43.7-46.6 GB (1024², 1360x768, edit, extend)
        gb_per_mp=13,  # VAE decode: 2048² (4.2 MP) peaked at 87.3 GB, 85 of them in use; 1 MP at 42.7 in use
        # low-memory mode, 2026-12-06 (docs/LOW_MEMORY.md): text encoder read layer by layer, tiled decode, and the
        # transformer in 8-bit (13.8 GB at 1 MP, 13.5 at 2048² on Turbo) or read block by block every step (7.1 / 6.7 GB)
        low_plans=(("q8", 14, 0.3), ("stream", 7.5, 0.1)),
        seconds={"full": 34, "q8": 33, "stream": 75},
        drive_gb={"q8": 14, "stream": 586},  # the text encoder once per new prompt; streamed: + 41 passes of 14.2 GB
        defaults={"steps": 40, "guidance": 1.0, "width": 1024, "height": 1024},
        license_url="https://huggingface.co/Qwen/Qwen-Image-2.1",
        features=QWEN_FEATURES,
        lora_peak_gb=QWEN_LORA_PEAK_GB,
    ),
    Model(
        id="qwen-image-2.1-turbo",
        name="Qwen-Image 2.1 Turbo",
        kind="image",
        engine="mlx_image",
        description="8 steps instead of 40: fast drafts, slightly less detail.",
        repo="Qwen/Qwen-Image-2.1-Turbo",
        size_gb=32.5,
        peak_gb=48,  # same weights and peaks as the base model (measured on Turbo, 2026-12-05)
        gb_per_mp=13,
        low_plans=(("q8", 14, 0.3), ("stream", 7.5, 0.1)),
        seconds={"full": 9, "q8": 11, "stream": 17},  # the app's own runs, model load included
        drive_gb={"q8": 14, "stream": 140},  # 9 passes of the transformer (text cache + 8 steps)
        defaults={"steps": 8, "guidance": 1.0, "width": 1024, "height": 1024},
        license_url="https://huggingface.co/Qwen/Qwen-Image-2.1-Turbo",
        features=QWEN_FEATURES,
        lora_peak_gb=QWEN_LORA_PEAK_GB,
    ),
    Model(
        id="ltx-2.5",
        name="LTX-2.5",
        kind="video",
        engine="ltx_video",
        description="Short realistic video with sound, from text, a start photo, or a start and an end photo.",
        repo="Lightricks/LTX-2.5-Diffusers",
        size_gb=62,
        peak_gb=72,
        # low-memory mode, 2026-12-06: text encoder, connectors and transformer read block by block, 5 s at 1280x704:
        # 18.2 GB in the app (MPS capped at 16 GB, next block read ahead), frames identical to the full path
        # mlx-q8 (docs/MLX_VIDEO.md, 2026-12-07; picked first where MLX runs): MLX text encoder, 8-bit transformer read
        # block by block from files prepared on first use, MLX decode. Process peak with no block resident: 6.9 GB at
        # 5 s, +0.58 GB per second (refine stage, image to video); the engine fills the rest of the budget with blocks
        low_plans=(("mlx-q8", 7, 0, 0.6), ("stream", 18, 0)),
        seconds={"full": {"best": 51, "fast": 77}, "stream": {"best": 76, "fast": 85},  # fast: 115 measured without read-ahead
                 "mlx-q8": {"best": 62, "fast": 85}},  # best measured at a 24 GB budget; fast estimated (8 full-size steps)
        drive_gb={"stream": {"best": 470, "fast": 328}, "mlx-q8": {"best": 180, "fast": 135}},  # text 17 + ~38 streamed blocks x 0.39 GB per pass
        ignore=("transformer_full/*", "*distilled-lora*", "prompt_enhancer/*", "README.md", ".gitattributes"),
        defaults={"width": 1280, "height": 704, "frames": 121, "fps": 24},
        # one clip up to 15 s (2026-12-06, docs/LONG_VIDEO.md: 1280x704 Best peaked 85 / 88 / 93 / 101 GB at 10 / 12 / 15 / 20 s,
        # 99.7 GB for 15 s from a start frame; 20 s stalls in its second half); longer videos are joined 15 s clips
        clip_seconds=15,
        gb_per_s=2.8,  # 72 GB at 5 s to the 99.7 GB measured at 15 s, rounded up: a 10 s clip waits for 86 GB, 15 s for 100
        license_url="https://huggingface.co/Lightricks/LTX-2.5-Diffusers",
    ),
    Model(
        id="seedvr2-7b",
        name="SeedVR2 7B",
        kind="upscale",
        engine="mlx_upscale",
        description="Upscale ×2 or ×4 with real added detail.",
        repo="numz/SeedVR2_comfyUI",  # ByteDance's SeedVR2 as safetensors, the files mflux loads (Apache 2.0)
        size_gb=17,
        peak_gb=46,  # up to a 1 MP output; 2026-12-05 footprints: weights and work 24 GB + the MLX cache it may keep
        gb_per_mp=16,  # cache per output MP: less slows it (4.2 MP: 14 s with 67 GB, 27 s with 16); uncapped it took 74-114 GB at any size
        # low-memory mode, 2026-12-06: 8-bit / 4-bit with a 1 GB cache, ×2 to 1 MP: 16.9 / 12.9 GB, 12.3 / 12.4 s (bf16
        # 24.6 GB, 12.0 s); 54.6 / 35.4 dB from bf16, no visible change. Per MP: the engine's GB_PER_MP of working memory.
        # tiled (2026-12-07, 16 GB Macs): 4-bit DiT and VAE on tiles, 8.0 / 8.3 / 9.6 GB at 1 / 4.2 / 16.8 MP out
        low_plans=(("q8", 17, 5), ("q4", 13, 5), ("tiled", 9, 0.1)),
        seconds={"full": 12, "q8": 12, "q4": 12, "tiled": ((1, 12.8), (4.2, 68), (16.8, 248))},  # tiled: (output MP, s) measured
        ignore=("*fp8*", "*3b*", "*sharp*", "README.md", ".gitattributes"),
        license_url="https://huggingface.co/ByteDance-Seed/SeedVR2-7B",
    ),
    Model(
        id="birefnet",
        name="BiRefNet",
        kind="remove_background",
        engine="birefnet",
        description="Remove the background: transparent PNG, hair included.",
        repo="ZhengPeng7/BiRefNet",
        size_gb=0.44,
        peak_gb=10,  # 9.4 GB process footprint at peak, fp32 at 1024² (M5 Ultra)
        ignore=("*.py", "requirements.txt", "README.md", ".gitattributes", ".gitignore"),  # weights only: its code is vendored (engines/birefnet_arch.py)
        license_url="https://huggingface.co/ZhengPeng7/BiRefNet",
    ),
    Model(
        id="sam2.1-tiny",
        name="SAM 2.1 tiny",
        kind="select",
        engine="select_object",
        description="Edit area: click a thing to mark all of it. Runs beside other jobs. Apache 2.0.",
        repo="facebook/sam2.1-hiera-tiny",
        size_gb=0.16,
        ignore=("*.pt", "*.yaml", "video_preprocessor_config.json", "README.md", ".gitattributes"),
        license_url="https://huggingface.co/facebook/sam2.1-hiera-tiny",
    ),
    Model(
        id="facefusion",
        name="FaceFusion 3.9",
        kind="faceswap",
        engine="facefusion",
        description="Face swap in images and video; FaceFusion's content check stays on.",
        size_gb=2,
        peak_gb=4,
        license_url="https://github.com/facefusion/facefusion/blob/master/LICENSE.md",
    ),
    # smaller Apache-2.0 image models after the rest: the screens list Qwen-Image 2.1 first (docs/MODELS_RESEARCH.md)
    Model(
        id="flux2-klein-4b",
        name="FLUX.2 klein 4B",
        kind="image",
        engine="mlx_image",
        description="Small and quick: 4 steps, fits a 24 GB Mac. Apache 2.0.",
        repo="black-forest-labs/FLUX.2-klein-4B",
        size_gb=16.0,
        # 2026-12-20, M5 Ultra, process footprint (memory._footprint): 18.2 GB at 1 MP, 21.8 at 2048² (4.2 MP)
        peak_gb=19,
        gb_per_mp=1.2,
        # low-memory mode: mflux's own 8-bit / 4-bit (quantize=): 16.0 / 14.6 GB at 1 MP, same speed, no visible change
        # (per MP: bf16's, not measured quantized). Not below that: loading quantizes after reading bf16, so a 24 GB Mac
        # (16 GB usable) runs q8 and a 16 GB Mac (10.7 GB usable) does not fit
        low_plans=(("q8", 16, 1.2), ("q4", 15, 1.2)),
        seconds={"full": 3, "q8": 3, "q4": 3},  # warm, 4 steps at 1024²; the first load adds ~5 s from a warm file cache
        # edit: mflux's Flux2KleinEdit on the same files (no mask argument, so no extend; a marked area is held in place by engines/mlx_image.py _Pin; avatars stay Qwen's, docs/AVATARS.md)
        features=("edit", "area", "image_to_image", "lora"),
        # the root flux-2-klein-4b.safetensors is the same transformer in one file (ComfyUI's): 7.8 GB we never read
        ignore=("flux-2-klein-4b.safetensors", "*.jpg", "README.md", ".gitattributes"),
        defaults={"steps": 4, "guidance": 1.0, "width": 1024, "height": 1024},
        license_url="https://huggingface.co/black-forest-labs/FLUX.2-klein-4B",
    ),
    Model(
        id="z-image-turbo",
        name="Z-Image Turbo",
        kind="image",
        engine="mlx_image",
        description="Photoreal in 8 steps, strong text in pictures. Apache 2.0.",
        repo="Tongyi-MAI/Z-Image-Turbo",
        size_gb=32.8,  # the transformer ships in float32 (24.6 GB); mflux runs it in bf16
        # 2026-12-20, M5 Ultra, process footprint: 37.5 GB at 1 MP, 39.5 at 2048². The peak is the float32 load, so
        # mflux's 8 / 4-bit (34.1 / 31.9 GB) saves little: no low-memory plan until the weights are kept in bf16 on disk
        peak_gb=38,
        gb_per_mp=0.7,
        seconds={"full": 8},  # warm, 8 steps at 1024², measured with the Mac busy (load 25-55); the first load adds ~35 s
        features=("image_to_image", "lora", "control"),
        lora_peak_gb=38,  # 2026-12-20: no higher with a LoRA (24.5 GB against 34.9: the float32 read is the peak, before the bake)
        ignore=("assets/*", "README.md", ".gitattributes"),
        defaults={"steps": 8, "guidance": 0.0, "width": 1024, "height": 1024},
        license_url="https://huggingface.co/Tongyi-MAI/Z-Image-Turbo",
    ),
    Model(
        id="z-image",
        name="Z-Image",
        kind="image",
        engine="mlx_image",
        description="The full Z-Image: 28 to 50 steps, guidance and things to avoid. Apache 2.0.",
        repo="Tongyi-MAI/Z-Image",
        size_gb=20.5,  # the transformer ships in bf16 (12.3 GB), so it loads in half of Turbo's float32 peak
        # 2026-12-20, M5 Ultra, process footprint (scripts/engine_probe.py): 24.0 GB at 1024² and at 1360x768, 26.5 at 2048²
        peak_gb=24,
        gb_per_mp=0.8,
        # low-memory mode: mflux's 8-bit, 20.6 GB at 1 MP, same speed, same picture (per MP: bf16's). No q4: 4-bit
        # (18.8 GB) gave an oversaturated, illustration-like picture, so image_models keeps this model at 8-bit or better
        low_plans=(("q8", 21, 0.8),),
        seconds={"full": 44, "q8": 42},  # warm, 28 steps at 1024² (1.5 s a step with guidance); the first load adds ~23 s; 2048²: 275 s
        features=("image_to_image", "negative_prompt", "guidance", "lora"),
        ignore=("teaser.jpg", "README.md", ".gitattributes"),
        defaults={"steps": 28, "guidance": 4.0, "width": 1024, "height": 1024},
        license_url="https://huggingface.co/Tongyi-MAI/Z-Image",
    ),
    Model(
        id="z-image-turbo-control",
        name="Pose & depth control",
        kind="control",
        engine="mlx_image",
        description="Z-Image Turbo follows the pose or the depth of a photo. Apache 2.0.",
        repo="alibaba-pai/Z-Image-Turbo-Fun-Controlnet-Union-2.1",
        size_gb=7.3,  # 6.7 of control weights (bf16) and 0.6 of parts
        # 8.4 GB measured beside a loaded Z-Image Turbo; the job's peak stays under Turbo's own (its float32 load), so 7
        # on top of that peak (jobs._engine_run) is already cautious
        peak_gb=7,
        # one of the repo's ten weight files: 2601, distilled for Turbo's 8 steps. Not the newer 2602: it also takes grey
        # photos and copied the white areas of a depth map into the picture (GPU run 2026-12-24, docs/STATUS.md)
        ignore=("*Tile*", "*lite*", "*Union-2.0*", "*Union-2.1.safetensors", "*2.1-8steps*", "*-260[!1]*", "*-26[1-9]*", "*-2[7-9]*", "asset/*", "results/*", "README.md", ".gitattributes"),
        # engines/control.py: the photo's depth, the people in it, their joints. All Apache 2.0
        parts=(
            ("depth-anything/Depth-Anything-V2-Small-hf", "5426e4f0f36572d16453bbda7a8389317b1bef99", 0.1),
            ("PekingU/rtdetr_r50vd_coco_o365", "457857cec8ac28ddede40ecee9eed2beca321af8", 0.17),
            ("usyd-community/vitpose-base-simple", "a93ac0c67e0b7e2c55287d21d4c460c8f3c54d45", 0.34),
        ),
        license_url="https://huggingface.co/alibaba-pai/Z-Image-Turbo-Fun-Controlnet-Union-2.1",
    ),
]

BY_ID = {m.id: m for m in CATALOG}
CONTROL_MODEL = BY_ID["z-image-turbo-control"]
SELECT_MODEL = BY_ID["sam2.1-tiny"]
CONTROL_VERSION = "Union-2.1-2601-8steps"  # the one weight file of CONTROL_MODEL.repo that is used
CONTROLS = ("pose", "depth")  # what params.control may be
PART_FILES = ("config.json", "preprocessor_config.json", "model.safetensors")

_ASKS = {"avatars": "draw avatars", "edit": "edit photos", "area": "edit a marked area", "extend": "extend pictures", "image_to_image": "start from a photo", "lora": "use LoRAs", "control": "follow a pose or depth"}


def unsupported(model: Model, kind: str, params: dict) -> str | None:
    """Why an image model can't run this job (a feature it lacks, Model.features), or None. jobs.submit refuses with
    it, so the HTTP routes answer 400 before anything loads; the engine checks again."""
    if model.kind != "image" or kind not in ("image", "avatar"):
        return None
    p = params or {}
    if kind == "avatar" or p.get("avatar") is not None or p.get("avatars") is not None or "_refs" in p:
        need = "avatars"
    elif p.get("extend") is not None:
        need = "extend"
    elif p.get("area") is not None:
        need = "area"
    elif p.get("edit_image"):
        need = "edit"
    elif p.get("image"):
        need = "image_to_image"
    else:
        need = None
    asked = [need, "lora" if p.get("loras") else None, "control" if p.get("control") else None]  # the last two on top of any of the above
    need = next((f for f in asked if f and f not in model.features), None)
    if need is None:
        return None
    others = [m.name for m in CATALOG if m.kind == "image" and need in m.features]
    return f"{model.name} can't {_ASKS[need]}" + (f": use {' or '.join(others)}" if others else "")


def _marker(model: Model):
    return config.MODELS / f"{model.id}.installed"


def _write_marker(model: Model, data: dict) -> None:
    """In one step: a full drive half way would leave a model that is installed but does not know its version."""
    tmp = _marker(model).with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    os.replace(tmp, _marker(model))


def installed_revision(model: Model) -> str | None:
    """The Hugging Face commit the installed files came from (markers before 0.2 hold only a date: None)."""
    try:
        return json.loads(_marker(model).read_text()).get("revision")
    except (OSError, ValueError, AttributeError):
        return None


def is_installed(model: Model) -> bool:
    if model.engine == "facefusion":
        from .engines.facefusion import is_installed as ff_installed

        return ff_installed()
    return _marker(model).exists()


# --- downloads -------------------------------------------------------------------------------------------

_progress: dict[str, dict] = {}  # model id -> {"state", "done", "total", "error"}
_lock = threading.Lock()
_stops: dict[str, threading.Event] = {}  # model id -> set to pause or cancel its download
_threads: dict[str, threading.Thread] = {}
_cancel: set[str] = set()  # stopped downloads whose files go (Cancel download), the rest pause


class _Stopped(Exception):
    """Raised inside a download when the user pauses or cancels it."""


def repo_dir(model: Model):
    """The model's folder in the Hugging Face cache (FaceFusion: its engine folder)."""
    if not model.repo:
        return config.ENGINES / "facefusion"
    return _repo_folder(model.repo)


def _repo_folder(repo: str) -> Path:
    return config.HF_CACHE / f"models--{repo.replace('/', '--')}"


def part_dir(repo: str) -> Path:
    """The installed files of one of CONTROL_MODEL's parts."""
    sha = next(sha for r, sha, _ in CONTROL_MODEL.parts if r == repo)
    return _repo_folder(repo) / "snapshots" / sha


def control_weights() -> Path | None:
    """CONTROL_MODEL's weight file, None when it is not installed."""
    sha = installed_revision(CONTROL_MODEL)
    folder = repo_dir(CONTROL_MODEL) / "snapshots" / sha if sha else None
    return next(iter(folder.glob(f"*{CONTROL_VERSION}*.safetensors")), None) if folder else None


def _bytes_in(folder) -> int:
    total = 0
    for root, _, files in os.walk(folder):
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size  # blobs, not the snapshot links to them
            except OSError:
                pass
    return total


def _finished_bytes(model: Model) -> int:
    """Whole downloaded files. huggingface_hub never goes on with a partial one: every try writes a new
    <etag>.<random>.incomplete."""
    blobs = repo_dir(model) / "blobs"
    return _bytes_in(blobs) - sum(_size(f) for f in blobs.glob("*.incomplete"))


def _size(path) -> int:
    try:
        return path.stat().st_size
    except OSError:  # finished or removed meanwhile
        return 0


ABANDONED_AFTER = 600  # s without a write; only for a drive without file locks (a slow download writes 10 MB at a time)


def _drop_partials(model: Model) -> None:
    """Remove the partial files a quit left in this model's folder. Another copy of the app may be downloading into it:
    huggingface_hub holds <cache>/.locks/<repo>/<etag>.lock while it writes, so a partial whose lock is taken stays."""
    if not model.repo:
        return
    folder = repo_dir(model)
    for f in (folder / "blobs").glob("*.incomplete"):
        etag = f.name.removesuffix(".incomplete").rsplit(".", 1)[0]
        try:
            lock = open(config.HF_CACHE / ".locks" / folder.name / f"{etag}.lock", "a")
        except FileNotFoundError:  # no lock file, no writer
            f.unlink(missing_ok=True)
            continue
        with lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                continue
            except OSError:
                try:
                    if time.time() - f.stat().st_mtime < ABANDONED_AFTER:
                        continue
                except FileNotFoundError:
                    continue
            f.unlink(missing_ok=True)


def _write_ref(model: Model, sha: str) -> None:
    """Files fetched by commit (hf_hub_download(revision=sha)) write no refs/main, and the engines find the snapshot
    by it (try_to_load_from_cache)."""
    (refs := repo_dir(model) / "refs").mkdir(parents=True, exist_ok=True)
    (refs / "main").write_text(sha)


def heal_ref(model: Model) -> bool:
    """Write refs/main for a model installed by commit before the installer did (since 2026-12-03 up to 2026-12-20:
    STATUS lesson 9): its marker names the revision and that snapshot is on disk, but refs/main is missing. No
    network; True when it wrote one. Markers from before revisions were recorded hold only a date: those installs
    fetched main, which wrote refs/main itself, so there is nothing to heal."""
    if not model.repo or (repo_dir(model) / "refs" / "main").exists():
        return False
    sha = installed_revision(model)
    if not sha or not (repo_dir(model) / "snapshots" / sha).is_dir():
        return False
    try:
        _write_ref(model, sha)
    except OSError:
        return False
    return True


def status(model: Model) -> dict:
    with _lock:
        p = dict(_progress.get(model.id, {}))
    if is_installed(model):
        heal_ref(model)
    if is_installed(model) and p.get("state") not in ("downloading", "paused"):  # an update in progress keeps showing its progress
        p = {"state": "installed"} | ({"error": p["error"]} if p.get("error") else {})  # an update that failed: the old files still work
    elif not p and model.repo and _bytes_in(repo_dir(model) / "blobs"):  # stopped before the app quit: Resume keeps the finished files
        p = {"state": "paused", "done": _finished_bytes(model), "total": int(model.size_gb * 1e9)}
    from .engines.memory import clip_cap, fits, low_plan, needs_gb  # psutil and config only, no framework

    plan = low_plan(model)
    extra = {"fits": fits(model), "needs_gb": needs_gb(model)}  # memory.fits: can this Mac run it at all
    extra |= {"size_gb": round(model.size_gb + made / 1e9, 1)} if (made := prepared_bytes(model)) else {}
    extra["old_bytes"] = old_bytes(model) if p.get("state") == "installed" else 0  # Remove old version files on the Models row
    if model.clip_seconds:
        extra["clip_seconds"] = clip_cap(model)  # what long_video.plan joins clips of on this Mac
        extra["single_clip_seconds"] = clip_cap(model, later=False)  # up to this a video is one clip (long_video.is_long)
    return asdict(model) | extra | {"status": p or {"state": "available"}, "update": _updates.get("models", {}).get(model.id),
                                    "low_memory": plan is not None, "estimate_s": estimate(model, plan or "full")}


def prepared(model: Model) -> list:
    """Folders the app wrote for this model on first use, next to the models: the MLX video plan's per-layer files
    (engines/mlx_video/prequant.py: <models>/mlx-video/<part>-<quant>, ~30 GB for LTX-2.5), and unfinished ones."""
    from .engines.mlx_video.prequant import MODEL_PARTS  # no framework imports

    root = config.MODELS / "mlx-video"
    names = {f"{p.name}-{q}" for p in MODEL_PARTS.get(model.id, ()) for q in p.quants}
    names |= {f".{n}.partial" for n in names}
    return sorted(f for f in root.iterdir() if f.name in names) if root.is_dir() else []


def prepared_bytes(model: Model) -> int:
    return sum(_bytes_in(f) for f in prepared(model))


REFERENCE_GPU_CORES = 64  # the Mac Model.seconds were measured on
DRIVE_GBPS = 3  # shortcut: a guess for a small Mac's internal SSD (this Mac: 13 internal, 1 on USB); the first run corrects it


def estimate(model: Model, mode: str, megapixels: float = 1):
    """Seconds a job takes on this Mac before it has run one: the reference time scaled by GPU cores, plus reading the
    streamed weights from the drive in low-memory mode. shortcut: cores ignore chip generations; history replaces it.
    megapixels: the output size, for times measured at several sizes (SeedVR2 tiled)."""
    if mode not in model.seconds:
        return None
    scale = REFERENCE_GPU_CORES / max(1, config.TIER.get("gpu_cores") or REFERENCE_GPU_CORES)
    drive = model.drive_gb.get(mode, 0)
    if isinstance(points := model.seconds[mode], tuple):  # the segment around megapixels, the first or last one outside
        (m0, s0), (m1, s1) = next((a, b) for a, b in zip(points, points[1:]) if megapixels <= b[0] or b == points[-1])
        mp = max(megapixels, points[0][0])  # never below the smallest measured
        return round((s0 + (s1 - s0) * (mp - m0) / (m1 - m0)) * scale + drive / DRIVE_GBPS)
    if isinstance(model.seconds[mode], dict):
        return {k: round(v * scale + (drive.get(k, 0) if isinstance(drive, dict) else drive) / DRIVE_GBPS) for k, v in model.seconds[mode].items()}
    return round(model.seconds[mode] * scale + drive / DRIVE_GBPS)


def _volume(path) -> str:
    """'Macintosh HD', or the external drive's name."""
    parts = path.resolve().parts
    if len(parts) > 2 and parts[1] == "Volumes":
        return parts[2]
    try:
        return next(v.name for v in os.scandir("/Volumes") if os.path.realpath(v.path) == "/")
    except (OSError, StopIteration):
        return "this Mac"


def disk() -> dict:
    """The models drive: free and total bytes, its name, and the GB the installed models take."""
    path = config.MODELS
    while not path.exists():
        path = path.parent
    usage = shutil.disk_usage(path)
    return {"free": usage.free, "total": usage.total, "volume": _volume(path),
            "installed_gb": round(sum(m.size_gb + prepared_bytes(m) / 1e9 for m in CATALOG if is_installed(m)), 2)}


def disk_full_text(free: int, need: int) -> str:
    gb = lambda b: f"{b / 1e9:.0f}" if b >= 100e9 else f"{b / 1e9:.1f}".removesuffix(".0")  # noqa: E731
    return f"The drive is full: {gb(free)} GB free, {gb(need)} GB needed. Free space or move the models folder."


def missing_bytes(model: Model) -> int:
    """Bytes still to download (a paused download has some files already)."""
    have = _finished_bytes(model) if model.repo else 0
    return max(0, int(model.size_gb * 1e9) - have)


def no_room(model: Model) -> str | None:
    """Why an install cannot start: the drive lacks the space, once what earlier tries left behind is gone. An update's
    size is only known from the publisher: _download checks it."""
    if is_installed(model):
        return None
    _drop_partials(model)
    need, free = missing_bytes(model), disk()["free"]
    return disk_full_text(free, need) if need > free else None


def _update_bytes(model: Model, files: list[tuple[str, int]], sha: str) -> int:
    """Bytes an update still has to fetch: its files that are not on disk yet (a blob is named by its hash)."""
    info = HfApi().model_info(model.repo, revision=sha, files_metadata=True)
    blob = {s.rfilename: s.lfs.sha256 if s.lfs else s.blob_id for s in info.siblings}
    blobs = repo_dir(model) / "blobs"
    return sum(size for name, size in files if not (blobs / str(blob.get(name))).exists())


def plan_files(repo: str, ignore: tuple[str, ...]) -> tuple[list[tuple[str, int]], str]:
    """Files to fetch with their sizes, and the commit they belong to. In folders with a sharded-weights index, keep
    only the shards the index uses: some repos ship two shardings of the same weights and we must not download both."""
    info = HfApi().model_info(repo, files_metadata=True)
    files = {s.rfilename: s.size or 0 for s in info.siblings}
    keep = {f: s for f, s in files.items() if not any(fnmatch.fnmatch(f, p) for p in ignore)}
    for idx in [f for f in keep if f.endswith(".safetensors.index.json")]:
        folder = str(PurePosixPath(idx).parent)
        used = set(json.load(open(hf_hub_download(repo, idx, revision=info.sha)))["weight_map"].values())
        for f in list(keep):
            if f.endswith(".safetensors") and str(PurePosixPath(f).parent) == folder and PurePosixPath(f).name not in used:
                del keep[f]
    return sorted(keep.items()), info.sha


def _drop_old_revisions(repo: str, keep: str, *also: str) -> int:
    """After an update, free the disk space the previous weights used (files shared with the new commit stay) -> bytes
    freed. Nothing goes when `keep` is not on this drive: the marker can name a commit the files are not from
    (check_updates' baseline), and everything would be "old". `also`: more commits whose files stay. Only this model's
    folder is read; a link that leads out of its blobs/ never takes its target along (_blobs_of)."""
    folder = config.HF_CACHE / f"models--{repo.replace('/', '--')}"
    snaps = folder / "snapshots"
    if not (snaps / keep).is_dir():
        return 0
    stay = {keep, *also}
    old = [s for s in snaps.iterdir() if s.name not in stay and (s.is_dir() or s.is_symlink())]
    if not old:
        return 0
    keep_blobs = set().union(*(_blobs_of(snaps / s) for s in stay if (snaps / s).is_dir()))
    blobs = set().union(*(_blobs_of(s) for s in old if not s.is_symlink())) - keep_blobs
    freed = sum(_size(Path(b)) for b in blobs)
    for s in old:  # the links first: a snapshot never points at a blob that is gone
        s.unlink() if s.is_symlink() else shutil.rmtree(s, ignore_errors=True)
    for b in blobs:
        Path(b).unlink(missing_ok=True)  # files that were inside a snapshot went with it
    gone = {s.name for s in old}
    for ref in (folder / "refs").rglob("*") if (folder / "refs").is_dir() else ():
        with contextlib.suppress(OSError):
            if ref.is_file() and ref.read_text().strip() in gone:
                ref.unlink()
    return freed


def _kept(model: Model) -> tuple[str | None, set[str]]:
    """The installed commit, if its snapshot is on this drive (the marker's revision; refs/main for a marker without one),
    and every snapshot that stays: that one, the one refs/main names (what the engines load), the one a pending
    update ("Update ready", a download a quit cut short) already started to fill, and any made after the install."""
    snaps = repo_dir(model) / "snapshots"
    try:
        ref = (repo_dir(model) / "refs" / "main").read_text().strip()
    except OSError:
        ref = None
    have = installed_revision(model) or ref
    installed = have if have and (snaps / have).is_dir() else None
    pending = (_updates.get("models", {}).get(model.id) or {}).get("revision") or ""
    try:
        since = _marker(model).stat().st_mtime
    except OSError:
        since = 0
    stay = {s.name for s in snaps.iterdir() if s.name in (have, ref) or (pending and s.name.startswith(pending)) or _born(s) > since} if snaps.is_dir() else set()
    return installed, stay


def _born(path) -> float:
    """When a folder was made: a snapshot made after the install marker is a later version's (an update a quit or Later
    left half way), not an old one."""
    try:
        st = path.stat()
    except OSError:
        return 0
    return getattr(st, "st_birthtime", st.st_mtime)


def _blobs_of(snapshot) -> set[str]:
    """The blob files a snapshot's links point to (a file that is not a link counts as its own). A link that leads out
    of the model's blobs/ is left out: removing never touches its target."""
    out, blobs = set(), os.path.realpath(os.path.join(snapshot, "..", "..", "blobs"))
    for root, _, files in os.walk(snapshot):
        for f in files:
            p = os.path.join(root, f)
            if not os.path.islink(p):
                out.add(p)
            elif os.path.realpath(os.path.dirname(target := os.path.join(root, os.readlink(p)))) == blobs:
                out.add(os.path.join(blobs, os.path.basename(target)))
    return out


def old_bytes(model: Model) -> int:
    """Bytes that Remove old version files frees: files of other snapshots than the kept ones that no kept snapshot uses.
    0 when the installed snapshot is not on the drive (then nothing can be told apart). One listdir when there is
    nothing old, as on almost every model: the Models screen asks every few seconds."""
    if not model.repo or not is_installed(model) or not (snaps := repo_dir(model) / "snapshots").is_dir():
        return 0
    installed, stay = _kept(model)
    others = [s for s in snaps.iterdir() if s.is_dir() and not s.is_symlink() and s.name not in stay]
    if not installed or not others:
        return 0
    keep = set().union(*(_blobs_of(snaps / s) for s in stay))
    return sum(_size(Path(b)) for b in set().union(*(_blobs_of(s) for s in others)) - keep)


def remove_old_files(model: Model) -> int:
    """Remove old version files (Models screen): what an update kept for a job and a quit then left behind -> bytes
    freed. RuntimeError with the reason, in a sentence, when it is not safe now. The caller has checked this copy's
    jobs; a job that starts meanwhile loads the installed version, which stays."""
    if not model.repo or not is_installed(model):
        raise RuntimeError(f"{model.name} is not installed")
    if not _cleaning.acquire(blocking=False):
        raise RuntimeError(f"Old files of {model.name} are being removed already")
    try:  # an update that starts now waits for this (_download): it never sees its new files go
        with _lock:
            state = _progress.get(model.id, {}).get("state")
        if state in ("downloading", "paused"):
            raise RuntimeError(f"{model.name} has an update under way; finish or stop it first")
        if config.other_copies():
            raise RuntimeError(f"Another copy of {config.DISPLAY_NAME} is open and may be using these files; quit it first")
        installed, stay = _kept(model)
        if not installed:
            raise RuntimeError(f"The installed files of {model.name} were not found, so the old ones can't be told apart")
        return _drop_old_revisions(model.repo, installed, *stay)
    finally:
        _cleaning.release()


_cleaning = threading.Lock()  # held while old files go late: an update that starts then waits, or its files would go too
jobs_using = lambda model_id: set()  # noqa: E731  ids of the unfinished jobs that need a model; server.py fills it in


def _free_old_revisions(model: Model, sha: str) -> None:
    """_drop_old_revisions, once the jobs there now are done: one that started while the update downloaded still opens
    files of the version before (a video's decoder, late in the job)."""
    if not (users := jobs_using(model.id)):
        return _drop_old_revisions(model.repo, sha)

    def wait():
        while users & jobs_using(model.id):
            time.sleep(OLD_FILES_POLL)
        with contextlib.suppress(Exception), _cleaning:  # what stays goes with the next update
            with _lock:
                busy = _progress.get(model.id, {}).get("state") in ("downloading", "paused")
            if installed_revision(model) == sha and not busy:  # the next update is on its way: it cleans up after itself
                _drop_old_revisions(model.repo, sha)

    threading.Thread(target=wait, daemon=True, name=f"old-files-{model.id}").start()


def _progress_bar(stop: threading.Event):
    """A silent progress bar for hf_hub_download that ends the transfer at once when `stop` is set."""
    from huggingface_hub.utils import tqdm as hf_tqdm

    class Bar(hf_tqdm):
        def __init__(self, *a, **kw):
            super().__init__(*a, **(kw | {"disable": True}))

        def update(self, n=1):
            if stop.is_set():
                raise _Stopped
            return super().update(n)

    return Bar


def _download(model: Model):
    def set_(**kw):
        with _lock:
            _progress[model.id] = _progress.get(model.id, {}) | kw

    halt = _stops.setdefault(model.id, threading.Event())  # the user paused or cancelled
    done = need = 0  # need: an update's bytes to fetch
    try:
        if model.engine == "facefusion":
            from .engines.facefusion import install

            set_(state="downloading", done=0, total=1)
            install(lambda frac: set_(done=frac, total=1))
        else:
            with _cleaning:  # its state is "downloading" already: a clean-up that starts after this sees it and leaves
                pass
            _drop_partials(model)
            files, sha = plan_files(model.repo, model.ignore)
            fetch = [(model.repo, name, sha, size) for name, size in files]
            fetch += [(repo, name, rev, int(gb * 1e9) if name == PART_FILES[-1] else 0) for repo, rev, gb in model.parts for name in PART_FILES]
            total = sum(f[-1] for f in fetch)
            if is_installed(model) and (need := _update_bytes(model, files, sha)) > disk()["free"]:
                raise OSError(errno.ENOSPC, "the update does not fit")
            set_(state="downloading", done=0, total=total)
            for repo, name, rev, size in fetch:
                for attempt in range(1, RETRIES + 1):
                    if halt.is_set():
                        raise _Stopped
                    others = set((repo_dir(model) / "blobs").glob("*.incomplete"))  # another copy's, not this file's progress
                    watch = threading.Thread(target=_watch_bytes, args=(model, done, set_, stop := threading.Event(), others), daemon=True)
                    watch.start()
                    try:
                        hf_hub_download(repo, name, revision=rev, tqdm_class=_progress_bar(halt))  # whole files stay
                        break
                    except (GatedRepoError, _Stopped):
                        raise
                    except Exception:  # a stalled (10 s without bytes) or dropped connection
                        if attempt == RETRIES:
                            raise
                        set_(stage=f"Connection stalled, retrying ({attempt} of {RETRIES - 1})")
                        time.sleep(RETRY_WAIT)
                    finally:
                        stop.set()
                        watch.join()
                done += size
                set_(done=done, stage="")
            _write_ref(model, sha)
            _write_marker(model, {"installed": time.strftime("%Y-%m-%d %H:%M:%S"), "revision": sha})
            _free_old_revisions(model, sha)
            _drop_partials(model)
            later(model)  # not an update any more, after a restart neither
        set_(state="installed")
    except _Stopped:
        if model.id in _cancel:
            _discard(model)
        else:
            set_(state="paused", stage="", done=done)  # the file in progress starts again
    except GatedRepoError:
        set_(state="gated", error=f"Request access on {model.license_url}, then sign in under Settings → Hugging Face.")
    except Exception as e:  # shown in the Models screen; the user can retry
        full = isinstance(e, OSError) and e.errno == errno.ENOSPC
        set_(state="error", error=disk_full_text(disk()["free"], need or missing_bytes(model)) if full else str(e) or type(e).__name__)
    finally:
        halt.clear()
        _cancel.discard(model.id)


OLD_FILES_POLL = 2  # seconds between looks at the jobs that hold back a clean-up after an update
RETRIES, RETRY_WAIT = 4, 5  # tries per file; a retry starts that file again, the finished ones stay


def _watch_bytes(model: Model, done: int, set_, stop: threading.Event, others: set) -> None:
    """Live progress inside a big file (a 10 GB shard otherwise froze the bar for minutes): the partial file's size."""
    blobs = repo_dir(model) / "blobs"
    while not stop.wait(1):
        set_(done=done + sum(_size(f) for f in blobs.glob("*.incomplete") if f not in others))


def start_download(model: Model) -> None:
    with _lock:
        if _progress.get(model.id, {}).get("state") == "downloading":
            return
        _progress[model.id] = {"state": "downloading", "done": 0, "total": 0}
        _stops.setdefault(model.id, threading.Event()).clear()
    t = _threads[model.id] = threading.Thread(target=_download, args=(model,), daemon=True, name=f"download-{model.id}")
    t.start()


def downloading() -> bool:
    """Whether a model is downloading: the every-second snapshot says so, so every window learns of a download started
    in another window or through the API, not only from its own buttons."""
    with _lock:
        return any(p.get("state") == "downloading" for p in _progress.values())


def stop_download(model: Model, cancel: bool = False) -> None:
    """Pause (keep the finished files; the one in progress starts again on Resume) or cancel (remove them) a download; waits a moment for it to stop.
    Cancelling a paused download removes its files too."""
    if not model.repo:
        raise ValueError(f"{model.name} installs in one go and can't be paused")
    with _lock:
        state = _progress.get(model.id, {}).get("state")
    if state == "downloading":
        if cancel:
            _cancel.add(model.id)
        _stops.setdefault(model.id, threading.Event()).set()
        if t := _threads.get(model.id):
            t.join(10)
    elif cancel:
        _discard(model)


def _discard(model: Model) -> None:
    """A cancelled download's files go; an update keeps the installed weights."""
    if not is_installed(model):
        for f in [repo_dir(model), *(_repo_folder(repo) for repo, *_ in model.parts)]:
            shutil.rmtree(f, ignore_errors=True)
    elif have := installed_revision(model):
        try:
            _drop_old_revisions(model.repo, have)
        except Exception:  # nothing of the new revision on disk yet
            pass
        _drop_partials(model)
    with _lock:
        _progress.pop(model.id, None)


def remove(model: Model) -> int:
    """Delete the model's weights (and the files the app prepared from them) from the Mac -> bytes freed. Not while it downloads."""
    with _lock:
        if _progress.get(model.id, {}).get("state") == "downloading":
            raise RuntimeError(f"{model.name} is downloading; cancel the download first")
    folder = repo_dir(model)
    parts = [_repo_folder(repo) for repo, *_ in model.parts]
    freed = sum(_bytes_in(f) for f in [folder, *parts] if f.exists()) + prepared_bytes(model)
    _marker(model).unlink(missing_ok=True)
    for f in [folder, *parts, *prepared(model)]:  # the files prepared from these weights are of no use without them
        shutil.rmtree(f, ignore_errors=True)
    with _lock:
        _progress.pop(model.id, None)
    later(model)
    return freed


def later(model: Model) -> None:
    """Hide a model's update, and why it failed, until the next check finds it again."""
    with _lock:
        if _progress.get(model.id, {}).get("state") in ("error", "gated"):
            _progress.pop(model.id)
    if _updates.get("models", {}).pop(model.id, None) is not None:
        UPDATES_FILE.write_text(json.dumps(_updates, indent=2))


# --- update checks ---------------------------------------------------------------------------------------
# Two kinds of news, checked on launch and every 12 h while `check_model_updates` is on:
#  1. an installed model whose publisher pushed new weights (its repo's commit differs from the installed one);
#  2. a new model from a publisher we follow, newer than the models in CATALOG. Atelier can't run a new
#     architecture before its engine supports it, so these are listed as news, not offered for download.

WATCH = [  # (publisher, search text, full-name pattern of a new base model, family label). LoRAs and helper repos don't match.
    ("Qwen", "Qwen-Image", r"Qwen-Image-\d+(\.\d+)*(-Turbo)?", "Qwen-Image"),
    ("Lightricks", "LTX", r"LTX-\d+(\.\d+)*(-Diffusers)?", "LTX"),
]
UPDATES_FILE = config.APP_DIR / "model-updates.json"
CHECK_EVERY = 12 * 3600
_updates: dict = {}


def _load_updates() -> None:
    try:
        _updates.update(json.loads(UPDATES_FILE.read_text()))
    except (OSError, ValueError):
        pass


def check_updates() -> dict:
    """What a failed check could not ask keeps its last answer; when nothing answered (offline), `checked` stays too, so
    the background check tries again in 10 minutes instead of 12 hours."""
    api = HfApi()
    before, reached = dict(_updates), False
    found: dict = {"checked": time.time(), "models": {}, "new": [], "errors": []}

    def keep_news(family: str) -> None:
        found["new"] = [n for n in found["new"] if n["family"] != family] + [n for n in before.get("new", []) if n.get("family") == family]

    for model in CATALOG:
        if not model.repo or not is_installed(model):
            continue
        try:
            sha = api.model_info(model.repo).sha
        except Exception as e:
            found["errors"].append(f"{model.name}: {type(e).__name__}")
            if old := before.get("models", {}).get(model.id):
                found["models"][model.id] = old
            continue
        reached = True
        have = installed_revision(model)
        if have is None:  # installed before revisions were recorded: the current commit becomes the baseline
            _write_marker(model, {"installed": "unknown", "revision": sha})
        elif have != sha:
            found["models"][model.id] = {"revision": sha[:8], "url": f"https://huggingface.co/{model.repo}/commits/main"}
    known = {m.repo for m in CATALOG if m.repo}
    for author, contains, pattern, family in WATCH:
        try:
            ours = [api.model_info(m.repo).created_at for m in CATALOG if m.repo and m.repo.split("/")[0] == author]
            newest_ours = max(ours) if ours else None
            for m in api.list_models(author=author, search=contains, sort="created_at", limit=20):
                if m.id in known or not re.fullmatch(pattern, m.id.split("/")[1]) or (newest_ours and m.created_at and m.created_at <= newest_ours):
                    continue
                found["new"].append({"repo": m.id, "family": family, "created": m.created_at.isoformat() if m.created_at else None,
                                     "url": f"https://huggingface.co/{m.id}"})
            reached = True
        except Exception as e:
            found["errors"].append(f"{author}: {type(e).__name__}")
            keep_news(family)
    try:  # FaceFusion ships as GitHub releases; Atelier pins a tested version (engines/facefusion.py VERSION)
        from . import updates as app_updates
        from .engines.facefusion import VERSION as ff_version

        req = urllib.request.Request("https://api.github.com/repos/facefusion/facefusion/releases/latest",
                                     headers={"User-Agent": f"{config.BRAND['short_name']}-updater"})
        with urllib.request.urlopen(req, timeout=10) as r:
            tag = json.load(r)["tag_name"]
        reached = True
        if app_updates.newer(tag, ff_version):
            found["new"].append({"repo": "facefusion/facefusion", "family": "FaceFusion", "version": tag,
                                 "url": f"https://github.com/facefusion/facefusion/releases/tag/{tag}"})
    except Exception as e:
        found["errors"].append(f"FaceFusion: {type(e).__name__}")
        keep_news("FaceFusion")
    if not reached:
        found["checked"] = before.get("checked", 0)
    _updates.clear()
    _updates.update(found)
    UPDATES_FILE.write_text(json.dumps(found, indent=2))
    return found


def updates() -> dict:
    return dict(_updates)


def start_background_checks() -> None:
    _load_updates()

    def loop():
        while True:
            if config.settings()["check_model_updates"] and time.time() - _updates.get("checked", 0) > CHECK_EVERY:
                try:
                    check_updates()
                except Exception:  # offline: try again next round
                    pass
            time.sleep(600)

    threading.Thread(target=loop, daemon=True, name="model-update-check").start()
