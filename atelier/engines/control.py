"""Pose and depth control for Z-Image Turbo: a photo gives the pose or the layout, the prompt everything else.

Two halves, both used by engines/mlx_image.py:
  * `guide()` turns the photo into the picture the control model reads: a skeleton of the people in it (RT-DETR finds
    them, ViTPose their joints, drawn as OpenPose draws them, the drawing the model was trained on) or a depth map
    (Depth Anything V2 Small). Small PyTorch models, run on the CPU for a second or so and dropped again. mflux has its
    own for this, but it fetches OpenPose's and Apple DepthPro's weights, both for non-commercial research only; these
    three are Apache 2.0, like Z-Image Turbo and the control model.
  * `attach()` puts the control model (Z-Image-Turbo-Fun-Controlnet-Union 2.1) beside a loaded ZImage, and `generate()`
    runs mflux's ControlNet loop on the two: the base model is not loaded a second time.

The files are one entry of the Models screen (models.CONTROL_MODEL): the control weights and its `parts`.
"""

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageOps

from ..models import CONTROL_MODEL, control_weights, part_dir

NO_PERSON = "No person was found in the photo to take a pose from. Try a photo that shows the whole body, or use Depth."
MEAN, STD = (0.485, 0.456, 0.406), (0.229, 0.224, 0.225)
PERSON, SEEN = 0.5, 0.3  # confidence from which a person, and a joint of theirs, counts

# OpenPose's 18 joints from COCO's 17 (ViTPose's order); its neck (None) is the middle of the shoulders
JOINTS = [0, None, 6, 8, 10, 5, 7, 9, 12, 14, 16, 11, 13, 15, 2, 1, 4, 3]
LIMBS = [
    (1, 2),
    (1, 5),
    (2, 3),
    (3, 4),
    (5, 6),
    (6, 7),
    (1, 8),
    (8, 9),
    (9, 10),
    (1, 11),
    (11, 12),
    (12, 13),
    (1, 0),
    (0, 14),
    (14, 16),
    (0, 15),
    (15, 17),
]
COLOURS = [
    (255, 0, 0),
    (255, 85, 0),
    (255, 170, 0),
    (255, 255, 0),
    (170, 255, 0),
    (85, 255, 0),
    (0, 255, 0),
    (0, 255, 85),
    (0, 255, 170),
    (0, 255, 255),
    (0, 170, 255),
    (0, 85, 255),
    (0, 0, 255),
    (85, 0, 255),
    (170, 0, 255),
    (255, 0, 255),
    (255, 0, 170),
    (255, 0, 85),
]


def guide(photo: Path, kind: str, width: int, height: int) -> Image.Image:
    """The control picture of an upload at the output's size: "pose" or "depth". The photo is cropped to the output's
    shape around its middle, never stretched (a stretched body is another pose)."""
    from .. import engines

    source = engines.opaque(photo)
    with source if isinstance(source, Image.Image) else Image.open(source) as im:
        im = ImageOps.fit(ImageOps.exif_transpose(im).convert("RGB"), (width, height), Image.Resampling.LANCZOS)
    return pose(im) if kind == "pose" else depth(im)


def depth(im: Image.Image) -> Image.Image:
    """Near is white, far is black."""
    import torch
    from transformers import AutoImageProcessor, AutoModelForDepthEstimation

    folder = part_dir("depth-anything/Depth-Anything-V2-Small-hf")
    processor, model = (
        AutoImageProcessor.from_pretrained(folder),
        AutoModelForDepthEstimation.from_pretrained(folder, dtype=torch.float32),
    )
    with torch.inference_mode():
        d = model.eval()(**processor(images=im, return_tensors="pt")).predicted_depth[0].numpy()
    d = (d - d.min()) / max(float(d.max() - d.min()), 1e-6)
    return Image.fromarray((d * 255).round().astype(np.uint8)).resize(im.size, Image.Resampling.BICUBIC).convert("RGB")


def pose(im: Image.Image) -> Image.Image:
    return draw_pose(im.size, people(im))


def people(im: Image.Image) -> list[tuple[np.ndarray, np.ndarray]]:
    """Every person in the picture as (17 COCO joints x, y; their 17 confidences). ValueError when there is none."""
    import torch
    from transformers import AutoImageProcessor, RTDetrForObjectDetection, VitPoseForPoseEstimation

    folder = part_dir("PekingU/rtdetr_r50vd_coco_o365")
    processor, model = (
        AutoImageProcessor.from_pretrained(folder),
        RTDetrForObjectDetection.from_pretrained(folder, dtype=torch.float32),
    )
    with torch.inference_mode():
        found = model.eval()(**processor(images=im, return_tensors="pt"))
    found = processor.post_process_object_detection(found, target_sizes=[(im.height, im.width)], threshold=PERSON)[0]
    boxes = found["boxes"][found["labels"] == 0].numpy()  # COCO's first class is person
    if not len(boxes):
        raise ValueError(NO_PERSON)

    model = VitPoseForPoseEstimation.from_pretrained(
        part_dir("usyd-community/vitpose-base-simple"), dtype=torch.float32
    ).eval()
    return [_joints(im, box, model) for box in boxes]


def _joints(im: Image.Image, box, model) -> tuple[np.ndarray, np.ndarray]:
    """One person's 17 joints. ViTPose's own steps (transformers' processor for it needs SciPy, which the app does not
    ship): the box widened to 3:4 and by a quarter, seen at 192x256, and each joint's peak in its 48x64 heatmap."""
    import torch

    x0, y0, x1, y1 = box
    h = 1.25 * max(y1 - y0, (x1 - x0) * 4 / 3)
    w, cx, cy = h * 3 / 4, (x0 + x1) / 2, (y0 + y1) / 2
    left, top = cx - w / 2, cy - h / 2
    crop = im.transform(
        (192, 256), Image.Transform.AFFINE, (w / 192, 0, left, 0, h / 256, top), Image.Resampling.BICUBIC
    )
    x = (np.asarray(crop, dtype=np.float32) / 255 - MEAN) / STD
    with torch.inference_mode():
        maps = model(pixel_values=torch.from_numpy(x).permute(2, 0, 1)[None].float()).heatmaps[0].numpy()
    joints, sure = np.zeros((17, 2)), maps.reshape(17, -1).max(1)
    for n, m in enumerate(maps):
        v, u = np.unravel_index(m.argmax(), m.shape)
        near = m[max(0, v - 1) : v + 2, max(0, u - 1) : u + 2].clip(0)  # between the cells: the peak's centre of mass
        vs, us = np.mgrid[max(0, v - 1) : min(m.shape[0], v + 2), max(0, u - 1) : min(m.shape[1], u + 2)]
        total = max(float(near.sum()), 1e-6)
        joints[n] = (
            left + ((us * near).sum() / total + 0.5) * w / m.shape[1],
            top + ((vs * near).sum() / total + 0.5) * h / m.shape[0],
        )
    return joints, sure


def draw_pose(size: tuple[int, int], found: list) -> Image.Image:
    """OpenPose's drawing on black: a dimmed coloured ellipse per limb, a full-colour dot per joint."""
    canvas, r = Image.new("RGB", size), max(2, round(min(size) / 130))
    pen, drawn, bodies = ImageDraw.Draw(canvas), False, []
    for xy, sure in found:
        shoulders = min(sure[5], sure[6])
        xy, sure = [*xy, (xy[5] + xy[6]) / 2], [*sure, shoulders]
        bodies.append(
            [tuple(xy[17 if j is None else j]) if sure[17 if j is None else j] >= SEEN else None for j in JOINTS]
        )
    for n, (a, b) in enumerate(LIMBS):
        for body in bodies:
            if body[a] is None or body[b] is None:
                continue
            (x0, y0), (x1, y1) = body[a], body[b]
            along = np.linspace(0, 2 * np.pi, 40)
            half, turn = np.hypot(x1 - x0, y1 - y0) / 2, np.arctan2(y1 - y0, x1 - x0)
            u, v = half * np.cos(along), r * np.sin(along)
            pen.polygon(
                list(
                    zip(
                        (x0 + x1) / 2 + u * np.cos(turn) - v * np.sin(turn),
                        (y0 + y1) / 2 + u * np.sin(turn) + v * np.cos(turn),
                    )
                ),
                fill=tuple(int(c * 0.6) for c in COLOURS[n]),
            )
            drawn = True
    if not drawn:
        raise ValueError(NO_PERSON)
    for n in range(18):
        for body in bodies:
            if body[n] is not None:
                pen.ellipse([body[n][0] - r, body[n][1] - r, body[n][0] + r, body[n][1] + r], fill=COLOURS[n])
    return canvas


def attach(zimage, bits: int | None) -> None:
    """Load the control model beside a loaded ZImage (`zimage.controlnet`), in the same precision. What mflux's
    ZImageInitializer.init_controlnet does after the base model, from the installed file: mflux's own lookup would
    fetch an older file of that repo, one not distilled for 8 steps."""
    from mflux.models.common.weights.loading.weight_applier import WeightApplier
    from mflux.models.common.weights.loading.weight_loader import WeightLoader
    from mflux.models.z_image.variants.controlnet.transformer_controlnet import ZImageControlNet, ZImageControlNetConfig
    from mflux.models.z_image.weights.z_image_controlnet_weight_definition import (
        ZImageControlnetWeightDefinition as Weights,
    )

    file = control_weights()
    if not file:
        raise RuntimeError(f"{CONTROL_MODEL.name} is not installed. Install it from the Models screen.")
    component = Weights.get_controlnet_component()
    net = ZImageControlNet.from_transformer(
        ZImageControlNet(ZImageControlNetConfig.defaults_union_2_1()), zimage.transformer
    )
    net.set_float32(False)
    WeightApplier.apply_and_quantize_single(
        weights=WeightLoader.load_single_local(component=component, root_path=file.parent),
        model=net,
        component=component,
        quantize_arg=bits,
        quantization_predicate=Weights.quantization_predicate,
    )
    zimage.controlnet = net


def generate(zimage, picture: Image.Image, strength: float, **kw):
    """One image that follows the control picture (from guide()). mflux's loop only reads what ZImage and its
    ControlNet class share (tokenizers, text encoder, transformer, VAE, callbacks), so it runs on the loaded ZImage."""
    from mflux.models.z_image.variants.controlnet import ControlSpec, ZImageTurboControlnet

    # a type mflux has no preprocessor for: the picture is used as it is
    return ZImageTurboControlnet.generate_image(
        zimage, controls=[ControlSpec(type="ready", image_path=picture)], controlnet_strength=strength, **kw
    )
