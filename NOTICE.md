# Notices and third-party licences

DeNoir Studio's own code is licensed under the [PolyForm Noncommercial License 1.0.0](LICENSE.md): free for personal use, research, hobby projects, education and non-profit organisations; **not for commercial use**.

Required Notice: Copyright (c) 2026 KsiBart (https://github.com/KsiBart/DeNoir-Studio-releases)

DeNoir Studio does not ship any model weights or third-party engines. They are downloaded by you, from their original publishers, when you install them in the Models screen, and each stays under its own licence. You must follow those licences too. The most restrictive one decides what you may do with a result.

## Models

| Model | Publisher | Licence | Commercial use |
|---|---|---|---|
| Qwen-Image 2.1, Qwen-Image 2.1 Turbo | Hangzhou Tongyi Laboratory (Qwen) | [Qwen Research License Agreement](https://huggingface.co/Qwen/Qwen-Image-2.1/blob/main/LICENSE) | No: research or evaluation only, unless you obtain a commercial licence from Qwen |
| FLUX.2 klein 4B | Black Forest Labs | [Apache 2.0](https://huggingface.co/black-forest-labs/FLUX.2-klein-4B/blob/main/LICENSE.md) | Yes (the 9B klein, FLUX.2 dev and FLUX.3 are non-commercial or revenue-capped and are not offered) |
| Z-Image Turbo, Z-Image | Tongyi-MAI (Alibaba) | Apache 2.0 ([Turbo](https://huggingface.co/Tongyi-MAI/Z-Image-Turbo), [Z-Image](https://huggingface.co/Tongyi-MAI/Z-Image)) | Yes |
| Pose & depth control: Z-Image-Turbo-Fun-Controlnet-Union-2.1 | alibaba-pai (Alibaba PAI) | [Apache 2.0](https://huggingface.co/alibaba-pai/Z-Image-Turbo-Fun-Controlnet-Union-2.1) | Yes |
| Its helpers: Depth Anything V2 Small, RT-DETR R50, ViTPose base | Depth Anything, PekingU, usyd-community | Apache 2.0 ([depth](https://huggingface.co/depth-anything/Depth-Anything-V2-Small-hf), [people](https://huggingface.co/PekingU/rtdetr_r50vd_coco_o365), [pose](https://huggingface.co/usyd-community/vitpose-base-simple)) | Yes |
| Object picker in Edit area: SAM 2.1 tiny | Meta | [Apache 2.0](https://huggingface.co/facebook/sam2.1-hiera-tiny) | Yes |
| LTX-2.5 | Lightricks | [LTX-2.x Community License Agreement](https://github.com/Lightricks/LTX-2/blob/main/LICENSE-2_x) | Limited: see the licence's terms and thresholds |
| SeedVR2 7B (upscaler) | ByteDance Seed | [Apache 2.0](https://huggingface.co/ByteDance-Seed/SeedVR2-7B) | Weights loaded from the [numz/SeedVR2_comfyUI](https://huggingface.co/numz/SeedVR2_comfyUI) safetensors copy (Apache 2.0) |
| FaceFusion 3.9 and its models | Henry Ruhs and contributors | [OpenRAIL-AS](https://github.com/facefusion/facefusion/blob/master/LICENSE.md) | Subject to the use restrictions in the licence |
| BiRefNet (background removal) | Zheng Peng et al. | [MIT](https://github.com/ZhengPeng7/BiRefNet/blob/main/LICENSE) | Weights from ZhengPeng7/BiRefNet; its network code is vendored in `atelier/engines/birefnet_arch.py` (includes Swin Transformer, Copyright (c) 2021 Microsoft, MIT) |

Qwen is licensed under the Qwen RESEARCH LICENSE AGREEMENT, Copyright (c) 2026 Hangzhou Tongyi Laboratory Technology Co., Ltd. All Rights Reserved.

## Libraries

DeNoir Studio uses these open-source libraries, each under its own licence: [mflux](https://github.com/filipstrand/mflux) (MIT), [MLX](https://github.com/ml-explore/mlx) (MIT), [diffusers](https://github.com/huggingface/diffusers) (Apache-2.0), [PyTorch](https://github.com/pytorch/pytorch) (BSD-3-Clause), [transformers](https://github.com/huggingface/transformers) (Apache-2.0), [huggingface_hub](https://github.com/huggingface/huggingface_hub) (Apache-2.0), [FastAPI](https://github.com/fastapi/fastapi) (MIT), [Uvicorn](https://github.com/encode/uvicorn) (BSD-3-Clause), [pywebview](https://github.com/r0x0r/pywebview) (BSD-3-Clause), [psutil](https://github.com/giampaolo/psutil) (BSD-3-Clause), [Pillow](https://github.com/python-pillow/Pillow) (MIT-CMU), [PyAV](https://github.com/PyAV-Org/PyAV) (BSD-3-Clause).

Vendored in `atelier/engines/mlx_video/vendor/` (the MLX video path), each with its licence file beside it: [ltx-core-mlx](https://github.com/dgrauet/ltx-2-mlx) (MIT, Copyright (c) 2025 dgrauet; part of commit fb838fb) and `diffusion/timestep.py` of [mlx-arsenal](https://github.com/dgrauet/mlx-arsenal) 0.19.0 (Apache-2.0, dgrauet).

## Bundled in the DMG

DeNoir-Studio.dmg includes [uv](https://github.com/astral-sh/uv) by Astral (MIT or Apache-2.0) to install Python and the engines on first launch.

## Trademarks

Product and model names belong to their owners and are used only to describe compatibility. DeNoir Studio is not affiliated with or endorsed by any of them.

## Example inputs

The example images in `atelier/ui/assets/samples/` (offered under the Face Swap, Video and image-to-image drop areas) were generated with DeNoir Studio using Qwen-Image 2.1 Turbo. Every person in them is fictional. They are provided for trying the app and fall under the same terms as other Qwen-Image 2.1 output (NOTICE above).
