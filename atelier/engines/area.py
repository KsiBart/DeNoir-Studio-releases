"""Edit area: change or erase only the part of a picture the user marked. The geometry (which part the model sees, which
latent tiles it may paint) and the composite that keeps every other pixel. Pure Pillow/numpy, no model, so the server
and the tests can use it; engines/mlx_image.py runs the model in between.

The model never sees the whole picture: it gets the marked area with some surroundings, scaled to about 1 MP, so a small
area in a large photo is painted with full detail. Its picture goes back over the original through a soft edge.
"""

from dataclasses import dataclass

GROW = 0.03  # the marked area grows by this share of its longer side: a tight outline would keep a rim of the old object
GROW_PX = (6, 48)  # ... within these pixels of the original
CONTEXT = 1.8  # the model sees the marked area with its surroundings: this many times its width and height ...
LEAST = 384  # ... but at least this many pixels a side
WORK = 1024 * 1024  # pixels the model works at
TILE = 16  # latent patch of Qwen-Image and FLUX.2 klein, in pixels
STEP = 32  # working sizes: Qwen-Image takes multiples of 32 only
SAME = 4.0  # mean colour change (0-255) inside the area below which a try counts as "nothing happened"
MARK = (255, 0, 255)
EDGE = 0.015  # an area that ends this close to the picture's edge (share of its shorter side) was meant to reach it
PARTS = 6  # separate areas edited one by one; more than that are edited together

KEEP = "Keep everything else unchanged."
ERASE = "Remove the main object in the middle of the picture and show the background behind it. " + KEEP
# the second try, when the first changed nothing: a copy of the picture with the area painted over says where
POINT = "Edit the first picture only inside the area marked magenta in the second picture: {what}. Blend it into the scene with the same light and perspective. No magenta in the result."


@dataclass(frozen=True)
class Plan:
    box: tuple[int, int, int, int]  # the part of the original the model sees
    size: tuple[int, int]  # its working size
    picture: object  # that part at the working size (RGB)
    mask: object  # white where the model paints, at the working size (L)
    alpha: object  # how much of the painted picture shows, over `box` at the original's size (L)


def marked(mask, size: tuple[int, int]):
    """The mask as black and white at the picture's size: white is the area, or what is painted at all in a PNG with
    see-through parts. A canvas saves an opaque alpha channel with every PNG: that one says nothing."""
    from PIL import Image

    clear = mask.mode in ("RGBA", "LA") and mask.getchannel("A").getextrema()[0] < 128
    grey = mask.getchannel("A") if clear else mask.convert("L")
    return grey.resize(size, Image.Resampling.BILINEAR).point(lambda v: 255 if v >= 128 else 0)


def split(mask, size: tuple[int, int]) -> list:
    """The separate marked areas as masks of the picture's size, top left first: each is edited on its own, or "remove
    this" over two objects would aim at whatever stands between them. ValueError when nothing is marked."""
    import numpy as np
    from PIL import Image, ImageDraw

    a = np.array(marked(mask, size))
    e = max(2, round(EDGE * min(size)))
    for v in (a, a.T):  # the rows, then the columns (a view: writing it writes the mask)
        if len(v) > 4 * e:
            v[:e], v[-e:] = np.maximum(v[:e], v[e]), np.maximum(v[-e:], v[-e - 1])  # a mark in the strip itself stays
    whole = Image.fromarray(a)
    if not whole.getbbox():
        raise ValueError("Mark an area first")
    k = min(1.0, 320 / max(size))  # found on a small copy, a little grown: strokes that almost touch are one area
    small = _grow(whole.resize((max(1, round(size[0] * k)), max(1, round(size[1] * k))), Image.Resampling.BOX).point(lambda v: 255 if v else 0), 4)
    out = []
    while box := (left := small.point(lambda v: 255 if v == 255 else 0)).getbbox():
        if len(out) == PARTS:
            return [whole]
        x = next(x for x in range(box[0], box[2]) if left.getpixel((x, box[1])))
        ImageDraw.floodfill(small, (x, box[1]), 128)
        part = np.asarray(small.point(lambda v: 255 if v == 128 else 0).resize(size, Image.Resampling.NEAREST))
        out.append(Image.fromarray(np.minimum(a, part)))
        small = small.point(lambda v: 0 if v == 128 else v)
    return [m for m in out if m.getbbox()] or [whole]


def _grow(mask, px: float):
    """The white area `px` pixels larger. A blur and a low threshold: the same on any size, where a maximum filter of
    a 4K picture takes seconds."""
    from PIL import ImageFilter

    return mask.filter(ImageFilter.GaussianBlur(px / 1.67)).point(lambda v: 255 if v >= 12 else 0)


def _span(lo: int, hi: int, side: float, limit: int) -> tuple[int, int]:
    """`side` pixels around lo..hi, moved to stay inside 0..limit."""
    side = min(limit, round(side))
    start = min(max(0, round((lo + hi - side) / 2)), limit - side)
    return start, start + side


def plan(src, area) -> Plan:
    """What the model gets for this picture (RGB) and one marked area (split)."""
    from PIL import Image, ImageFilter

    l, t, r, b = area.getbbox()
    w, h = r - l, b - t
    grow = min(max(GROW * max(w, h), GROW_PX[0]), GROW_PX[1])
    least = max(LEAST, 1.4 * max(w, h))  # never a thin strip: the model needs to see what the area belongs to
    x = _span(l, r, max(CONTEXT * w, least), src.width)
    y = _span(t, b, max(CONTEXT * h, least), src.height)
    box = (x[0], y[0], x[1], y[1])
    cut = area.crop(box)
    k = (WORK / (cut.width * cut.height)) ** 0.5
    size = tuple(max(256, int(v * k) // STEP * STEP) for v in cut.size)  # never above WORK: klein shrinks a larger reference
    alpha = _grow(cut, grow / 2).filter(ImageFilter.GaussianBlur(grow / 4))
    paint = _grow(cut, grow).resize(size, Image.Resampling.BILINEAR).point(lambda v: 255 if v else 0)
    return Plan(box, size, src.crop(box).resize(size, Image.Resampling.LANCZOS), paint, alpha)


def tiles(mask):
    """The latent tiles the model paints (1) or keeps (0), row by row: every tile the mask touches."""
    import numpy as np

    a = np.asarray(mask)
    h, w = a.shape[0] // TILE, a.shape[1] // TILE
    return (a.reshape(h, TILE, w, TILE).max(axis=(1, 3)) > 0).astype(np.float32)


def pointed(p: Plan):
    """The picture with the area painted over, to show the model where it is."""
    out = p.picture.copy()
    out.paste(MARK, (0, 0), p.mask)
    return out


def instruction(prompt: str = "", remove: bool = False, point: bool = False) -> str:
    """What the model is asked: the change, or the removal of what the area shows (`prompt` then names it, if given)."""
    prompt = (prompt or "").strip().rstrip(".")
    if remove or not prompt:
        prompt = f"remove {prompt or 'what is there'} and show the background behind it" if point or prompt else ""
    if point:
        return POINT.format(what=prompt)
    return f"{prompt[0].upper()}{prompt[1:]}. {KEEP}" if prompt else ERASE


def composite(src, painted, p: Plan):
    """The original with the painted picture inside the marked area: every pixel past its soft edge is the original's."""
    from PIL import Image

    w, h = p.box[2] - p.box[0], p.box[3] - p.box[1]
    out = src.copy()
    out.paste(painted.convert("RGB").resize((w, h), Image.Resampling.LANCZOS), p.box[:2], p.alpha)
    return out


def changed(p: Plan, painted) -> bool:
    """Whether the model did anything inside the area (compared at the working size)."""
    import numpy as np

    inside = np.asarray(p.mask) > 0
    a, b = (np.asarray(im.convert("RGB").resize(p.size), np.float32) for im in (p.picture, painted))
    return float(np.abs(a - b).mean(axis=2)[inside].mean()) >= SAME
