"""Edit area's Object tool: one click on a picture marks the whole thing under it. SAM 2.1 tiny (Apache 2.0) through
transformers, on the CPU: about 0.3 s a click, and it never waits for or slows the GPU's job. Runs no queue jobs:
server.select_object calls find() on this engine's own thread."""

from pathlib import Path

from huggingface_hub import try_to_load_from_cache

from ..models import installed_revision

SURE = 0.6  # the model scores its three outlines (part, thing, group); under this it does not know which was meant
MOST = 0.4  # then the largest one is taken, up to this share of the picture: the plant, not the leaf
WIDER = 1.15  # an outline counts as larger, not as the same thing drawn a little differently, from this many times the size


def best(shares, scores) -> int:
    """Which of the outlines a click means, from their shares of the picture and the model's scores."""
    top = max(range(len(scores)), key=lambda i: scores[i])
    if scores[top] >= SURE:
        return top
    return max((i for i in range(len(shares)) if shares[i] <= MOST), key=lambda i: shares[i], default=top)



def widened(shares, scores, wider: int) -> int:
    """The outline a click means, or with `wider` the next larger ones the model has for it: the seat, then the armchair."""
    start = best(shares, scores)
    order = [start] + sorted((i for i in range(len(shares)) if WIDER * shares[start] < shares[i] < 0.95), key=lambda i: shares[i])
    return order[min(wider, len(order) - 1)]


class Engine:
    def __init__(self):
        self._net = self._reader = self._seen = None  # _seen: (picture, its features): the next click on it is instant

    def _load(self, model):
        from transformers import Sam2Model, Sam2Processor

        weights = try_to_load_from_cache(model.repo, "model.safetensors", revision=installed_revision(model))
        if not isinstance(weights, str):
            raise RuntimeError(f"{model.name} is not installed. Install it from the Models screen.")
        folder = str(Path(weights).parent)
        self._net, self._reader = Sam2Model.from_pretrained(folder, local_files_only=True).eval(), Sam2Processor.from_pretrained(folder, local_files_only=True)

    def find(self, model, src: Path, x: float, y: float, wider: int = 0):
        """The thing at x, y (shares of the picture's width and height) as a mask (L, 255 = the thing) of its size.
        `wider`: 1 or 2 for the larger thing it belongs to."""
        import numpy as np
        import torch
        from PIL import Image, ImageOps

        if self._net is None:
            self._load(model)
        with torch.inference_mode():
            if not self._seen or self._seen[0] != src:
                with Image.open(src) as f:
                    im = ImageOps.exif_transpose(f).convert("RGB")
                read = self._reader(images=im, return_tensors="pt")
                self._seen = (src, im.size, read["original_sizes"], self._net.get_image_embeddings(read["pixel_values"]))
            _, (w, h), sizes, features = self._seen
            point = self._reader(input_points=[[[[min(x, 1) * (w - 1), min(y, 1) * (h - 1)]]]], input_labels=[[[1]]], original_sizes=sizes, return_tensors="pt")
            out = self._net(input_points=point["input_points"], input_labels=point["input_labels"], image_embeddings=features)
        masks = self._reader.post_process_masks(out.pred_masks, sizes)[0][0].numpy()
        i = widened([float(m.mean()) for m in masks], out.iou_scores[0, 0].tolist(), wider)
        return Image.fromarray(masks[i].astype(np.uint8) * 255)

    def run(self, job, model, progress):
        raise RuntimeError(f"{model.name} runs no jobs")

    def unload(self):
        self._net = self._reader = self._seen = None
