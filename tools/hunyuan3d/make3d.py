"""Turn one picture into a 3D model with Hunyuan3D 2, fully offline.

Fast / Balanced / Detailed use the small distilled models (Hunyuan3D-2mini turbo shape, Paint v2.0 turbo); Hyper
uses the full shape model and the full painter, a 4x finer grid and a 4096 px texture. With --views (front plus any of
left, back, right pictures) the multi-view turbo shape model (Hunyuan3D-2mv) reads every side.

Run with runtime/hunyuan3d's venv python. Prints one JSON line per stage on stdout so Maeve's studio can show
progress:  {"stage": "...", "progress": 0-100}   then   {"done": true, "shape": "...glb", "model": "...glb"}
Each run is its own process, so the GPU is completely free again when it ends.
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parents[2] / "runtime" / "hunyuan3d"  # engine: venv, code, models
os.environ.setdefault("HY3DGEN_MODELS", str(HERE / "models"))
os.environ.setdefault("U2NET_HOME", str(HERE / "models" / "u2net"))
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
os.environ.setdefault("HF_MODULES_CACHE", str(HERE / "hf-modules"))
os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")
sys.path.insert(0, str(HERE / "Hunyuan3D-2"))

QUALITY = {  # steps, octree resolution, face budget
    "fast": (5, 256, 20000),
    "balanced": (8, 384, 40000),
    "detailed": (12, 512, 80000),
    "hyper": (50, 1024, 500000),
}
SHAPE_MODEL = {"hyper": ("tencent/Hunyuan3D-2", "hunyuan3d-dit-v2-0")}
PAINT_MODEL = {"hyper": "hunyuan3d-paint-v2-0"}
TEXTURE_SIZE = {"hyper": 4096}


def say(**data):
    print(json.dumps(data), flush=True)


def make_shape(args, image, out, views=None):
    import torch
    from hy3dgen.shapegen import (DegenerateFaceRemover, FaceReducer, FloaterRemover,
                                  Hunyuan3DDiTFlowMatchingPipeline)

    steps, octree, faces = QUALITY[args.quality]
    faces = args.faces or faces
    repo, subfolder = SHAPE_MODEL.get(args.quality, ("tencent/Hunyuan3D-2mini", "hunyuan3d-dit-v2-mini-turbo"))
    if views:  # every side the person gave; the turbo multi-view model needs only a few steps
        repo, subfolder = "tencent/Hunyuan3D-2mv", "hunyuan3d-dit-v2-mv-turbo"
        steps = max(steps, 8) if args.quality != "hyper" else 30
        image = views
    shapes = Hunyuan3DDiTFlowMatchingPipeline.from_pretrained(repo, subfolder=subfolder, use_safetensors=True)
    shapes.enable_flashvdm(mc_algo="mc")
    say(stage="Shaping the model" + (f" from {len(views)} sides" if views else "")
        + (" (the slow, detailed way)" if args.quality == "hyper" else ""), progress=12)
    mesh = shapes(image=image, num_inference_steps=steps, octree_resolution=octree, num_chunks=20000,
                  generator=torch.manual_seed(args.seed), output_type="trimesh")[0]
    raw_faces = int(len(mesh.faces))
    del shapes
    torch.cuda.empty_cache()

    say(stage="Cleaning the mesh", progress=40)
    mesh = FloaterRemover()(mesh)
    mesh = DegenerateFaceRemover()(mesh)
    if faces < len(mesh.faces):
        say(stage=f"Trimming {len(mesh.faces):,} faces to {faces:,}", progress=44)
        mesh = FaceReducer()(mesh, max_facenum=faces)
    shape_path = out / "shape.glb"
    mesh.export(shape_path)
    say(stage="Shape ready", progress=50, shape=str(shape_path), faces=int(len(mesh.faces)), raw_faces=raw_faces)
    return mesh, raw_faces, shape_path


def paint(args, mesh, image, out):
    import torch
    from hy3dgen.texgen import Hunyuan3DPaintPipeline

    say(stage="Loading the texture painter", progress=55)
    painter = Hunyuan3DPaintPipeline.from_pretrained(
        "tencent/Hunyuan3D-2", subfolder=PAINT_MODEL.get(args.quality, "hunyuan3d-paint-v2-0-turbo"))
    if args.quality in TEXTURE_SIZE:
        painter.render.set_default_texture_resolution(TEXTURE_SIZE[args.quality])
    if args.quality not in PAINT_MODEL:
        # The turbo painter is fine with offloading. The full one breaks with it (its guidance mixes CPU and GPU
        # tensors) and fits on the 16 GB card without it, since the shape model is gone by now.
        painter.enable_model_cpu_offload()
    say(stage="Painting the texture" + (" in 4K" if args.quality in TEXTURE_SIZE else ""), progress=62)
    mesh = painter(mesh, image=image)
    model_path = out / "model.glb"
    mesh.export(model_path)
    del painter
    torch.cuda.empty_cache()
    return mesh, model_path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--image", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--quality", choices=QUALITY, default="balanced")
    parser.add_argument("--faces", type=int, default=0, help="face budget; 0 uses the quality's default")
    parser.add_argument("--no-texture", action="store_true")
    parser.add_argument("--seed", type=int, default=1234)
    parser.add_argument("--shape", help="paint this existing mesh instead of making a new shape")
    parser.add_argument("--views", default="", help='JSON {"left": path, "back": path, "right": path}; --image is the front')
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    started = time.time()

    say(stage="Loading the shape model", progress=3)
    from PIL import Image
    from hy3dgen.rembg import BackgroundRemover

    image = Image.open(args.image)
    if image.mode != "RGBA" or image.getextrema()[3][0] == 255:
        say(stage="Cutting the object out of its background", progress=6)
        image = BackgroundRemover()(image.convert("RGB"))
    if Path(args.image).resolve() != (out / "input.png").resolve():
        image.save(out / "input.png")
    views = None
    if args.views:
        views = {"front": image}
        for side, path in json.loads(args.views).items():
            if side in ("left", "back", "right") and path:
                say(stage=f"Cutting out the {side} view", progress=8)
                side_image = Image.open(path)
                if side_image.mode != "RGBA" or side_image.getextrema()[3][0] == 255:
                    side_image = BackgroundRemover()(side_image.convert("RGB"))
                views[side] = side_image

    if args.shape:
        import trimesh

        mesh = trimesh.load(args.shape, force="mesh")
        raw_faces, shape_path = int(len(mesh.faces)), Path(args.shape)
        say(stage="Using the existing shape", progress=50, faces=raw_faces)
    else:
        mesh, raw_faces, shape_path = make_shape(args, image, out, views)
    model_path = shape_path
    if not args.no_texture:
        mesh, model_path = paint(args, mesh, image, out)

    info = {"quality": args.quality, "faces": int(len(mesh.faces)), "raw_faces": raw_faces,
            "textured": not args.no_texture, "seconds": round(time.time() - started), "seed": args.seed}
    (out / "model.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    say(done=True, progress=100, stage="Done", shape=str(shape_path), model=str(model_path), **info)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:  # noqa: BLE001  (report every failure to the studio as one line)
        import traceback

        traceback.print_exc(file=sys.stderr)
        say(error=f"{type(error).__name__}: {error}")
        sys.exit(1)
