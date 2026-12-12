"""Download the Hunyuan3D 2 weights Maeve's 3D studio uses into runtime/hunyuan3d/models (once; offline after).

Fast / Balanced / Detailed: Hunyuan3D-2mini turbo shape + Paint v2.0 turbo.
Hyper: the full Hunyuan3D-2 shape model (fp16 only) with its turbo VAE + the full Paint v2.0 (not distilled)."""
from pathlib import Path
from huggingface_hub import snapshot_download

MODELS = Path(__file__).resolve().parents[2] / "runtime" / "hunyuan3d" / "models"
WANTED = (
    ("tencent/Hunyuan3D-2mini", ["hunyuan3d-dit-v2-mini-turbo/*", "hunyuan3d-vae-v2-mini-turbo/*"], []),
    ("tencent/Hunyuan3D-2", ["hunyuan3d-delight-v2-0/*", "hunyuan3d-paint-v2-0-turbo/*",
                             "hunyuan3d-dit-v2-0/config.yaml", "hunyuan3d-dit-v2-0/model.fp16.safetensors",
                             "hunyuan3d-vae-v2-0-turbo/config.yaml", "hunyuan3d-vae-v2-0-turbo/model.fp16.safetensors",
                             "hunyuan3d-paint-v2-0/*"],
     ["hunyuan3d-paint-v2-0/vae/*.bin"]),  # its unet is loaded from the .bin
)
for repo, patterns, skip in WANTED:
    path = snapshot_download(repo_id=repo, allow_patterns=patterns, ignore_patterns=skip or None,
                             local_dir=MODELS / repo)
    print("got", repo, path, flush=True)
total = sum(f.stat().st_size for f in MODELS.rglob("*") if f.is_file())
print(f"DONE {total / 1e9:.1f} GB")
