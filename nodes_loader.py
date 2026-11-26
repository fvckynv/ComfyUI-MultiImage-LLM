"""Multi Image Loader — drag & drop N images, get N separate IMAGE outputs.

Output order is deliberately ``count``, ``image_batch``, ``images_list``,
``images_pipe``, ``image_1`` ... ``image_16``: the frontend can only append or
remove output sockets at the *tail* of a node, so keeping the per-image sockets
last lets the bundled web extension trim them to the number of uploaded images
without ever disturbing a link already made to an earlier socket.

``images_pipe`` carries the whole list as ONE opaque value, so a consumer such as
``QwenImage21MultiRefEncode`` or ``PERewriter`` receives every image — at its
native resolution — over a single connection. ``images_list`` is a real ComfyUI
list instead, which makes downstream nodes run once per element.

The ``files`` widget is a hidden STRING written by ``web/auto_image_loader.js``.
Each entry is either a bare filename (legacy) or ``{"name": ..., "off": bool}``:
``off: true`` means the thumbnail is *muted* in the gallery — it stays visible in
the node but is skipped here, so the remaining images shift up and renumber
(``<image1>`` is always the first enabled one). Missing or unreadable files are
skipped with a console warning rather than failing the whole node.
"""

from __future__ import annotations

import json

import numpy as np
import torch
from PIL import Image, ImageOps

import folder_paths

MAX_IMAGES = 16


_HIGH_DEPTH_MODES = ("I", "I;16", "I;16B", "I;16L", "I;16N", "F")


def _load_image_tensor(path: str) -> torch.Tensor:
    """Load one image file as a ``(1, H, W, 3)`` float32 tensor in ``[0, 1]``.

    Two deliberate differences from a plain ``convert("RGB")``:

    * **Transparency is composited over white** instead of being dropped. PIL's
      RGB conversion leaves fully transparent pixels at whatever RGB they happen
      to carry (often black), which the Qwen vision tower would read as real
      content. White is the same convention ComfyUI's ``TextEncodeQwenImage21``
      uses for reference images, so the loader and the encoder now agree.
    * **High-bit-depth grayscale is divided by its real range** (16-bit by 65535,
      32-bit ``I`` by 4294967295, float ``F`` by its own peak). The previous
      ``* (1 / 255)`` pushed 16-bit values to ~257, which clipped to pure white.
    """
    img = Image.open(path)
    img = ImageOps.exif_transpose(img)

    if img.mode in _HIGH_DEPTH_MODES:
        arr = np.asarray(img).astype(np.float32)
        if arr.ndim == 3:  # 罕见：高位深彩色图，先按峰值归一化
            peak = float(arr.max()) if arr.size else 0.0
            top = 1.0 if peak <= 1.0 else (255.0 if peak <= 255.0 else peak)
        else:
            peak = float(arr.max()) if arr.size else 0.0
            if img.mode == "F":
                top = 1.0 if peak <= 1.0 else (255.0 if peak <= 255.0 else peak)
            elif img.mode.startswith("I;16"):
                top = 65535.0
            else:  # "I": 32-bit signed, 但实际数据多半仍是 16-bit 范围
                top = 65535.0 if peak <= 65535.0 else 4294967295.0
            arr = np.repeat(arr[..., None], 3, axis=-1)
        arr = np.clip(arr / top, 0.0, 1.0)
        return torch.from_numpy(np.ascontiguousarray(arr, dtype=np.float32)).unsqueeze(0)

    if img.mode in ("RGB", "L"):  # 常见路径，保持原有速度
        arr = np.asarray(img.convert("RGB")).astype(np.float32) / 255.0
        return torch.from_numpy(arr).unsqueeze(0)

    # RGBA / LA / PA / P 等带透明度的模式：白底合成
    rgba = np.asarray(img.convert("RGBA")).astype(np.float32) / 255.0
    alpha = rgba[..., 3:4]
    rgb = rgba[..., :3] * alpha + (1.0 - alpha)
    return torch.from_numpy(np.ascontiguousarray(rgb, dtype=np.float32)).unsqueeze(0)


def _fit_to(tensor: torch.Tensor, height: int, width: int) -> torch.Tensor:
    """Resize a ``(1, H, W, C)`` tensor to the given spatial size."""
    if tensor.shape[1] == height and tensor.shape[2] == width:
        return tensor
    chw = tensor.permute(0, 3, 1, 2)
    chw = torch.nn.functional.interpolate(
        chw, size=(height, width), mode="bilinear", align_corners=False
    )
    return chw.permute(0, 2, 3, 1)


class MultiImageLoader:
    CATEGORY = "Qwen PE"
    FUNCTION = "load"
    DESCRIPTION = (
        "Drag & drop up to 16 images. The image_N sockets appear and disappear with "
        "the count, and images_pipe carries every image at native resolution over a "
        "single wire."
    )

    RETURN_TYPES = ("INT", "IMAGE", "IMAGE", "MIL_IMAGES") + ("IMAGE",) * MAX_IMAGES
    RETURN_NAMES = ("count", "image_batch", "images_list", "images_pipe") + tuple(
        f"image_{i}" for i in range(1, MAX_IMAGES + 1)
    )
    OUTPUT_IS_LIST = (False, False, True, False) + (False,) * MAX_IMAGES

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                # Hidden in the UI; written by the bundled web extension.
                "files": ("STRING", {"default": "[]", "multiline": False}),
            },
        }

    def load(self, files):
        names: list[str] = []
        try:
            parsed = json.loads(files) if files else []
        except Exception:
            parsed = []
        if isinstance(parsed, list):
            for item in parsed:
                # 旧格式：纯字符串；新格式：{"name": ..., "off": bool}
                if isinstance(item, str):
                    if item:
                        names.append(item)
                elif isinstance(item, dict):
                    name = item.get("name")
                    if isinstance(name, str) and name and not item.get("off"):
                        names.append(name)
        names = names[:MAX_IMAGES]

        tensors: list[torch.Tensor] = []
        for name in names:
            try:
                path = folder_paths.get_annotated_filepath(name)
                tensors.append(_load_image_tensor(path))
            except Exception as exc:
                print(f"[MultiImageLoader] 跳过 '{name}': {exc}")

        count = len(tensors)

        if count == 0:
            placeholder = torch.zeros((1, 64, 64, 3), dtype=torch.float32)
            return (0, placeholder, [], []) + (placeholder,) * MAX_IMAGES

        placeholder = torch.zeros((1, 1, 1, 3), dtype=torch.float32)
        # Per-image outputs keep each file's native resolution (the PE contract
        # sees them as-is); only the convenience batch is harmonised, since
        # stacking requires one common spatial size.
        per_image = tuple(tensors) + (placeholder,) * (MAX_IMAGES - count)
        first = tensors[0]
        batch = torch.cat(
            [_fit_to(t, first.shape[1], first.shape[2]) for t in tensors], dim=0
        )
        return (count, batch, list(tensors), list(tensors)) + per_image


NODE_CLASS_MAPPINGS = {"MultiImageLoader": MultiImageLoader}
NODE_DISPLAY_NAME_MAPPINGS = {"MultiImageLoader": "Multi Image Loader"}
