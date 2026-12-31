"""Which mflux pipeline runs each image model (engines/mlx_image.py). Data only: no mlx or mflux import here, so the
server and the tests can read it; `pipeline()` imports the class when a job loads the model.

What a model may be asked (edit, extend, avatars, image to image) is Model.features in atelier/models.py; this table
says how the engine runs it. A new mflux text-to-image model is one Model(...) entry plus one row here.
"""

import importlib
from dataclasses import dataclass


@dataclass(frozen=True)
class Pipe:
    cls: str  # "module:Class" of the text-to-image pipeline
    config: str  # the ModelConfig factory (mflux.models.common.config.ModelConfig.<config>())
    edit: str | None = None  # "module:Class" of the edit pipeline on the same weights (edit and area; extend and avatars too on Qwen)
    qwen: bool = False  # Qwen-Image 2.1's own extras: the live preview fit (qwen_preview.npz) and the streamed low-memory plan
    negative_prompt: bool = False  # generate_image takes a negative_prompt
    guidance: bool = False  # generate_image uses guidance (the distilled models run at their default)
    local: bool = False  # load from the installed snapshot folder (model_path); Qwen keeps mflux's own cache lookup
    # the LoRA family this model takes (atelier/loras.py FAMILIES): every class here has lora_paths / lora_scales /
    # bake_lora in mflux 0.25.0 (QwenImage21, QwenImage21Edit, Flux2Klein, Flux2KleinEdit, ZImage), each with its
    # own key mapping (qwen21_lora_mapping, flux2_lora_mapping, z_image_lora_mapping). None = no LoRAs
    lora: str | None = None
    least_bits: int = 4  # never quantized below this, whatever Settings › Image precision says


_QWEN = dict(edit="mflux.models.qwen21.variants.edit.qwen_image_21_edit:QwenImage21Edit", qwen=True, negative_prompt=True, guidance=True, lora="qwen21")

PIPES = {
    "qwen-image-2.1": Pipe("mflux.models.qwen21.variants.txt2img.qwen_image_21:QwenImage21", "qwen_image_21", **_QWEN),
    "qwen-image-2.1-turbo": Pipe("mflux.models.qwen21.variants.txt2img.qwen_image_21:QwenImage21", "qwen_image_21_turbo", **_QWEN),
    # FLUX.2 klein 4B (distilled, 4 steps): mflux encodes " " as the negative itself and ignores guidance <= 1. Its edit
    # pipeline reads the same files (the photo's latents ride along as reference tokens); no mask argument, so no extend
    "flux2-klein-4b": Pipe(
        "mflux.models.flux2.variants.txt2img.flux2_klein:Flux2Klein",
        "flux2_klein_4b",
        edit="mflux.models.flux2.variants.edit.flux2_klein_edit:Flux2KleinEdit",
        local=True,
        lora="flux2-klein-4b",
    ),
    # Z-Image Turbo: mflux forces guidance 0 (supports_guidance False), so a negative prompt would never be used
    "z-image-turbo": Pipe("mflux.models.z_image.variants.z_image:ZImage", "z_image_turbo", local=True, lora="z-image"),
    # Z-Image (the undistilled base): the same class with true guidance (flow-match Euler), so a negative prompt counts.
    # 4-bit changes the picture (2026-12-20: oversaturated, illustration-like, another composition from the same seed;
    # 8-bit matches bf16), so it never runs below 8-bit. Z-Image Turbo's LoRAs load on it (same keys; 2026-12-21 GPU run)
    "z-image": Pipe("mflux.models.z_image.variants.z_image:ZImage", "z_image", local=True, negative_prompt=True, guidance=True, least_bits=8, lora="z-image"),
}


def pipe(model_id: str) -> Pipe:
    if model_id not in PIPES:
        raise ValueError(f"no image pipeline for model {model_id!r}")
    return PIPES[model_id]


def image_strength(change, steps: int | None = None) -> float | None:
    """The app's strength (how much of the start image changes: the Image screen's "How much changes") as mflux's
    image_strength, which means the opposite for every pipeline here (Qwen-Image 2.1, FLUX.2 klein, Z-Image): the
    fraction of the steps skipped, Config.init_time_step = max(1, int(steps * image_strength)), so 1.0 returned the
    start image untouched and 0.2 a new picture (probe 2026-12-20). 1.0 here is 0 there: a new picture from the prompt.
    steps: the job's step count; the share kept is then at most (steps - 1) / steps, so at least one step runs (the
    server refuses strength below 0.05, but 0 there would load the model, run nothing and return the start picture)."""
    if change is None:
        return None
    kept = round(1 - max(0.0, min(1.0, float(change))), 6)  # rounded: 1 - 0.8 is 0.19999..., one step fewer at 10 steps
    return min(kept, round((steps - 1) / steps, 6)) if steps and steps > 1 else kept


def load_class(path: str):
    module, name = path.split(":")
    return getattr(importlib.import_module(module), name)


def pipeline(model_id: str, edit: bool = False):
    """(class, ModelConfig) for a model: its edit pipeline when edit, refused when it has none."""
    p = pipe(model_id)
    if edit and not p.edit:
        raise ValueError(f"{model_id} has no edit pipeline")
    from mflux.models.common.config import ModelConfig

    return load_class(p.edit if edit else p.cls), getattr(ModelConfig, p.config)()
