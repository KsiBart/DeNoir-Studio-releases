# Models research: what to add next

Decision document, 2026-12-20. Which open image and video models DeNoir Studio should add after Qwen-Image 2.1 (+ Turbo),
LTX-2.5, SeedVR2 7B, BiRefNet and FaceFusion. Nothing was downloaded or run on the GPU for this: every number is
from the model's Hugging Face page, its licence, the publisher's repo, or the installed packages.

**How it was checked**

- **Pinned libraries:** `pyproject.toml` / `uv.lock` pin `mflux==0.25.0` (since 2026-12-31; 0.24.0 when this was written), `diffusers==0.43.0`, `mlx` 0.32.5,
  `torch` 2.15.0, `transformers` 5.24.1. The model classes below were listed from the installed packages in the main
  checkout's `.venv` (same lock): `mflux.models.common.config.model_config.AVAILABLE_MODELS`, the `variants/` folders
  of `mflux/models/*`, and the classes `diffusers/__init__.py` exports.
- **Dates, licence tags, gating and weight sizes:** `HfApi().model_info(repo, files_metadata=True)`. "Repo weights" is
  the sum of `.safetensors`/`.bin`/`.gguf` files in the repo; many repos hold duplicates or several precisions, so the
  app's download (`models.plan_files`) is often smaller. "Memory" is an estimate from parameter counts at bf16 unless
  a source is given; the app's real `peak_gb` must be measured as usual (STATUS.md lessons 1-2).
- **Newest library versions:** mflux 0.25.0 (released 18 Dec 2026, [releases](https://github.com/filipstrand/mflux/releases));
  diffusers 0.43.0 is the newest release ([releases](https://github.com/huggingface/diffusers/releases)), so the app is current there.
- **Unverified** marks a claim not read from a primary source.

## The one finding that shapes everything

`engines/mlx_image.py` is wired to Qwen-Image 2.1 only: it imports `QwenImage21` / `QwenImage21Edit`, keeps a
`CONFIGS` dict with the two Qwen 2.1 configs, `_snap` and the preview fit (`qwen_preview.npz`) are Qwen's, and the
low-memory plans stream Qwen's text encoder and transformer by name. **So no other model can be added as a plain
`Model(...)` entry today, even though the pinned mflux already runs ~25 more image models.** The cheapest big win is
a one-time change: a small class table in `mlx_image.py` (model id → mflux class, edit class, `ModelConfig` factory,
`supports_guidance`, grid), with the low-memory plans and the live preview kept Qwen-only at first (other models
get `low_plans=()` and no latent preview until measured). After that, each model below marked *Entry* is a
`Model(...)` line plus one GPU run to fill `peak_gb` / `seconds`. Estimated 5-7 h including tests with the fake
engine and one hand-run per model.

## Image models

Licence column: **OK** = Apache-2.0 / MIT, commercial use allowed. **Small-business** = commercial allowed under a
revenue threshold. **NC** = non-commercial: skipped for shipped features (BACKLOG #2 rule).

| Model | Released | Licence | Repo weights | Memory (est.) | Pinned mflux 0.24.0 | In the app | Confidence |
|---|---|---|---|---|---|---|---|
| **FLUX.2 klein 4B** (+ base 4B), BFL | 2026-01-14 | Apache-2.0, OK | 23.7 GB | ~16 GB bf16 (4B transformer + Qwen3 text encoder, unverified split); 16 GB Macs with 8-bit | `Flux2Klein`, `Flux2KleinEdit`; `ModelConfig.flux2_klein_4b()` / `flux2_klein_base_4b()`; LoRA yes | Entry after dispatch | High ([card](https://huggingface.co/black-forest-labs/FLUX.2-klein-4B)) |
| FLUX.2 klein 9B / base 9B / 9b-kv | 2026-01 / 03 | FLUX Non-Commercial, **NC** | 52.9 GB | ~30 GB | `flux2_klein_9b()`, `flux2_klein_9b_kv()` | skip | High |
| FLUX.2 dev (32B) | 2025-11-22 | FLUX Non-Commercial, **NC** | 177.6 GB | 64+ GB | **not in mflux** (diffusers `Flux2Pipeline` only) | skip | High |
| **FLUX.3 Image Klein** (+ base), BFL | 2026-10-13 | FLUX Kommunity v1.0, **Small-business**: commercial output for < US$5M revenue; no commercial fine-tune or redistribution ([licence](https://huggingface.co/black-forest-labs/flux-3-image-klein/blob/main/LICENSE.md)) | 43.3 GB | 31 GB peak bf16 at 1024² on a B200 per the card (26 GB fp8); ~32 GB Macs at bf16, 24 GB with 8-bit (unverified) | `Flux3Klein`, `Flux3KleinEdit` (`image_paths`: up to 10 references), `ModelConfig.flux3_image_klein()` / `flux3_image_klein_base()`; LoRA yes | Entry after dispatch; multi-reference edit needs UI | High ([card](https://huggingface.co/black-forest-labs/flux-3-image-klein)) |
| **Z-Image Turbo**, Tongyi-MAI | 2025-11-25 | Apache-2.0, OK | 32.8 GB (repo; 6B model) | ~16-20 GB bf16 (unverified) | `ZImage` with `ModelConfig.z_image_turbo()`; 8 steps, no CFG; LoRA yes | Entry after dispatch | High |
| **Z-Image** (base) | 2026-01-23 | Apache-2.0, OK | 20.5 GB | same | `ModelConfig.z_image()`, 28-50 steps, CFG 3-5, negative prompt | Entry after dispatch | High ([card](https://huggingface.co/Tongyi-MAI/Z-Image)) |
| Z-Image Edit | - | - | - | - | not published on Tongyi-MAI's HF account as of today (diffusers has `ZImageOmniPipeline`, mflux no edit class) | wait | Medium |
| Z-Image Turbo ControlNet Union 2.1, alibaba-pai | 2025-12-11 | Apache-2.0, OK | 53 GB repo (several files; one is needed, unverified size) | + a few GB | `ZImageTurboControlnet`, `ModelConfig.z_image_turbo_controlnet_union_2_1()`; control types in `z_image/variants/controlnet/control_types.py` | **built 2026-12-24** (`engines/control.py`, the `2601-8steps` file, 6.7 GB; 2602 spoils depth, STATUS.md) | High |
| **Qwen-Image-2512** / **Qwen-Image-Edit-2511** | 2025-12-30 / 12-17 | Apache-2.0, OK | 57.7 GB each (20B) | ~55-60 GB bf16, ~30 GB 8-bit (unverified) | `QwenImage` / `QwenImageEdit`; `ModelConfig.qwen_image()` (= 2512), `qwen_image_edit_2511()` | Entry after dispatch; edit/extend/avatars are hard-wired to `QwenImage21Edit` | High |
| Qwen-Image 2.1 Fun ControlNet Union | 2026-09-23 | Qwen research, research only (same as shipped 2.1) | 7.6 GB | + ~8 GB | `QwenImage21Controlnet`, `ModelConfig.qwen_image_21_controlnet_union()` / `qwen_image_21_turbo_controlnet_union()` | engine + UI (control image) | High |
| Qwen-Image 2.1 PE-T2I / PE-I2I (prompt enhancer) | 2026-09-20 | Qwen research | 18.8 GB | LLM | not an image model; app already has a prompt helper | skip for now | Medium |
| **Krea 2** Turbo / Raw (12B) | 2026-06-18 | Krea 2 Community, **Small-business**: commercial only under US$1M revenue, deployer must filter content ([licence §2.3, §4.2](https://krea.ai/krea-2-licensing)) | 61.9 GB | ~30-40 GB bf16 (unverified) | `Krea2` (`ModelConfig.krea2()` / `krea2_raw()`), `Krea2Controlnet` depth (`Patil/Krea-2-depth-controlnet`, 0.9 GB); LoRA yes | Entry after dispatch | High (licence), Medium (memory) |
| FLUX.1 Krea dev | 2025-07-07 | FLUX.1-dev NC, **NC** | 57.9 GB | | `ModelConfig.krea_dev()` | skip | High |
| ERNIE-Image / Turbo, Baidu | 2026-04 | Apache-2.0, OK | 31.6 GB | ~20-30 GB (unverified) | `ErnieImage`, `ernie_image()` / `ernie_image_turbo()` | Entry after dispatch | High (licence), Low (quality vs ours: no source read) |
| Boogu-Image 0.1 Turbo | 2026-06-16 | Apache-2.0 | 38.5 GB | unverified | `BooguImage` | possible, low priority | Medium |
| MOSS-Image SFT | 2026-10-11 | Apache-2.0 | 27.2 GB | unverified | `MOSSImage` | possible, low priority | Medium |
| Iris-3B (speridlabs) | 2026-10-05 | Apache-2.0 | 41.9 GB | unverified | `Iris` | possible, low priority | Medium |
| HiDream-O1-Image | 2026-05-08 | MIT, OK | 35.2 GB | unverified | **no** (transformers repo; diffusers has only HiDream-I1) | new engine | Medium |
| HiDream-I1 Full | 2025-04-06 | MIT | 47.2 GB | ~45 GB | no (diffusers `HiDreamImagePipeline`, needs Llama 3.1 8B, gated) | superseded | Medium |
| HunyuanImage 3.0 (80B MoE) | 2025-09-25 | Tencent Hunyuan Community: **excludes the EU, UK and South Korea** (as HunyuanVideo-1.5, [licence](https://huggingface.co/tencent/HunyuanVideo-1.5/blob/main/LICENSE); same licence name, the image one not read) | 168.5 GB | 170+ GB | no | skip | High (size), Medium (licence) |
| SD 3.5 Large | 2024-10-22 | Stability Community (< US$1M, unverified for 2026 terms) | 71.6 GB | ~30 GB | no | superseded | Medium |
| GLM-Image (Z.ai) | 2026-01-08 | MIT | 35.8 GB | unverified | no (diffusers `GlmImagePipeline`) | new engine | Medium |
| LongCat-Image (Meituan) | 2025-12-04 | Apache-2.0 | 29.3 GB | unverified | no (diffusers) | new engine | Medium |
| Ming-Image 0.1 Design | 2026-09-17 | MIT | 52.9 GB | unverified | `MingImage` | low priority | Low |
| MiniMax-H3-Image | 2026-11-03 | MiniMax H3 Image Community (the video model's licence excludes EU, UK, Korea and the US; image licence not read, unverified) | 204 GB | 200+ GB | no (diffusers modular only) | skip | Medium |
| Ideogram 4 fp8 | 2026-05-30 | Ideogram 4 Non-Commercial, **NC** | 27.5 GB | | `Ideogram4` | skip (mflux 0.25 adds 4.6, licence unread) | High |
| Anima | 2026-01-29 | circlestone non-commercial, **NC** | 47.5 GB | | `Anima` | skip | High |
| Bria FIBO 2.0 dev / edit turbo | 2026-10-18 | bria-fibo (gated; commercial terms not read, unverified) | 25.5 GB | | `Fibo2`, `Fibo2Edit` | check licence first | Low |
| Lens (Comfy-Org) | 2026-05-23 | "other", not read | 41.1 GB | | `LensImage` | check licence first | Low |

**Quality vs what is shipped:** no blind comparison was run for this document. Qwen-Image 2.1 stays the quality
reference. The case for the additions is not "better than Qwen 2.1" but **(a) commercial-friendly licences** (the
shipped image path is research-only), **(b) much smaller and faster** models for 16-32 GB Macs where Qwen 2.1 runs
only in 8-bit or streamed, and **(c) features Qwen 2.1 lacks in the app** (FLUX.3 klein's 10-reference composition,
ControlNet). Any quality ranking between them is unverified until the app's own side-by-side run.

## Video models

The app ships LTX-2.5 (Lightricks, 2026-07-26, LTX-2.x Community: a paid licence only for entities with US$10M+
revenue, [licence](https://github.com/Lightricks/LTX-2/blob/main/LICENSE-2_x)). **No LTX newer than 2.5 exists** on
Lightricks' HF account today; since September they have published LTX-2.5 IC-LoRAs and LoRAs instead.

| Model | Released | Licence | Repo weights | Memory (est.) | Pinned diffusers 0.43.0 | In the app | Confidence |
|---|---|---|---|---|---|---|---|
| **LTX-2.5 IC-LoRAs** (Restore, Refine-Details, Deblur, Decompression, Colorization, SDR-to-HDR, Layout-To-Render, Clean-Plate, Ingredients, Alpha-Gen …) | 2026-09 | LTX-2.x Community (same as shipped) | 1.3-1.7 GB each | the installed LTX-2.5 + LoRA | `LTX2InContextPipeline`, `LTX2HDRPipeline`; whether these repos (library tag `ltx`, not diffusers) load as-is is **unverified** | `ltx_video` engine gains a video-to-video mode; LoRA files as `Model` entries of a new kind | High (exist, licence), Low (loading) |
| LTX-2.5 DFR / temporal refine | 2026-10 | same | in the LTX repo | same | `LTX2DFRPipeline`, `LTX2DFRTemporalRefinePipeline` (what DFR does: not read, unverified) | engine work | Low |
| **Kandinsky 6.0 Lite** (3B, text/image → video **with sound**) | 2026-09-09 | MIT, OK | 26.6-27.7 GB | small: 3B transformer; text encoder size unread; 24-32 GB Macs likely (unverified) | `Kandinsky6TI2VAPipeline`; distilled: 10 steps, guidance 1 (PiFlow); 864×480, 5 s, 24 fps, 44 kHz audio, `image=` for first frame ([card](https://huggingface.co/kandinskylab/Kandinsky-6.0-Lite-distill-5s-Diffusers)) | new engine (`kandinsky_video`), Entries `kandinskylab/Kandinsky-6.0-Lite-distill-5s-Diffusers` | High |
| Kandinsky 6.0 Pro (29B) | 2026-09-09 | MIT | 80-90 GB | card: does not fit one 80 GB GPU without offload | `Kandinsky6TI2VAPipeline` | 128+ GB Macs only; after Lite | High |
| Kandinsky 6 SR (video super-resolution to 1080p) | 2026-09 | MIT | in the K6 repos; VSR-2.0 GGUF 12.3 GB | unverified | `Kandinsky6SRPipeline` | whether it upscales any video or only K6 output: **unverified** | Low |
| **Wan 2.2 TI2V 5B** | 2025-07-28 | Apache-2.0, OK | 34.2 GB | ~24-32 GB (unverified) | `WanPipeline` / `WanImageToVideoPipeline` | new engine (`wan_video`) | High |
| Wan 2.2 T2V / I2V A14B (MoE, two experts) | 2025-07-28 | Apache-2.0 | 126.2 GB | ~70 GB+ bf16 (unverified) | `WanPipeline`, `WanImageToVideoPipeline` | same engine; quality vs LTX-2.5: no own test; no sound | High |
| Wan 2.2 Animate-2 14B (+ Distilled) | 2026-08-06 | Apache-2.0 | 45.9 GB | ~40 GB (unverified) | `WanAnimate2ModularPipeline` / `WanAnimate2DistilledModularPipeline` (card has no description: what it does exactly is unverified; Animate v1 = drive a character photo with a motion video, or replace a person in a video) | engine + UI; **consent rule** (AGENTS.md) applies to person replacement | Medium |
| Wan 2.2 S2V 14B (speech → video) | 2025-08-25 | Apache-2.0 | 47 GB | ~45 GB | **not** exported by diffusers 0.43 | own engine | Medium |
| Wan-Dancer 14B | 2026-07-10 | Apache-2.0 | 85.6 GB | | unverified | skip for now | Low |
| HunyuanVideo 1.5 (8.3B) | 2025-11 | Tencent Hunyuan Community: **excludes EU, UK, South Korea** ([licence §1(l)](https://huggingface.co/tencent/HunyuanVideo-1.5/blob/main/LICENSE)) | 34-53 GB (community diffusers repos) | | `HunyuanVideo15Pipeline`, `HunyuanVideo15ImageToVideoPipeline` | skip (owner in the EU) | High |
| MiniMax-H3 (33B, video + stereo sound) | 2026-07-28 | MiniMax H3 Community: **excludes EU, UK, Korea, US**; > US$20M revenue needs permission ([licence](https://huggingface.co/MiniMaxAI/MiniMax-H3/blob/main/LICENSE)) | 498 GB | card example uses 4 GPUs | `MiniMaxH3ModularPipeline` (modular only) | skip | High |
| SkyReels V3 (A2V 19B, R2V 14B, V2V) | 2026-01-19 | Skywork licence (terms not read) | 52-56 GB | | V2 only (`SkyReelsV2*Pipeline`); V3 unverified | skip | Medium |
| Helios (Base/Mid/Distilled) | 2026-02-23 | Apache-2.0 | 137.7 GB | | `HeliosPipeline` | low priority | Medium |
| Motif-Video 2B | 2026-04-14 | Apache-2.0 | 17.3 GB | small | `MotifVideoPipeline`, `MotifVideoImage2VideoPipeline` | candidate for 16 GB Macs; quality unknown | Medium |
| SANA-Video 2.0 5B 720p / 2.5 | 2026-08 / 11-30 | Apache-2.0 | 17.9 / 76.6 GB | | `SanaVideoPipeline` (2B diffusers repos); 2.0/2.5 repos are `sana` library (unverified in diffusers) | low priority | Low |
| CogVideoX successors (Z.ai SCAIL-2) | 2026-06-09 | MIT | 82.4 GB | | no (own library `scail-2`) | skip | Low |
| Mochi | - | - | - | | `MochiPipeline` exists, but `genmo/mochi-1-preview` returned "not found" today | skip | Low |
| Lucy Edit 1.1 dev | 2025-11-07 | non-commercial, **NC** | 34.2 GB | | `LucyEditPipeline` | skip | High |
| ChronoEdit 14B (NVIDIA) | 2025-10-28 | Apache-2.0 | 94.1 GB | | `ChronoEditPipeline` (image edit via video prior) | skip: Qwen edit covers it | Medium |
| ByteDance Bernini v2 | 2026-08-13 | Apache-2.0 | 192.4 GB | | unverified | skip (size) | Low |

### Video upscaling

| Option | Licence | State | Notes |
|---|---|---|---|
| SeedVR2 7B / 3B, video | Apache-2.0 | mflux 0.24.0 `SeedVR2` is **image only** (no frame or temporal code in `seedvr2/variants/upscale/seedvr2.py`); diffusers 0.43 has no SeedVR pipeline | Video needs a port of SeedVR2's temporal windows on top of mflux's DiT; per-frame upscaling flickers (unverified, typical) |
| Kandinsky 6 SR / VSR 2.0 | MIT | `Kandinsky6SRPipeline` in diffusers 0.43 | whether it takes arbitrary video: unverified |
| LTX-2.5 IC-LoRA Refine-Details / Restore | LTX-2.x | weights on HF; pipeline `LTX2InContextPipeline` | detail/restore at the same size, not a size upscale |

### Lip-sync / talking head

All of these animate a photo of a person: they must go through the Avatars consent flow and AGENTS.md's rule (no
features meant for non-consensual imagery of real people).

| Model | Licence | Size | Library | Notes |
|---|---|---|---|---|
| **Kandinsky S2V 1.0 Lite (distill)** | MIT | 23.9 GB (~2B transformer, 16.6 GiB text encoder) | diffusers 0.43 `KandinskyS2VDistilledModularPipeline` (exported) | photo + 16 kHz speech → whole-figure video, 25 fps, 125-frame chunks chained (FramePack), 16 steps ([card](https://huggingface.co/kandinskylab/Kandinsky-S2V-1.0-Lite-distill-Diffusers)) |
| Wan 2.2 S2V 14B | Apache-2.0 | 47 GB | own code | heavier |
| LongCat-Video-Avatar 1.6 | MIT | 71.2 GB | own library | 2026-11-13 |
| InfiniteTalk | Apache-2.0 | 168.6 GB repo | own library | |
| LatentSync 1.6 | OpenRAIL++ | 9.5 GB | own code | lip region only, for existing video |
| MuseTalk | MIT | 6.8 GB | own code | lip region only, real-time class |

### Video-to-audio (sound for silent clips)

LTX-2.5 and Kandinsky 6 already make sound with the picture, so this matters only for silent models (Wan) or imports.
HunyuanVideo-Foley (Tencent licence, EU excluded) and MMAudio (CC BY-NC) are skipped; Stable Audio 3 (`stabilityai/stable-audio-3-*`,
diffusers `StableAudio3Pipeline`, Stability community licence, terms unverified) is text-to-audio, not video-to-audio. **No
commercial-friendly video-to-audio model in the pinned libraries was found.**

## Useful extras

- **LoRA** (built 2026-12-20: `atelier/loras.py`, BACKLOG #14, STATUS lesson 12; the stream note below held: Qwen's low-memory plans refuse a LoRA)**:** the pinned mflux 0.24.0 takes `lora_paths` / `lora_scales` on `QwenImage21`, `QwenImage21Edit`,
  `QwenImage21Controlnet`, `Flux2Klein`, `Flux3Klein`(core), `ZImage`, `Krea2`, `ErnieImage` and others (grep of
  `variants/`). **A LoRA library for the shipped Qwen-Image 2.1 needs no upgrade**: pass the paths in
  `mlx_image.Engine._model` (the loaded-copy key must include them). mflux 0.25.0 adds ComfyUI turbo-LoRA loading for
  Qwen-Image 2.1 Turbo and `mflux-train` for Qwen-Image 2.1 LoRAs (release notes). Ready LoRAs:
  `alibaba-pai/Qwen-Image-2.1-Fun-Acc-LoRAs` (0.3 GB, Qwen research), `krea/Krea-2-LoRA-*` styles (Krea licence),
  `alibaba-pai/Z-Image-Fun-Lora-Distill` (licence not read). Note: low-memory "stream" mode reads weights as stored,
  so a baked LoRA (`bake_lora=True`) would not reach streamed blocks (unverified, check `stream.mlx_transformer`).
- **ControlNet / depth / pose:** in pinned mflux: Qwen-Image 2.1 Fun ControlNet Union (research licence, like the base),
  Z-Image Turbo Fun ControlNet Union 2.1 (**Apache-2.0**), Krea 2 depth (Krea licence), FLUX.1 canny/depth (NC). mflux
  also ships `depth_pro` and `openpose` / `hed` preprocessors (`mflux/models/{depth_pro,openpose,hed}`), so the
  control image can be made from a photo inside the app. Built 2026-12-24 for Z-Image Turbo without those: OpenPose's
  weights and Depth Pro are not for commercial use, so ViTPose, RT-DETR and Depth Anything V2 **Small** (all Apache 2.0;
  the larger Depth Anything V2 sizes are CC BY-NC) do it.
- **Inpainting with a commercial-friendly licence:** BACKLOG #2 skipped FLUX Fill and the Qwen inpainting ControlNet
  (non-commercial). Options now: `Flux2KleinInpaintPipeline` (diffusers, klein 4B **Apache**; mflux has no klein
  inpaint class), `ZImageInpaintPipeline` / `ZImageControlNetInpaintPipeline` (diffusers, **Apache**). Both are
  diffusers/PyTorch, not mflux: a small PyTorch engine or the outpaint engine on MPS.
- **Distilled / fast variants:** already have Qwen-Image 2.1 Turbo; add Z-Image Turbo (8 steps), FLUX.3 klein (16 steps,
  no guidance), Krea 2 Turbo (8 steps), Kandinsky 6 Lite distill (10 steps), Wan Animate-2 Distilled.
- **Upgrade to mflux 0.25.0: done 2026-12-31.** Same prompts and seeds on both versions, M5 Ultra, another app holding
  ~90 GB. FLUX.2 klein and Z-Image: identical pictures. SeedVR2 ×2 of 1024²: 14.8 → 7.9 s warm, peak 34.0 → 25.9 GB;
  8-bit plan 17.6 → 11.3 GB, 4-bit 13.8 → 7.5 GB, tiled 8.4 → 6.9 GB, same quality (only fine grain differs).
  Qwen-Image 2.1: 45.8 → 37.3 GB, Turbo 45.3 → 36.8 GB, Turbo edit 46.0 → 38.5 GB, no visible difference. The
  "pre-quantized repos by default" change does not reach the app: every model is loaded from its own folder.
  Not tested: a Qwen LoRA (none here). `peak_gb` in `models.py` still holds the 0.24 figures (safe upper bounds).

## 1. Ranked top 5: add next

| # | What | Why | Effort |
|---|---|---|---|
| 1 | **Done 2026-12-20** (text to image, image to image, and photo edit through `Flux2KleinEdit`: ~5 s, 19.1 GB, keeps person, pose and background as well as Qwen's edit): **Generic mflux image dispatch + FLUX.2 klein 4B** (text-to-image and `Flux2KleinEdit` image-to-image) | Apache-2.0, ~16 GB: the first good model for 16-24 GB Macs at full precision; the same model the iPhone offline mode runs (BACKLOG: iPhone *Refine* waits for klein image-to-image). Unlocks every other mflux entry | 6-8 h (dispatch 5-7 h incl. tests, klein entry + GPU measure 1 h) |
| 2 | **Z-Image Turbo and Z-Image base done 2026-12-20** (base: 24 GB, 44 s for 28 steps at 1024², 8-bit plan for 32 GB Macs, never 4-bit; STATUS.md), ControlNet open: **Z-Image Turbo + Z-Image base**, then the **Z-Image Turbo ControlNet Union 2.1** | Apache-2.0, 6B, 8-step Turbo: a fast commercial-friendly alternative to Qwen 2.1 Turbo; the ControlNet is the only commercial pose/depth/canny control in the pinned mflux | 2 h for the two entries after #1; ControlNet + control-image UI + preprocessors 8-10 h |
| 3 | **FLUX.3 Image Klein** (+ multi-reference edit) | Newest BFL open model (2026-10-13), one model for text-to-image, edit and up to 10 references with box layout: a natural engine for Avatars (several people in one picture). Small-business licence (< US$5M) | 2 h entry after #1; multi-reference edit wiring and UI 6-8 h |
| 4 | **Kandinsky 6.0 Lite distill**: video with sound, text or start image | MIT, 3B, 10 steps, in the pinned diffusers: a commercial-friendly, small video model next to LTX-2.5 (whose licence binds at US$10M revenue) for small Macs | New `kandinsky_video` engine 12-16 h (memory guard, MPS dtype traps from STATUS lesson 3, progress, cancel, long-video join reuse), + 2 h measurements |
| 5 | **LTX-2.5 IC-LoRAs: Restore / Refine-Details / Colorization** as video-to-video tools | 1.3-1.7 GB each on the already-installed LTX-2.5, same licence; gives *Enhance video* on any result, which the video-upscale roadmap item wants, without a new base model | 10-14 h, of which 2-4 h is first proving the `ltx`-format LoRAs load in `LTX2InContextPipeline` (unverified) |

Next after these: Kandinsky S2V Lite as a speaking-avatar feature (MIT, 24 GB, 14-18 h incl. consent UI), Qwen-Image-2512 +
Edit-2511 as a commercial (Apache) mode of the image screen (4-6 h after #1, mostly re-pointing edit/extend/avatars),
Krea 2 Turbo (2 h after #1), SeedVR2 for video (port, 20+ h).

## 2. Can be added today as a `Model(...)` entry with the pinned libraries

**Update 2026-12-20: the dispatch exists.** `atelier/engines/image_models.py` maps a model id to its mflux class and
`ModelConfig` factory; `Model.features` says what a model may be asked (edit, extend, avatars, image to image).
`flux2-klein-4b` and `z-image-turbo` are in (measurements in STATUS.md). A row below is now that table row plus a
`Model(...)` entry and one GPU measurement. The text under this note is from before the dispatch.

**Strictly with no engine change: none outside the Qwen-Image 2.1 family**, because `mlx_image.CONFIGS` and the
imported classes are Qwen 2.1 only (see the top). The only zero-code candidate would be a fine-tune repo laid out
exactly like `Qwen/Qwen-Image-2.1` and loaded through `ModelConfig.qwen_image_21`; none was found.

After the one-time dispatch (top-5 #1), each of these is a `Model(...)` entry plus one GPU measurement. Repo ids, mflux
classes and config factories as installed (mflux 0.24.0):

| Entry id (proposed) | `repo` | mflux class (txt2img / edit) | `ModelConfig` factory | Defaults (from mflux config / card) | `ignore` hint |
|---|---|---|---|---|---|
| `flux2-klein-4b` | `black-forest-labs/FLUX.2-klein-4B` | `mflux.models.flux2.variants.txt2img.flux2_klein.Flux2Klein` / `...flux2.variants.edit.flux2_klein_edit.Flux2KleinEdit` | `ModelConfig.flux2_klein_4b` | guidance supported | fp8/nvfp4 files are in separate repos; check with `plan_files` |
| `flux2-klein-base-4b` | `black-forest-labs/FLUX.2-klein-base-4B` | same | `ModelConfig.flux2_klein_base_4b` | more steps (base) | same |
| `z-image-turbo` | `Tongyi-MAI/Z-Image-Turbo` | `mflux.models.z_image.variants.z_image.ZImage` | `ModelConfig.z_image_turbo` | 8 steps, guidance off | repo 32.8 GB holds more than one copy: list files before setting `ignore` |
| `z-image` | `Tongyi-MAI/Z-Image` | `ZImage` | `ModelConfig.z_image` | 28-50 steps, CFG 3-5, negative prompt | |
| `flux3-image-klein` | `black-forest-labs/flux-3-image-klein` (gated: the existing *gated* flow handles it) | `mflux.models.flux3.variants.txt2img.flux3_klein.Flux3Klein` / `...flux3.variants.edit.flux3_klein_edit.Flux3KleinEdit` | `ModelConfig.flux3_image_klein` | 16 steps, no guidance | |
| `flux3-image-klein-base` | `black-forest-labs/flux-3-image-klein-base` | same | `ModelConfig.flux3_image_klein_base` | 50 steps, guidance 3.5 | |
| `krea-2-turbo` | `krea/Krea-2-Turbo` (gated) | `mflux.models.krea2.variants.txt2img.krea2.Krea2` | `ModelConfig.krea2` | 8 steps, guidance 0 (card) | |
| `krea-2-raw` | `krea/Krea-2-Raw` (gated) | `Krea2` | `ModelConfig.krea2_raw` | | |
| `qwen-image-2512` | `Qwen/Qwen-Image-2512` | `mflux.models.qwen.variants.txt2img.qwen_image.QwenImage` | `ModelConfig.qwen_image` | | |
| `qwen-image-edit-2511` | `Qwen/Qwen-Image-Edit-2511` | `mflux.models.qwen.variants.edit.qwen_image_edit.QwenImageEdit` | `ModelConfig.qwen_image_edit_2511` | | |
| `ernie-image-turbo` / `ernie-image` | `baidu/ERNIE-Image-Turbo` / `baidu/ERNIE-Image` | `mflux.models.ernie_image.variants.txt2img.ernie_image.ErnieImage` | `ModelConfig.ernie_image_turbo` / `ernie_image` | Turbo: no guidance | |

Diffusers side (pinned 0.43.0), each needs its own new engine first, then is an entry: Kandinsky 6 Lite
(`kandinskylab/Kandinsky-6.0-Lite-distill-5s-Diffusers`, `Kandinsky6TI2VAPipeline`), Wan 2.2 TI2V 5B
(`Wan-AI/Wan2.2-TI2V-5B-Diffusers`, `WanPipeline` / `WanImageToVideoPipeline`), Kandinsky S2V Lite
(`kandinskylab/Kandinsky-S2V-1.0-Lite-distill-Diffusers`, `KandinskyS2VDistilledModularPipeline`), Motif-Video 2B
(`Motif-Technologies/Motif-Video-2B`, `MotifVideoPipeline`). The LTX-2.5 IC-LoRAs reuse `ltx_video` with a new mode.

## 3. Skip, and why

**FaceFusion 3.10.1 (looked at on 2026-12-31, stays 3.9.2).** The same swap on an M5 Ultra with nothing else running, a 97-frame
1280x704 clip with Sharpen face detail: 47.3 s on 3.9.2 (CPU), 41.0 s on 3.10.1 (CPU), 39.3 s on 3.10.1 (CoreML, second run). Without sharpening
5.7 s on both. The pictures differ by 0.2 to 0.3 of 255. Not worth a new engine download for everyone; look again when 3.9.2 stops working or a
release brings better faces.

**Kandinsky ImageSR 2.0 Flash (MIT, 2B, one step, 4.2 GB; compared on 2026-12-31, SeedVR2 7B stays the upscaler).** Five pictures on an M5
Ultra, the publisher's pipeline on MPS against SeedVR2 on mflux 0.25: ×2 of 448x592 1.1 to 3.3 s against 1.8 s; ×2 of 896x1184 4.4 against 7.1 s;
×4 of 768x512 6.6 against 10.7 s. As close to the original as SeedVR2 on halved pictures (5.9 against 6.2, 2.3 against 2.4 of 255), a little
worse on a small damaged JPEG (7.6 against 7.2). Sharper, with harder skin lines on portraits; no memory gain at bf16. Worth another look as
the upscaler for 16 GB Macs (its GGUF Q8 was not tried), as a small MPS engine.

**New since 2026-12-20, looked at on 2026-12-31:** MAGI-2 (482B video model, 965 GB of weights) is out of reach; DreamLite2 (CC BY-NC) and
Refrain (non-commercial, Anima) fall under the rule below.

- **Non-commercial weights** (BACKLOG rule): FLUX.2 dev, FLUX.2 klein 9B / base 9B / 9b-kv, FLUX.1 Krea dev and the
  FLUX.1 Fill/Depth/Kontext family, Ideogram 4, Anima, Lucy Edit, MMAudio, black-forest-labs/flung-8b (CC BY-NC; it is
  a text-generation model anyway).
- **Licence excludes the EU** (the owner works from CET): HunyuanVideo 1.5, HunyuanVideo-Foley, HunyuanImage 3.0
  (same licence family), MiniMax-H3 and very likely MiniMax-H3-Image (also excludes the US; 498 / 204 GB).
- **Too big for the benefit:** HunyuanImage 3.0 (168 GB), Bernini v2 (192 GB), InfiniteTalk (169 GB repo), Helios
  (138 GB), Wan-Dancer (86 GB), Kandinsky 6 Pro before Lite has proven the engine.
- **Superseded or covered:** SD 3.5 Large, HiDream-I1, ChronoEdit (Qwen edit does it), Qwen-Image-2.1 PE (the app has
  a prompt helper), CogVideoX 1.5 (2024), Mochi (repo not found).
- **Licence not read, check before any work:** Bria FIBO 2.0, Comfy-Org Lens, SkyReels V3, Stable Audio 3,
  Ideogram 4.6 (mflux 0.25).

## Sources

Hugging Face model pages and API (`model_info`) for every repo id above; licences:
[FLUX Kommunity](https://huggingface.co/black-forest-labs/flux-3-image-klein/blob/main/LICENSE.md),
[Krea 2](https://krea.ai/krea-2-licensing), [LTX-2.x](https://github.com/Lightricks/LTX-2/blob/main/LICENSE-2_x),
[MiniMax H3](https://huggingface.co/MiniMaxAI/MiniMax-H3/blob/main/LICENSE),
[Tencent Hunyuan (Video 1.5)](https://huggingface.co/tencent/HunyuanVideo-1.5/blob/main/LICENSE);
cards: [FLUX.3 Image Klein](https://huggingface.co/black-forest-labs/flux-3-image-klein),
[Krea 2 Turbo](https://huggingface.co/krea/Krea-2-Turbo), [Z-Image](https://huggingface.co/Tongyi-MAI/Z-Image),
[MiniMax-H3](https://huggingface.co/MiniMaxAI/MiniMax-H3),
[Kandinsky 6.0 Lite distill](https://huggingface.co/kandinskylab/Kandinsky-6.0-Lite-distill-5s-Diffusers),
[Kandinsky 6.0 FastGen](https://huggingface.co/kandinskylab/Kandinsky-6.0-FastGen-PDD),
[Kandinsky S2V Lite distill](https://huggingface.co/kandinskylab/Kandinsky-S2V-1.0-Lite-distill-Diffusers),
[Wan2.2 Animate-2](https://huggingface.co/Wan-AI/Wan2.2-Animate-2-14B-Diffusers);
release notes: [mflux](https://github.com/filipstrand/mflux/releases), [diffusers](https://github.com/huggingface/diffusers/releases);
installed packages: `.venv/lib/python3.13/site-packages/{mflux,diffusers}` (mflux 0.24.0, diffusers 0.43.0).
