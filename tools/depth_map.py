"""Make a depth map of a picture (near = white) with Depth Anything V2 Small, for Krea 2's depth control.

Run with ComfyUI's Python (it has torch and transformers): depth_map.py <picture> <depth.png>
The model is local (runtime/models/depth-anything-v2-small); nothing is downloaded.
"""

import sys
from pathlib import Path

MODEL = Path(__file__).resolve().parents[1] / "runtime/models/depth-anything-v2-small"


def main(source, target):
    import torch
    from PIL import Image
    from transformers import AutoImageProcessor, AutoModelForDepthEstimation

    processor = AutoImageProcessor.from_pretrained(MODEL, local_files_only=True)
    model = AutoModelForDepthEstimation.from_pretrained(MODEL, local_files_only=True)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model.to(device).eval()
    with Image.open(source) as picture:
        image = picture.convert("RGB")
    inputs = {key: value.to(device) for key, value in processor(images=image, return_tensors="pt").items()}
    with torch.no_grad():
        depth = model(**inputs).predicted_depth  # relative inverse depth: larger is nearer
    depth = torch.nn.functional.interpolate(depth.unsqueeze(1), size=image.size[::-1], mode="bicubic",
                                            align_corners=False)[0, 0]
    depth = (depth - depth.min()) / (depth.max() - depth.min()).clamp_min(1e-6)
    Image.fromarray((depth.clamp(0, 1) * 255).byte().cpu().numpy(), mode="L").save(target)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
