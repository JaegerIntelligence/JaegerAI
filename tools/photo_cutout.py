"""Cut the subject out of a picture (transparent background), for maeve_photo_edit.

Run with the 3D Studio's Python (runtime/hunyuan3d/venv, it has rembg and onnxruntime):
photo_cutout.py <in.png> <out.png> <u2net model folder>
Uses the U2-Net model already on this PC; nothing is downloaded.
"""

import os
import sys


def main(source, target, models):
    os.environ["U2NET_HOME"] = models
    from PIL import Image
    from rembg import new_session, remove

    try:
        providers = ["CUDAExecutionProvider", "CPUExecutionProvider"]
        session = new_session("u2net", providers=providers)
    except Exception:  # an older onnxruntime without CUDA: the CPU is fine for one picture
        session = new_session("u2net")
    with Image.open(source) as picture:
        image = picture.convert("RGB")
    try:
        cut = remove(image, session=session, post_process_mask=True)
    except Exception:  # the GPU is full (the chat model is loaded): do it on the CPU instead
        cut = remove(image, session=new_session("u2net", providers=["CPUExecutionProvider"]), post_process_mask=True)
    cut.save(target)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3])
