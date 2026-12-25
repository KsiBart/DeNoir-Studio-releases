"""Where the faces are in a picture, from macOS's own detector (Core Image; its bindings come with pywebview), and the
picture brought close to them. No model to install, on the CPU, well under a second. A long video uses it to show later
clips the first picture's faces and nothing else of it (ltx_video.ContinuePipeline)."""

import io

from PIL import Image

from ..crashlog import log


def boxes(image) -> list[tuple[float, float, float, float]]:
    """(x, y, width, height) of every face in a PIL image, as shares of its size from the top left; [] when there is
    none or the detector is not there. It never raises: a face only helps the likeness."""
    try:
        import objc
        import Quartz
        from Foundation import NSData

        buf = io.BytesIO()
        image.convert("RGB").save(buf, "PNG")
        with objc.autorelease_pool():  # an engine thread has no pool of its own
            picture = Quartz.CIImage.imageWithData_(NSData.dataWithBytes_length_(buf.getvalue(), buf.tell()))
            finder = Quartz.CIDetector.detectorOfType_context_options_(Quartz.CIDetectorTypeFace, None, {Quartz.CIDetectorAccuracy: Quartz.CIDetectorAccuracyHigh})
            found = [f.bounds() for f in finder.featuresInImage_(picture)]
            w, h = image.size
            return [(b.origin.x / w, 1 - (b.origin.y + b.size.height) / h, b.size.width / w, b.size.height / h) for b in found]  # its y runs up
    except Exception:  # noqa: BLE001
        log.warning("no face detection", exc_info=True)
        return []


def close_up(image, found: list, height=0.45, most=3.0):
    """(image, boxes) of the same size, brought close enough that the biggest face fills `height` of it, at most `most`
    times closer and never so close that another face is cut off. A face a few latent cells big says too little about
    who it is: a woman whose face covered 6 of the draft's 96 cells came back as someone else (docs/LONG_VIDEO.md)."""
    left, top = min(x for x, *_ in found), min(y for _, y, *_ in found)
    right, bottom = max(x + w for x, _, w, _ in found), max(y + h for _, y, _, h in found)
    scale = max(1.0, min(height / max(h for *_, h in found), most, 0.8 / (right - left), 0.8 / (bottom - top)))
    side = 1 / scale  # of the part that is kept, as a share of the picture
    x0, y0 = (min(max((a + b) / 2 - side / 2, 0), 1 - side) for a, b in ((left, right), (top, bottom)))
    w, h = image.size
    part = image.crop((round(x0 * w), round(y0 * h), round((x0 + side) * w), round((y0 + side) * h)))
    return part.resize((w, h), Image.LANCZOS), [((x - x0) * scale, (y - y0) * scale, bw * scale, bh * scale) for x, y, bw, bh in found]
