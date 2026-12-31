"""The LoRA library: `.safetensors` files the owner puts in <data>/loras (config.LORAS), offered on the Image screen.

An image job names up to MAX of them in `params.loras: [{"name", "scale"}]`. A name is only ever a file name inside
that folder, taken from this module's own listing: never a path from the client. The image engine hands the files to
mflux (`lora_paths` / `lora_scales`), which bakes them into the model's weights at load, so a job with other LoRAs or
strengths reloads the model (engines/mlx_image.py).

Which base model a file fits is read from the file itself, without loading it: the safetensors header holds the
trainer's metadata (kohya's ss_base_model_version, modelspec.architecture, base_model) and every tensor's name and
shape. `fits` is the list of image models it can run on, or None when the file does not say (then it is offered for
every model with the `lora` feature and mflux decides at load). The same header gives the trigger words (`triggers`),
the phrase the LoRA was trained on: most LoRAs do little without it in the prompt. No mlx, mflux or safetensors import here.
"""

import json
import math
import re
import struct
import threading
from pathlib import Path

from . import config
from .engines import image_models
from .models import BY_ID

DIR = config.LORAS
MAX = 3  # LoRAs in one job
SCALE = (-2.0, 2.0)  # a negative strength pushes away from what the LoRA learned (slider LoRAs)
HEADER_MAX = 64 * 2**20  # a LoRA's header is a few hundred KB; more than this is not a header
GB = 2**30
# what baking adds at the load's peak, beside the files themselves. Measured 2026-12-20 on an M5 Ultra (process
# footprint, bf16): FLUX.2 klein 4B 16.8 GB without and 18.8-19.1 GB with a 0.09 GB rank-16 LoRA (+2.0 to 2.3);
# Qwen-Image 2.1 Turbo 37.5 GB without and 39.1-40.0 GB with a 0.05 GB rank-8 one (+1.6 to 2.5); Z-Image Turbo no
# higher with a 0.16 GB one (its peak is the float32 read, before the bake)
BAKE_GB = 2.5

# family -> the name shown for it; image_models.Pipe.lora says which models take a family
FAMILIES = {"qwen21": "Qwen-Image 2.1", "flux2-klein-4b": "FLUX.2 klein 4B", "z-image": "Z-Image"}

_cache: dict[tuple, dict] = {}  # (name, mtime_ns, size) -> entry: a header is read once per file version
_lock = threading.Lock()  # listing() runs in request threads and in the job worker: one at a time over the cache


class Incomplete(ValueError):
    """The header promises more bytes than the file has: a copy or download still under way."""


def header(path: Path) -> tuple[dict, dict]:
    """(metadata, tensors) of a safetensors file: 8 bytes of little-endian length, then that much JSON. tensors maps
    each name to its shape. ValueError when the file is not safetensors, Incomplete when its tensors' bytes are not
    all there yet (the largest data_offsets end, after the 8 bytes and the header, is past the end of the file)."""
    with open(path, "rb") as f:
        head = f.read(8)
        if len(head) < 8 or not 2 <= (n := struct.unpack("<Q", head)[0]) <= HEADER_MAX:
            raise ValueError("not a safetensors file")
        raw = f.read(n)
        size = f.seek(0, 2)
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        raise ValueError("not a safetensors file") from None
    if len(raw) < n or not isinstance(data, dict):
        raise ValueError("not a safetensors file")
    meta = data.pop("__metadata__", None)
    tensors = {k: v.get("shape") for k, v in data.items() if isinstance(v, dict)}
    ends = [o[1] for v in data.values() if isinstance(v, dict) and isinstance(o := v.get("data_offsets"), list) and len(o) == 2
            and isinstance(o[1], int) and not isinstance(o[1], bool)]
    if ends and 8 + n + max(ends) > size:
        raise Incomplete("the file is shorter than its header says")
    return (meta if isinstance(meta, dict) else {}), tensors


_META_KEYS = ("modelspec.architecture", "ss_base_model_version", "base_model", "ss_sd_model_name", "model")  # "model": mflux's own trainer


def _index(keys, block: str) -> int:
    """The highest block number a file's tensors name for `block` (double_blocks.4. or double_blocks_4_), -1 if none."""
    # at most 4 digits: int() refuses a number of more than 4300 digits (ValueError), and no model has 10000 blocks
    found = [int(m.group(1)) for k in keys for m in re.finditer(rf"(?<!single_)(?:^|[._]){block}[._](\d{{1,4}})[._]", k)]
    return max(found, default=-1)


def _width(tensors: dict) -> int | None:
    """The model width a LoRA was trained for: the input size of one of its down matrices on a query / key / value
    projection (other layers of a block take wider inputs: FLUX.2's single-block to_out reads 4x the width)."""
    for name, shape in tensors.items():
        if ("lora_A" in name or "lora_down" in name) and re.search(r"(to_[qkv]|qkv|[qkv]_proj)(?![a-z])", name) and isinstance(shape, list) and len(shape) == 2:
            return shape[1]
    return None


def _said(text: str) -> tuple[str | None, str | None] | None:
    """What the trainer's metadata says the base model is (text: its values, lowercase letters and digits only), None
    when it names none of the models known here."""
    if "zimage" in text:
        return "z-image", FAMILIES["z-image"]
    if "klein9b" in text or "flux1" in text:
        return None, "FLUX.2 klein 9B" if "klein9b" in text else "FLUX.1"
    if "klein" in text:  # klein 4B and klein base 4B share their layers
        return "flux2-klein-4b", FAMILIES["flux2-klein-4b"]
    if "qwenimage21" in text:
        return "qwen21", FAMILIES["qwen21"]
    return None


def base(meta: dict, tensors: dict) -> tuple[str | None, str | None]:
    """(family, name) of the base model a LoRA was made for. family: a key of FAMILIES, or None with a name when it
    is for a model this app does not run, or (None, None) when the file does not say (mflux then decides at load).
    The trainer's metadata decides first; without it the tensor names and widths do, where they are unmistakable."""
    keys = list(tensors)
    text = re.sub(r"[^a-z0-9]+", "", " ".join(str(meta.get(k, "")) for k in _META_KEYS).lower())
    if said := _said(text):
        return said
    if any("noise_refiner" in k or "context_refiner" in k or re.search(r"(?:^|[._])layers[._]\d+[._](attention|adaLN|feed_forward)", k) for k in keys):
        return "z-image", FAMILIES["z-image"]
    if any(s in k for k in keys for s in ("double_blocks", "single_blocks", "single_transformer_blocks")):
        # FLUX.2 klein 4B: 5 double and 20 single blocks, 3072 wide (klein 9B: 8 / 24, 4096; FLUX.2 dev: 8 / 48, 6144;
        # FLUX.1: 19 / 38, 3072)
        double, single = _index(keys, "double_blocks"), max(_index(keys, "single_blocks"), _index(keys, "single_transformer_blocks"))
        if double < 5 and single < 20 and _width(tensors) in (None, 3072):
            return "flux2-klein-4b", FAMILIES["flux2-klein-4b"]
        return None, "another FLUX model"
    if any("transformer_blocks" in k for k in keys):
        # only the first Qwen-Image has a text stream of its own in a block. add_q_proj is not a sign of it: FLUX.2's
        # double blocks in diffusers names have it too (a klein LoRA trained on double blocks only, 3072 wide like the
        # first Qwen-Image), so such a file without metadata is unknown
        if any(s in k for k in keys for s in ("txt_mlp", "img_mlp.net", "img_mlp_net")):
            return None, "Qwen-Image (before 2.1)"  # 2.1's blocks have one stream: img_mlp.proj / gate_layer / out
        if any("img_mlp" in k for k in keys) or (_width(tensors) == 4096 and _index(keys, "transformer_blocks") < 32 and not any("add_q_proj" in k for k in keys)):
            return "qwen21", FAMILIES["qwen21"]
    return None, None


# the trigger words, as trainers write them: ai-toolkit's trigger_word, modelspec.trigger_phrase, diffusers'
# instance_prompt and the like. A key's value may be one phrase, a JSON list, or (a plural key) a comma-separated list
TRIGGER_KEYS = ("modelspec.trigger_phrase", "trigger_phrase", "trigger_word", "trigger_words", "trigger", "triggers",
                "instance_prompt", "ss_trigger_word", "ss_trigger_words", "activation_text", "activation_words")
TRIGGERS_MAX, TRIGGER_CHARS = 3, 80
_JSON_MAX = 2**20  # a JSON value longer than this (a dataset's whole caption list) is not searched


def _phrases(value, plural: bool) -> list[str]:
    if isinstance(value, list):
        return [v for v in value if isinstance(v, str)]
    if not isinstance(value, str):
        return []
    if value[:1] == "[" and len(value) < _JSON_MAX:
        try:
            return _phrases(json.loads(value), plural)
        except (ValueError, RecursionError):
            pass
    return value.split(",") if plural else [value]


def _named(meta: dict, depth: int = 0) -> list[str]:
    """Phrases under a trigger key, also inside a JSON value (ai-toolkit keeps its config in one: training_info,
    ss_training_config...), searched a few levels deep."""
    out = []
    for k, v in meta.items():
        key = str(k).lower()
        if key in TRIGGER_KEYS:
            out += _phrases(v, key.endswith("s"))
        elif depth < 4:
            if isinstance(v, str) and v[:1] == "{" and len(v) < _JSON_MAX:
                try:
                    v = json.loads(v)
                except (ValueError, RecursionError):
                    continue
            if isinstance(v, dict):
                out += _named(v, depth + 1)
            elif isinstance(v, list):
                out += [p for d in v[:20] if isinstance(d, dict) for p in _named(d, depth + 1)]
    return out


def _tagged(meta: dict) -> list[str]:
    """The trigger in kohya's ss_tag_frequency ({dataset folder: {tag: images captioned with it}}), only where it is
    clear: a tag in every one of a folder's images (their count from ss_dataset_dirs), and when several are, only those
    the folder's own name holds (kohya names it "<repeats>_<trigger> <class>"), else none: a booru tag such as "1girl"
    in every caption is no trigger; or a folder whose captions hold one tag and nothing else (ai-toolkit writes its
    trigger so). Never a guess from tags of a few images."""
    raw, dirs = meta.get("ss_tag_frequency"), meta.get("ss_dataset_dirs")
    try:
        freq = json.loads(raw) if isinstance(raw, str) and len(raw) < 8 * _JSON_MAX else raw
        dirs = json.loads(dirs) if isinstance(dirs, str) and len(dirs) < _JSON_MAX else dirs
    except (ValueError, RecursionError):
        return []
    if not isinstance(freq, dict):
        return []
    dirs = dirs if isinstance(dirs, dict) else {}
    out = []
    for folder, tags in freq.items():
        if not isinstance(tags, dict):
            continue
        counts = {t: c for t, c in tags.items() if isinstance(t, str) and isinstance(c, int) and not isinstance(c, bool) and c > 0}
        info = dirs.get(folder)
        n = info.get("img_count") if isinstance(info, dict) else None
        if isinstance(n, int) and not isinstance(n, bool) and n > 0:
            every = [t for t, c in counts.items() if c >= n]
            if len(every) > 1:
                name = str(folder).split("_", 1)[-1].lower()
                every = [t for t in every if t.lower() in name]
            out += every
        elif len(counts) == 1 and len(tags) == 1:
            out += list(counts)
    return out


def triggers(meta: dict) -> list[str]:
    """The trigger words a LoRA's metadata names (up to TRIGGERS_MAX, each at most TRIGGER_CHARS long, trimmed, each
    once whatever its case): the trainer's own keys first, then kohya's tag counts where clear. [] when none."""
    out, seen = [], set()
    for p in _named(meta) + _tagged(meta):
        p = " ".join(p.split()).strip(" ,")
        if p and len(p) <= TRIGGER_CHARS and p.lower() not in seen:
            seen.add(p.lower())
            out.append(p)
        if len(out) == TRIGGERS_MAX:
            break
    return out


def models_for(family: str | None) -> list[str]:
    """The image models (ids) a family's LoRAs run on: the rows of image_models.PIPES with that family."""
    return [mid for mid, p in image_models.PIPES.items() if family and p.lora == family and "lora" in BY_ID[mid].features]


def _entry(path: Path, stat) -> dict:
    e = {"name": path.name, "label": path.stem, "size": stat.st_size}
    try:  # whatever a file's header holds, it is that file's error, never the list's
        meta, tensors = header(path)
        family, name = base(meta, tensors)
    except Incomplete:
        return e | {"error": "This file is incomplete (still copying?)", "base": None, "fits": [], "triggers": []}
    except (OSError, ValueError, TypeError, AttributeError, OverflowError, RecursionError):
        return e | {"error": "Not a LoRA file this app can read", "base": None, "fits": [], "triggers": []}
    try:  # odd metadata costs the trigger words, never the file
        said = triggers(meta)
    except (ValueError, TypeError, AttributeError, OverflowError, RecursionError):
        said = []
    return e | {"base": name, "fits": models_for(family) if family or name else None, "triggers": said}


def listing() -> list[dict]:
    """Every .safetensors file in the LoRA folder (not its subfolders), by name: {name, label, size, base, fits,
    triggers} and `error` for a file that cannot be read. fits: the image model ids it runs on, None when the file does
    not say. triggers: the trigger words its metadata names, [] when none."""
    out, seen = [], set()
    try:
        files = sorted((p for p in DIR.iterdir() if p.suffix.lower() == ".safetensors" and not p.name.startswith(".")), key=lambda p: p.name.lower())
    except OSError:  # the folder is gone (drive unplugged): an empty library, not an error
        return []
    with _lock:
        for path in files:
            try:
                stat = path.stat()
                if not path.is_file():
                    continue
            except OSError:  # a broken link, or removed since the folder was read
                continue
            key = (path.name, stat.st_mtime_ns, stat.st_size)
            seen.add(key)
            if key not in _cache:
                _cache[key] = _entry(path, stat)
            out.append(dict(_cache[key]) | {"triggers": list(_cache[key].get("triggers", []))})
        for key in set(_cache) - seen:
            del _cache[key]
    return out


_SHAPE = f"LoRAs: up to {MAX} of {{name, scale}}: name a file in the LoRA folder, each once, scale a number from {SCALE[0]:g} to {SCALE[1]:g}"


def check(model, kind: str, params: dict) -> None:
    """Refuse (ValueError, the routes answer 400) what params.loras may not be, and leave it normalized:
    [{"name", "scale"}] with scale a float (1 when not given), or no key at all for an empty list. The feature itself
    (a model without `lora`) is models.unsupported's to refuse, before this. Every message starts with a capital:
    the screens show a refusal that starts in lowercase as "Something went wrong" (kit.friendlyError)."""
    asked = params.get("loras")
    if asked is None:
        return
    if kind != "image" or params.get("avatar") is not None or params.get("avatars") is not None:
        raise ValueError("LoRAs are for image jobs, without avatars")
    if not isinstance(asked, list) or len(asked) > MAX or not all(isinstance(a, dict) and set(a) <= {"name", "scale"} and isinstance(a.get("name"), str) for a in asked):
        raise ValueError(_SHAPE)
    library, out = {e["name"]: e for e in listing()}, []
    # only what the listing shows: no path, no other folder. Every missing file is named, so one fix serves
    if missing := list(dict.fromkeys(f"{a['name'][:80]!r}" for a in asked if a["name"] not in library)):
        named = missing[0] if len(missing) == 1 else f"{', '.join(missing[:-1])} and {missing[-1]}"
        raise ValueError(f"The LoRA{'s' if len(missing) > 1 else ''} {named} {'are' if len(missing) > 1 else 'is'} not in the LoRA folder")
    for a in asked:
        scale = a.get("scale", 1)
        # the range test refuses NaN and infinity too (math.isfinite raises on an int too big for a float)
        if isinstance(scale, bool) or not isinstance(scale, (int, float)) or not SCALE[0] <= scale <= SCALE[1] or a["name"] in {o["name"] for o in out}:
            raise ValueError(_SHAPE)
        e = library[a["name"]]
        if e.get("error"):
            raise ValueError(f"The LoRA {e['name']} is not a file this app can read")
        if e["fits"] is not None and model.id not in e["fits"]:
            raise ValueError(f"The LoRA {e['name']} is made for {e['base']}, not for {model.name}")
        out.append({"name": e["name"], "scale": round(float(scale), 3)})
    if not out:
        params.pop("loras")
        return
    params["loras"] = out
    if why := low_memory_refusal(model, params):
        raise ValueError(why)


def low_memory_refusal(model, params: dict) -> str | None:
    """Qwen-Image 2.1's low-memory plans quantize or stream the transformer block by block so it is never whole in
    memory (docs/LOW_MEMORY.md); mflux bakes a LoRA into the whole transformer at load, which would take the full
    model's memory, and a streamed block is read from the file as stored, without the LoRA. So there a LoRA is refused
    with the reason. FLUX.2 klein's plans are mflux's own 8-/4-bit load, which takes LoRAs."""
    from .engines import memory

    if not params.get("loras") or not image_models.pipe(model.id).qwen:
        return None
    edit = params.get("edit_image") or params.get("extend") or params.get("area")
    try:
        mp = 0 if edit else float(params.get("width", 1024)) * float(params.get("height", 1024)) / 1e6
    except (TypeError, ValueError):
        mp = 0
    if not memory.low_plan(model, mp, lora_gb=size_gb(params) or BAKE_GB):  # as the engine picks its plan
        return None
    return (f"LoRAs need {model.name} whole in memory ({model.peak_gb:g} GB): "
            "this Mac runs it in low-memory mode, which can't take a LoRA")


def files(params: dict) -> list[tuple[Path, float]]:
    """(path, scale) of a job's LoRAs for the engine: each name looked up in the listing again (a file removed since
    the job was queued fails the job with its name)."""
    library, out = {e["name"] for e in listing() if not e.get("error")}, []
    for a in params.get("loras") or []:
        if not isinstance(a, dict) or a.get("name") not in library:
            raise ValueError(f"The LoRA {str((a or {}).get('name') if isinstance(a, dict) else a)[:80]} is no longer in the LoRA folder")
        out.append((DIR / a["name"], float(a.get("scale", 1))))
    return out


def size_gb(params: dict) -> float:
    """GB a job's LoRAs add to the model's peak while it loads (the memory guard counts them, memory.need): each file
    is read whole, and baking them in works on the transformer's weights (BAKE_GB). Nothing stays once baked.
    0 for a job without LoRAs or when its files are gone."""
    names = {a.get("name") for a in params.get("loras") or [] if isinstance(a, dict)}
    sizes = [e["size"] for e in listing() if e["name"] in names] if names else []
    return sum(sizes) / GB + BAKE_GB if sizes else 0.0
