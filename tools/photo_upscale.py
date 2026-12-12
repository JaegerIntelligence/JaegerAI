"""Upscale a picture with a Real-ESRGAN model, for maeve_photo_edit.

Run with ComfyUI's Python (it has torch and spandrel): photo_upscale.py <in.png> <out.png> <model.pth> <factor>
The picture is done in overlapping tiles so it fits beside whatever else is on the GPU; if the GPU is full it
falls back to the CPU (slower). factor may be smaller than the model's scale (3 with a 4x model): the result is
then scaled down to it. Nothing is downloaded.
"""

import sys


def run(model, tensor, tile, overlap, device, half):
    import torch

    _, _, height, width = tensor.shape
    scale = model.scale
    out = torch.zeros((1, 3, height * scale, width * scale), dtype=torch.float32)
    step = tile - 2 * overlap
    for top in range(0, height, step):
        for left in range(0, width, step):
            y0, x0 = max(0, top - overlap), max(0, left - overlap)
            y1, x1 = min(height, top + step + overlap), min(width, left + step + overlap)
            piece = tensor[:, :, y0:y1, x0:x1].to(device)
            if half:
                piece = piece.half()
            with torch.no_grad():
                done = model(piece).float().clamp(0, 1).cpu()
            keep_y0, keep_x0 = (top - y0) * scale, (left - x0) * scale
            keep_h = (min(height, top + step) - top) * scale
            keep_w = (min(width, left + step) - left) * scale
            out[:, :, top * scale:top * scale + keep_h, left * scale:left * scale + keep_w] = \
                done[:, :, keep_y0:keep_y0 + keep_h, keep_x0:keep_x0 + keep_w]
    return out


def main(source, target, model_path, factor):
    import numpy as np
    import torch
    from PIL import Image
    from spandrel import ModelLoader

    descriptor = ModelLoader().load_from_file(model_path)
    descriptor.eval()
    with Image.open(source) as picture:
        image = picture.convert("RGB")
    tensor = torch.from_numpy(np.asarray(image, dtype=np.float32) / 255.0).permute(2, 0, 1).unsqueeze(0)
    attempts = []
    if torch.cuda.is_available():
        half = bool(getattr(descriptor, "supports_half", False))
        attempts += [("cuda", 512, half), ("cuda", 256, half), ("cuda", 128, False)]
    attempts.append(("cpu", 256, False))
    result, last = None, None
    for device, tile, half in attempts:
        try:
            descriptor.to(device)
            if half:
                descriptor.model.half()
            else:
                descriptor.model.float()
            result = run(descriptor, tensor, tile, 16, device, half)
            break
        except RuntimeError as error:  # out of memory: smaller tiles, then the CPU
            last = error
            if device == "cuda":
                torch.cuda.empty_cache()
    if result is None:
        raise SystemExit(f"Upscaling failed: {last}")
    array = (result[0].permute(1, 2, 0).numpy() * 255.0).round().clip(0, 255).astype(np.uint8)
    big = Image.fromarray(array, "RGB")
    wanted = (image.width * factor, image.height * factor)
    if big.size != wanted:
        big = big.resize(wanted, Image.Resampling.LANCZOS)
    big.save(target)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4]))
