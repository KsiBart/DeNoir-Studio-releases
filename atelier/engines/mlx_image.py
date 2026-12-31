"""Image generation with mflux (MLX, runs natively on the Apple GPU).

Params (all optional except prompt): prompt, negative_prompt, width, height, steps, guidance, seed, count,
image (an uploaded file name, for image-to-image) and strength (0..1, how much of that image changes; mflux's
image_strength is the opposite, see image_models.image_strength).
edit_image (an uploaded photo) turns the job into an edit: the prompt is an instruction ("change her jacket to a red
raincoat") and the model's edit pipeline (Qwen-Image 2.1's or FLUX.2 klein's) keeps the rest of the photo. Same
weights, so nothing extra to download; the output follows the photo's aspect ratio at about 1 megapixel, and
width/height are ignored.
_refs (set by avatars.py only, never by a client: absolute paths of an avatar's reference pictures, maybe none) runs
the same edit pipeline with those pictures as images 1..n at width x height; _index offsets the output file numbers.
extend ({"shape": "16:9" | ... | "margin"}, with image an upload) outpaints that picture to the shape with the same
edit pipeline and a mask (engines/outpaint.py); the prompt, optional, says what the new area shows.
area ({"mask": an upload}, with image an upload) changes only the part of that picture the mask marks (engines/area.py),
at the picture's own size; without a prompt what is there is removed. Every other pixel stays the original's.
loras ([{"name", "scale"}], up to 3 files of the LoRA folder, atelier/loras.py; checked by jobs.submit) are handed to
mflux as lora_paths / lora_scales when the model loads, in every mode (text to image, image to image, edit, extend).
mflux bakes them into the transformer's weights (bake_lora, its default): a step costs what it costs without them and
nothing stays loaded beside the model, but the loaded copy is that model with those LoRAs at those strengths, so a job
with other LoRAs or strengths (or none) loads the model again. One model in memory, as before.

control ("pose" | "depth") with control_image (an upload) and control_strength: the picture follows that photo's pose or
depth (Z-Image Turbo, engines/control.py). The control model is loaded beside the base model by the first such job and
stays until that is unloaded; jobs without control never run it.

Memory (2026-12-05, M5 Ultra, bf16): ~31 GB of weights through the steps, 42.7 GB in use at the VAE decode at 1 MP
(85 GB at 2048²). Uncapped, MLX kept up to 59 GB of freed buffers cached on top (footprint 73 GB at 1024², 92 extend,
126 at 2048²). A job holds that cache to CACHE_GB, so the footprint stays within Model.peak_gb (+ gb_per_mp).
"""

import io
import random
import subprocess
import tempfile
import time
import traceback
from pathlib import Path

import numpy as np

import mlx.core as mx
from PIL import Image
from mflux.models.common.vae.tiling_config import TilingConfig
from mflux.models.qwen21.latent_creator.qwen_image21_latent_creator import QwenImage21LatentCreator
from mflux.models.qwen21.variants.edit.qwen_image_21_edit import QwenImage21Edit
from mflux.models.qwen21.variants.txt2img.qwen_image_21 import QwenImage21
from mflux.utils.exif_orientation import open_oriented

from .. import config, crashlog, loras
from . import GRID, PREVIEWS, area, control, image_models, opaque, outpaint, output_path, read_ahead, stream
from ..models import BY_ID, unsupported
from .memory import GB, cap_mlx, low_plan, release_mlx

# smallest cache that kept every case within ~10% of uncapped speed (2026-12-05: base 1024², Turbo 1360x768 and 2048²,
# edit, extend); 0 made edit and extend steps 45% slower; uncapped, the 2048² decode took 32 s instead of 10
CACHE_GB = 4
CONTROL_STRENGTH = 0.8  # when none is sent; the model card: 0.65 to 1
NO_CFG = {"qwen-image-2.1-turbo"}  # mflux's Turbo scheduler refuses any guidance but 1: an extend retry there only changes the seed


_FIT = np.load(Path(__file__).with_name("qwen_preview.npz"))  # scripts/fit_preview.py: 64 latent channels -> 4x4 RGB


def preview(latents, width: int, height: int) -> bytes:
    """A soft JPEG of the image so far, straight from the latents (no VAE): 1/4 of the final size."""
    gh, gw, b = height // 16, width // 16, int(_FIT["block"])
    lat = np.array(latents.astype(mx.float32)).reshape(gh * gw, 64)
    px = (lat @ _FIT["weight"] + _FIT["bias"]).reshape(gh, gw, b, b, 3).transpose(0, 2, 1, 3, 4).reshape(gh * b, gw * b, 3)
    buf = io.BytesIO()
    Image.fromarray(((np.clip(px, -1, 1) + 1) * 127.5).astype(np.uint8)).save(buf, "JPEG", quality=80)
    return buf.getvalue()


def _guess(latents, prev, scheduler, t):
    """The model's current guess of the finished image, not the half-noisy latents: each step is an Euler step
    latents = prev + (sigma[t+1] - sigma[t]) * v, and the clean image is latents - sigma[t+1] * v. Early previews
    then show the picture instead of noise. Falls back to the latents when the scheduler has no sigmas."""
    sig = getattr(scheduler, "_sigmas", None)
    if prev is None or sig is None:
        return latents
    now, nxt = float(sig[t]), float(sig[t + 1])
    if nxt == now:
        return latents
    return latents - nxt * (latents - prev) / (nxt - now)


class _Progress:
    """mflux in-loop callback -> job progress and a live preview. Raising here (jobs.Cancelled) stops the loop."""

    def __init__(self, report, index, count, job=None, label=None, live=True):
        self.report, self.index, self.count, self.job, self.last, self.prev = report, index, count, job, 0.0, None
        self.label = label or f"Image {index + 1}/{count}"
        self.live = live  # the preview fit is Qwen-Image 2.1's (64 latent channels): other models show progress only

    def call_in_loop(self, t, seed, prompt, latents, config, time_steps):
        if self.live and self.job and time.time() - self.last > 0.3:  # a few per second is plenty to watch
            PREVIEWS[self.job.id] = preview(_guess(latents, self.prev, config.scheduler, t), config.width, config.height)
            self.last = time.time()
        self.prev = latents
        done = (time_steps.n + 1) / max(1, time_steps.total)
        self.report((self.index + done) / self.count, f"{self.label} · step {time_steps.n + 1}/{time_steps.total}")


class _Pin:
    """Holds everything outside the marked area to the original while FLUX.2 klein paints, as Qwen's edit pipeline does
    for its mask_image: after each step the tiles outside go back to the original, noised to where the step ended.
    mflux hands callbacks the latents array itself, so writing into it changes the run."""

    def __init__(self, klein, picture: Path, tiles):
        self.klein, self.picture = klein, picture
        self.paint = mx.array(tiles.reshape(1, -1, 1))

    def call_before_loop(self, seed, prompt, latents, config, **_):
        from mflux.models.flux2.variants.edit.flux2_klein_edit_helpers import _Flux2KleinEditHelpers as helpers

        source, _ = helpers.prepare_reference_image_conditioning(vae=self.klein.vae, tiling_config=self.klein.tiling_config, image_paths=[str(self.picture)], batch_size=1)
        if source.shape != latents.shape:  # never by broadcasting: it would paint the picture's first tile everywhere
            raise RuntimeError(f"area: the picture has {source.shape[1]} tiles, the canvas {latents.shape[1]}")
        self.noise, self.source = mx.array(latents), source

    def call_in_loop(self, t, seed, prompt, latents, config, time_steps):
        there = self.source + config.scheduler.sigmas[t + 1] * (self.noise - self.source)
        latents[:] = (self.paint * latents + (1 - self.paint) * there).astype(latents.dtype)


LOW_CACHE_GB = 1  # low-memory mode: the cache counts against a small Mac's memory; 1 GB kept the speed (2026-12-06)
EDIT_EXTRA_GB = 3  # an edit in low-memory mode peaked 2.7 GB above text to image (q8 16.3 GB, streamed 9.0; 2026-12-06)


class Engine:
    def __init__(self):
        self._models: dict[tuple, QwenImage21] = {}
        self._plan = None  # low-memory plan of the job being run (memory.low_plan): None, "q8" or "stream"
        self._files = None  # open weight files of a streamed model

    def _model(self, model_id: str, progress, edit: bool = False, adapters: tuple = ()):
        """The loaded pipeline for a job. adapters: ((path, scale, mtime, size), ...) of its LoRAs (_adapters): part
        of the loaded copy's key, so other LoRAs, other strengths or a replaced file load the model again."""
        precision, plan = config.settings()["image_precision"], self._plan
        key = (model_id, precision, edit, plan, adapters)
        cap_mlx()  # before loading and before every job: never take the memory macOS needs (engines/memory.py)
        if key not in self._models:
            # a model, precision or mode change replaces the loaded copy: one model at a time, and the edit pipeline
            # holds its own copy of the same weights (plus the vision tower), two copies would double the memory
            self.unload()
            pipe, quantize = image_models.pipe(model_id), None if precision == "bf16" else int(precision)
            snapshot = _snapshot(BY_ID[model_id].repo)
            if pipe.local and not snapshot:  # never let mflux fetch a whole repo by its id (STATUS.md lesson 4)
                raise RuntimeError(f"{BY_ID[model_id].name} is not installed. Install it from the Models screen.")
            if snapshot and not plan:  # low-memory mode reads only what each step needs, when it needs it
                read_ahead(sorted(snapshot.rglob("*.safetensors")), progress)
            cls, model_config = image_models.pipeline(model_id, edit)
            cls = globals().get(cls.__name__, cls)  # the Qwen classes imported above (the tests replace them there)
            # mflux applies them after the weights (and after its own quantization) and bakes them in; without LoRAs
            # the call is the one it was before
            lora = {"lora_paths": [a[0] for a in adapters], "lora_scales": [a[1] for a in adapters]} if adapters else {}
            if lora and plan and pipe.qwen:  # loras.check refuses this at submit; a job queued before the plan changed lands here
                raise RuntimeError(loras.low_memory_refusal(BY_ID[model_id], {"loras": [{}]}) or "LoRAs can't run in low-memory mode")
            if lora:
                progress(0, "Loading model · adding " + ("the LoRA" if len(adapters) == 1 else f"{len(adapters)} LoRAs"))
            if not pipe.qwen:  # other models: low-memory mode is mflux's own q8 (4-bit if chosen) or q4, measured per model
                kw = {"model_path": str(snapshot)} if pipe.local else {}
                bits = 4 if plan == "q4" or (plan and precision == "4") else 8 if plan else quantize
                bits = max(bits, pipe.least_bits) if bits else bits  # a model 4-bit visibly degrades stays at 8
                self._models[key] = _load(cls, adapters, quantize=bits, model_config=model_config, **kw, **lora)
                return self._models[key]
            # low-memory mode quantizes below itself: mflux's edit pipeline would quantize the (streamed) text encoder too
            qwen = _load(cls, adapters, quantize=None if plan else quantize, model_config=model_config, **lora)
            if plan:
                if not snapshot:
                    raise RuntimeError(f"{BY_ID[model_id].name} is not installed. Install it from the Models screen.")
                self._files = stream._Files()
                stream.mlx_text_encoder(qwen.text_encoder, snapshot, self._files)  # 14 GB -> one layer at a time
                if plan == "stream":  # read as stored (bf16): the full image, 44 dB (the tiled decode)
                    stream.mlx_transformer(qwen.transformer, snapshot, self._files)
                else:  # 8-bit unless 4-bit was chosen: 37 dB from the full image; 4-bit draws another picture
                    _quantize(qwen, 4 if precision == "4" else 8, progress)
                qwen.tiling_config = TilingConfig()  # the 1 MP decode took ~7 GB more in one piece
            self._models[key] = qwen
        return self._models[key]

    def run(self, job, model, progress):
        p, edit = job.params, job.params.get("edit_image") or job.params.get("extend") or job.params.get("area") or "_refs" in job.params
        if lack := unsupported(model, "image", p):  # the server refuses these first; avatars.py and old jobs land here
            raise ValueError(lack)
        mp = 0 if edit else _snap(p.get("width", 1024)) * _snap(p.get("height", 1024)) / 1e6  # as engines.output_megapixels
        self._plan = low_plan(model, mp, EDIT_EXTRA_GB if edit else 0, lora_gb=loras.size_gb(p))  # as memory.need counts them
        if self._plan:
            job.params["low_memory"] = True  # the gallery and the time estimate tell these runs apart
        previous = mx.set_cache_limit((LOW_CACHE_GB if self._plan else CACHE_GB) * GB)
        try:
            if p.get("area"):
                return self._area(job, model, progress)
            if edit:
                return self._edit(job, model, progress)
            return self._generate(job, model, progress)
        except BaseException as e:  # a Cancel's traceback held the stopped step's arrays (8 GB on FLUX.2 klein) in MLX's cache
            traceback.clear_frames(e.__traceback__)
            raise
        finally:  # a job's freed working buffers stay in MLX's cache otherwise (~60 GB after an edit), under the next job
            mx.set_cache_limit(previous)
            release_mlx()

    def _generate(self, job, model, progress):
        p = job.params
        d, pipe = model.defaults, image_models.pipe(model.id)
        width, height, steps = _snap(p.get("width", d["width"])), _snap(p.get("height", d["height"])), int(p.get("steps", d["steps"]))
        follow = self._follow(job, width, height, progress) if p.get("control") else None  # first: a photo without a person loads nothing
        progress(0, "Loading model")
        qwen = self._model(model.id, progress, adapters=_adapters(p))
        if follow and getattr(qwen, "controlnet", None) is None:
            progress(0, "Loading model · adding pose and depth control")
            control.attach(qwen, qwen.bits)
        count = max(1, min(8, int(p.get("count", 1))))
        seed = int(p.get("seed") if p.get("seed") not in (None, "", -1) else random.randrange(2**31))
        image = str(config.UPLOADS / p["image"]) if p.get("image") else None
        outputs = []
        for i in range(count):
            cb = _Progress(progress, i, count, job, live=pipe.qwen)
            qwen.callbacks.register(cb)
            # a model without guidance or a negative prompt runs at its own default (mflux ignores or refuses them)
            extra = {"negative_prompt": p.get("negative_prompt") or None} if pipe.negative_prompt else {}
            same = dict(seed=seed + i, prompt=p["prompt"], num_inference_steps=steps, width=width, height=height)
            try:
                result = control.generate(qwen, follow, float(p.get("control_strength") or CONTROL_STRENGTH), **same) if follow else qwen.generate_image(
                    **same,
                    **extra,
                    guidance=float(p.get("guidance", d["guidance"]) if pipe.guidance else d["guidance"]),
                    image_path=image,
                    image_strength=image_models.image_strength(p.get("strength"), steps) if image else None,
                )
            finally:
                qwen.callbacks.in_loop.remove(cb)
            out = output_path(job, "png", i)
            result.image.save(out)
            outputs.append(out)
            job.outputs.append(str(out.relative_to(config.OUTPUTS)))  # shown while the rest render; kept if cancelled
            progress((i + 1) / count, f"Image {i + 1} of {count} ready")
        job.params["seed"] = seed  # so the gallery can show and reuse it
        return outputs

    def _follow(self, job, width: int, height: int, progress):
        """The control picture of a job's photo (engines/control.py), shown as the job's preview."""
        kind = job.params["control"]
        progress(0, f"Reading the {kind} of the photo")
        picture = control.guide(_readable(config.UPLOADS / job.params["control_image"]), kind, width, height)
        picture.save(buf := io.BytesIO(), "JPEG", quality=80)
        PREVIEWS[job.id] = buf.getvalue()
        return picture

    def _edit(self, job, model, progress):
        """Edit an uploaded photo by instruction; like run(), each result lands in job.outputs as soon as it is saved."""
        p, d, pipe = job.params, model.defaults, image_models.pipe(model.id)
        prompt, mask, src = p.get("prompt", ""), None, None
        if "_refs" in p:  # an avatar: its references at a small budget (bigger ones pull the picture towards them)
            photos, budget = [Path(r) for r in p["_refs"]], AVATAR_REF_RESOLUTION
            width, height = int(p["width"]), int(p["height"])
        elif p.get("extend"):  # outpaint: the picture on a padded canvas, the model paints only the borders
            with open_oriented(_readable(config.UPLOADS / p["image"])) as im:
                src = im.convert("RGB")
            box = outpaint.canvas(src.width, src.height, p["extend"]["shape"])
            width, height = QwenImage21LatentCreator.dimensions(EDIT_RESOLUTION, box[0] / box[1])
            pad, mask = outpaint.work_canvas(src, box, (width, height))
            photos, budget, prompt = [pad], EDIT_RESOLUTION, outpaint.instruction(prompt)
            job.params["width"], job.params["height"] = box[:2]  # the result's real size: the original stays at its own
        else:
            photos, budget = [_readable(config.UPLOADS / p["edit_image"])], EDIT_RESOLUTION
            with open_oriented(photos[0]) as im:
                width, height = QwenImage21LatentCreator.dimensions(EDIT_RESOLUTION, im.width / im.height)
            job.params["width"], job.params["height"] = width, height  # the real output size, for the live preview and the gallery
        progress(0, "Loading model")
        qwen = self._model(model.id, progress, edit=True, adapters=_adapters(p))
        count = 1 if src else max(1, min(8, int(p.get("count", 1))))
        tries = outpaint.TRIES if src else 1  # extend: up to 3 seeds, the first that passes outpaint.check wins
        faces = _faces(src) if src else None  # only an original with faces is checked for an extra one
        seed = int(p.get("seed") if p.get("seed") not in (None, "", -1) else random.randrange(2**31))
        guidance = float(p.get("guidance", d["guidance"]))
        outputs = []
        for i in range(count):
            best = None
            for k in range(tries):
                cb = _Progress(progress, i * tries + k, count * tries, job, f"Try {k + 1} of {tries}" if src else None, live=pipe.qwen)
                retry = k > 0 and guidance <= 1 and model.id not in NO_CFG
                # Qwen's edit takes a negative prompt, a pixel budget for the references and a mask (extend); FLUX.2
                # klein's encodes " " itself, each reference at its own size, and has no mask (edit only, Model.features)
                extra = dict(
                    negative_prompt=outpaint.RETRY_NEGATIVE if retry else (p.get("negative_prompt") or "") if guidance > 1 else None,  # the edit pipeline needs one for guidance
                    output_resolution=budget,
                    mask_image=mask,
                ) if pipe.qwen else {}
                qwen.callbacks.register(cb)
                try:
                    result = qwen.generate_image(
                        seed=seed + i + k,
                        prompt=prompt,
                        num_inference_steps=int(p.get("steps", d["steps"])),
                        guidance=outpaint.RETRY_GUIDANCE if retry else guidance if pipe.guidance else d["guidance"],
                        width=width,
                        height=height,
                        image_paths=[str(f) if isinstance(f, Path) else f for f in photos],  # the extend canvas is in memory
                        **extra,
                    )
                finally:
                    qwen.callbacks.in_loop.remove(cb)
                image = result.image.convert("RGB")  # the edit pipeline returns RGBA; a photo stays opaque
                if not src:
                    best = (image, None, seed)
                    break
                progress((i * tries + k + 1) / (count * tries), f"Checking try {k + 1}")  # also where Cancel lands between tries
                image = outpaint.composite(src, image, box)
                verdict = outpaint.check(image, box, faces and (faces, _faces(image) or 0))
                crashlog.log.info("job %s: extend try %d %s, score %s %s", job.id, k + 1, "passed" if verdict[0] else "failed", verdict[1], verdict[2])
                if best is None or verdict[1] < best[1][1]:
                    best = (image, verdict, seed + i + k)
                if verdict[0]:
                    break
            image, verdict, used = best
            if src:
                job.params["seed"], job.params["extend_tries"] = used, k + 1
                if not verdict[0]:
                    job.params["extend_note"] = f"No try passed the check ({verdict[2]}): kept the best of {tries}"
            out = output_path(job, "png", i + int(p.get("_index", 0)))
            image.save(out)
            outputs.append(out)
            job.outputs.append(str(out.relative_to(config.OUTPUTS)))
            progress((i + 1) / count, f"Edit {i + 1} of {count} ready")
        if not src:
            job.params["seed"] = seed
        return outputs

    def _area(self, job, model, progress):
        """Change what the mask marks in an uploaded picture; the rest stays, pixel for pixel, at its own size.
        Separate areas are painted one after the other, each on the picture with the ones before it done."""
        p = job.params
        src = opaque(_readable(config.UPLOADS / p["image"]))  # a cut-out: on white, as everywhere
        if isinstance(src, Path):
            with open_oriented(src) as im:
                src = im.convert("RGB")
        with Image.open(config.UPLOADS / p["area"]["mask"]) as im:
            parts = area.split(im, src.size)
        job.params["width"], job.params["height"] = src.size
        progress(0, "Loading model")
        pipeline = self._model(model.id, progress, edit=True, adapters=_adapters(p))
        count = max(1, min(8, int(p.get("count", 1))))
        seed = int(p.get("seed") if p.get("seed") not in (None, "", -1) else random.randrange(2**31))
        outputs, same, runs = [], 0, count * len(parts)
        for i in range(count):
            picture = src
            for n, part in enumerate(parts):
                at = i * len(parts) + n
                label = f"Image {i + 1}/{count}" if count > 1 else f"Area {n + 1}/{len(parts)}" if len(parts) > 1 else "Removing" if p["area"].get("remove") or not p.get("prompt") else "Painting the area"
                picture, done = self._paint(pipeline, model, p, picture, area.plan(picture, part), seed + i, lambda: _Progress(progress, at, runs, job, label, live=False))
                same += not done
            out = output_path(job, "png", i)
            picture.save(out)
            outputs.append(out)
            job.outputs.append(str(out.relative_to(config.OUTPUTS)))
            progress((i + 1) / count, f"Image {i + 1} of {count} ready")
        if same == runs:
            job.params["area_note"] = "The area looks almost the same. Say more exactly what it should show, or mark a little more around it."
        job.params["seed"] = seed
        return outputs

    def _paint(self, pipeline, model, p, picture, work, seed: int, watch):
        """One marked area (area.Plan) of `picture` painted: (the picture with it, whether anything changed). A model may
        make its change elsewhere or not at all: then it tries once more, shown where the area is."""
        qwen = image_models.pipe(model.id).qwen
        with tempfile.TemporaryDirectory() as tmp:  # klein reads its references from files
            whole, pointed = Path(tmp) / "picture.png", Path(tmp) / "area.png"
            work.picture.save(whole)
            area.pointed(work).save(pointed)
            pin = None if qwen else _Pin(pipeline, whole, area.tiles(work.mask))
            for again in (False, True):
                held = [c for c in (pin, watch()) if c]
                for c in held:
                    pipeline.callbacks.register(c)
                try:
                    result = pipeline.generate_image(
                        seed=seed + 1000 * again,
                        prompt=area.instruction(p.get("prompt", ""), p["area"].get("remove"), point=again),
                        num_inference_steps=int(p.get("steps", model.defaults["steps"])),
                        guidance=model.defaults["guidance"],
                        width=work.size[0],
                        height=work.size[1],
                        image_paths=[str(whole), str(pointed)] if again else [str(whole)],
                        **(dict(output_resolution=EDIT_RESOLUTION, mask_image=work.mask) if qwen else {}),
                    )
                finally:
                    for c in held:
                        pipeline.callbacks.in_loop.remove(c)
                    if pin:
                        pipeline.callbacks.before_loop.remove(pin)
                painted = result.image.convert("RGB")
                if done := area.changed(work, painted):
                    break
                crashlog.log.info("area: try %d changed nothing", again + 1)
        return area.composite(picture, painted, work), done

    def unload(self):
        self._models.clear()
        if getattr(self, "_files", None):  # engines made without __init__ in tests have none
            self._files.close()
            self._files = None
        release_mlx()


def _adapters(params: dict) -> tuple:
    """A job's LoRAs as the loaded copy's key: (path, scale, mtime, size) each, in the order given."""
    out = []
    for path, scale in loras.files(params):
        stat = path.stat()
        out.append((str(path), scale, stat.st_mtime_ns, stat.st_size))
    return tuple(out)


def _load(cls, adapters: tuple, **kw):
    """The pipeline with its LoRAs. mflux refuses a LoRA whose layers do not match the model, or that it cannot read
    (ValueError, FileNotFoundError), before any step runs: the job fails with which files and why, not a traceback's
    last line; the half-built model is dropped."""
    if not adapters:
        return cls(**kw)
    try:
        return cls(**kw)
    except (ValueError, FileNotFoundError) as e:
        release_mlx()
        names = ", ".join(Path(a[0]).name for a in adapters)
        raise RuntimeError(f"The LoRA didn't load ({names}): {str(e)[:400]}") from e


def _quantize(qwen, bits: int, progress) -> None:
    """The transformer in `bits`, quantized now one block at a time: left lazy, the first step quantized all of it at
    once (the bf16 copy and the quantized one together) and, under a small Mac's memory limit, took 4x longer."""
    from mlx import nn

    nn.quantize(qwen.transformer, bits=bits)  # the layers mflux quantizes (all Linear), group size 64 as mflux
    blocks = qwen.transformer.transformer_blocks
    for i, block in enumerate(blocks):
        mx.eval(block.parameters())
        progress(0, f"Loading model · {bits}-bit {round(100 * (i + 1) / len(blocks))}%")
    mx.eval(qwen.transformer.parameters())
    qwen.bits = bits  # recorded in the image's metadata, as mflux does


EDIT_RESOLUTION = 1024  # pixel budget of an edit (output ~1 MP); the size mflux validated the edit pipeline at
AVATAR_REF_RESOLUTION = 512  # pixel budget of an avatar's references (docs/AVATARS.md): enough for the face, frees the scene


def _faces(image) -> int | None:
    """Faces in a picture (FaceFusion's detector, a few seconds on the CPU), None without FaceFusion."""
    import tempfile

    from .. import avatars

    with tempfile.NamedTemporaryFile(suffix=".png") as f:
        image.save(f.name)
        found = avatars.embed([Path(f.name)])
    return found[0]["faces"] if found else None


def _readable(path: Path) -> Path:
    """HEIC/HEIF photos (iPhone) are turned into PNG with macOS's own sips: Pillow cannot open them without a plugin."""
    if path.suffix.lower() not in (".heic", ".heif"):
        return path
    png = path.with_suffix(".png")
    if not png.exists():
        if subprocess.run(["sips", "-s", "format", "png", str(path), "--out", str(png)], capture_output=True, timeout=120).returncode:
            raise ValueError("This photo could not be read. Try a JPEG or PNG.")
    return png


def _snap(px) -> int:
    """Every image model here works on 16 px tiles (Qwen-Image 2.1, FLUX.2 klein, Z-Image); round to the nearest multiple of 16 within 256..2048."""
    step, lo, hi = GRID["mlx_image"]
    return max(lo, min(hi, round(int(px) / step) * step))


def _snapshot(repo: str) -> Path | None:
    """The installed snapshot folder of a Hugging Face repo, or None (then mflux finds the files itself)."""
    from huggingface_hub import try_to_load_from_cache

    from .. import models

    for healed in (False, True):
        for probe in ("model_index.json", "config.json"):
            hit = try_to_load_from_cache(repo, probe)
            if isinstance(hit, str):
                return Path(hit).parent
        if healed or not any(models.heal_ref(m) for m in models.CATALOG if m.repo == repo and models.is_installed(m)):
            return None  # installed by commit before refs/main was written: heal_ref writes it, then look again
    return None
