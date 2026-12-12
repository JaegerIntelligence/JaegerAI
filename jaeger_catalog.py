"""What JaegerAI can install: every feature, what it needs, and the exact steps that put it on the PC.

Every download comes from where its makers publish it (GitHub releases and source archives, Hugging Face, PyPI and
the PyTorch package index, NVIDIA, blender.org, 7-zip.org). Files land in the same folders the original PC uses,
so the app code finds them exactly as it does there. Python package versions come from locks/<name>.txt, written by
the build from the PC's own environments.

Step types (run by jaeger_setup.py):
  github_asset  repo, tag, asset, dest, [sha256], [extract: zip|7z], [strip], [into]
  github_source repo, commit, dest, [subdir]         a source archive at an exact commit
  url           url, dest, [sha256], [size], [extract], [strip]
  hf            repo, rev, dest, include=[globs] or files=[[path, dest]], [kind: model|space], [strip]
  python        version, dir                          a standalone CPython through uv
  copy_python   source, dest                          a private copy of an installed CPython
  venv          path, python
  pip           lock, one of venv=..., target=..., system=<python.exe>; [extra_index], [find_links]
  pip_local     path (editable or not), venv
  prebuilt      name, dest                            a compiled package zip attached to the JaegerAI release
  ollama_pull   model ("auto" = the chat size picked for this PC)
  run           args, [env], [cwd]
  pack          name, dest                            small helper code carried inside the installer
"""

UV = ("astral-sh/uv", "0.13.7", "uv-x86_64-pc-windows-msvc.zip",
      "0cdc5b38fe5a8168ed6a25814f5ba43c21d313dd3187314fccb37b7cec46e021")
PYTHON = "3.12.16"
PY_DIR = "ai-toolkit/.uv/python"
PY = f"{PY_DIR}/cpython-{PYTHON}-windows-x86_64-none/python.exe"
CORE_SITE = "ai-toolkit/.venv/Lib/site-packages"
COMFY = "runtime/krea2/ComfyUI_windows_portable"
COMFY_PY = f"{COMFY}/python_embeded/python.exe"
LORAS = f"{COMFY}/ComfyUI/models/loras"

CHAT_REPO = "hf.co/HauhauCS/Qwen3.5-35B-A3B-Uncensored-HauhauCS-Aggressive"
# (smallest graphics + system memory in GB, quant, download GB). The PC runs Q4_K_M; the 8 GB laptop runs IQ3_M.
CHAT_SIZES = ((36, "Q4_K_M", 22.0), (22, "IQ3_M", 16.3), (15, "IQ2_M", 12.4), (0, "IQ2_M", 12.4))
CODE_MODEL = "huihui_ai/qwen4-abliterated:35b-a3b-UD-Q4_K_M"


def chat_model_for(vram_gb, ram_gb):
    total = (vram_gb or 0) + (ram_gb or 0)
    for minimum, quant, size in CHAT_SIZES:
        if total >= minimum:
            return f"{CHAT_REPO}:{quant}", size
    return f"{CHAT_REPO}:IQ2_M", 12.4


def _hf_files(repo, rev, dest, *pairs):
    return {"type": "hf", "repo": repo, "rev": rev, "dest": dest, "files": [list(pair) for pair in pairs]}


KREA = ("Comfy-Org/Krea-2", "588feaf955b08b9ac4723eeb751752ab045dba71")
EDIT = ("conradlocke/krea2-identity-edit", "f33b26291c640e8ec50b0da420bfee3c9a660daa")

# id: title, what it gives her, size GB (about), needs: {nvidia, vram, ram}, tutorial id, steps, depends
FEATURES = {
    "core": {
        "title": "Her app and the Hub",
        "blurb": "The chat window, the Hub, Gallery, Music player, Tales, Books, Wallpaper, tray icon, "
                 "backups, projects, schedules and the phone web app.",
        "size": 0.6, "always": True, "needs": {},
        "steps": [
            {"type": "github_asset", "repo": UV[0], "tag": UV[1], "asset": UV[2], "sha256": UV[3],
             "extract": "zip", "dest": "ai-toolkit/.uv"},
            {"type": "python", "version": PYTHON, "dir": PY_DIR},
            {"type": "pip", "lock": "core_base", "system": PY},
            {"type": "pip", "lock": "core_site", "target": CORE_SITE, "python": PY},
            # FFmpeg (music, video, voice): the shared Windows build published on GitHub by BtbN.
            {"type": "github_asset", "repo": "BtbN/FFmpeg-Builds", "tag": "latest",
             "asset_pattern": r"ffmpeg-n8\.\d+-latest-win64-gpl-shared-8\.\d+\.zip", "extract": "zip", "strip": 1,
             "dest": "ai-toolkit/.ffmpeg"},
            # pdftotext for reading PDFs (Archives, attachments): Poppler for Windows.
            {"type": "github_asset", "repo": "oschwartz10612/poppler-windows", "tag": "latest",
             "asset_pattern": r"Release-.*\.zip", "extract": "zip", "strip": 1, "into": "Library/bin",
             "dest": "runtime/archives/bin"},
        ],
    },
    "chat": {
        "title": "Chat (her mind)",
        "blurb": "Ollama and the Qwen 3.5 35B chat model, sized to fit this PC's memory. Always installed.",
        "size": 23.5, "always": True, "needs": {"ram": 8},
        "steps": [
            {"type": "github_asset", "repo": "ollama/ollama", "tag": "v0.40.16", "asset": "ollama-windows-amd64.zip",
             "sha256": "50fcf5ad54277f2fa5d173ebfc93bcb017adbc0c9ef2314daabc96ca9e6aa64e", "extract": "zip",
             "dest": "runtime/ollama"},
            {"type": "ollama_pull", "model": "auto"},
        ],
    },
    "voice": {
        "title": "Voice: talk and listen",
        "blurb": "Speak to her and hear her answer (Whisper listening, Pocket TTS voices). Runs on any PC.",
        "size": 0.9, "needs": {}, "depends": ["core"],
        "steps": [
            {"type": "pip", "lock": "stt", "target": "runtime/maeve-voice/stt-packages", "python": PY},
            _hf_files("Systran/faster-whisper-base.en", "3d3d5dee26484f91867d81cb899cfcf72b96be6c",
                      "runtime/maeve-voice/models/base.en",
                      ("config.json", "config.json"), ("model.bin", "model.bin"),
                      ("tokenizer.json", "tokenizer.json"), ("vocabulary.txt", "vocabulary.txt")),
            {"type": "github_asset", "repo": "kyutai-labs/pocket-tts", "tag": "v4.0.1",
             "asset": "pocket-tts-3.3.0-x86_64-pc-windows-msvc.zip",
             "sha256": "98753041f2e65744b989776f87bccb93f1f574a08afe1890c5427ec94cd6309c",
             "keep_archive": True, "extract": "zip", "dest": "runtime/maeve-voice/pocket"},
            # Pocket fetches its own voice model on first use; do it now so she can talk offline.
            {"type": "run", "label": "Fetching her voices",
             "args": ["{root}/runtime/maeve-voice/pocket/pocket-tts-3.3.0-x86_64-pc-windows-msvc/pocket-tts.exe",
                      "generate", "--quiet", "--language", "english_2026-04", "--voice", "{voice}",
                      "--text", "Hello there.", "--output-path", "{temp}/voice-{voice}.wav"],
             "each": {"voice": ["eve", "alba", "azelma"]},  # "warm" is eve + an FFmpeg filter
             "env": {"HF_HOME": "{root}/runtime/maeve-voice/pocket-cache"}},
        ],
    },
    "gpuvoice": {
        "title": "Her own voice (graphics card)",
        "blurb": "A natural voice cloned from a short clip you give her (Qwen3-TTS, Chatterbox Turbo fallback).",
        "size": 15.0, "needs": {"nvidia": True, "vram": 12}, "depends": ["voice"],
        "steps": [
            {"type": "venv", "path": "runtime/maeve-voice/qwen-live-env", "python": PY},
            {"type": "pip", "lock": "qwen_live", "venv": "runtime/maeve-voice/qwen-live-env",
             "extra_index": "https://download.pytorch.org/whl/cu128"},
            {"type": "hf", "repo": "Qwen/Qwen3-TTS-12Hz-0.6B-Base", "rev": "5d83992436eae1d760afd27aff78a71d676296fc",
             "dest": "runtime/maeve-voice/qwen-small", "include": ["*"]},
            {"type": "venv", "path": "runtime/maeve-voice/chatterbox-env", "python": PY},
            {"type": "pip", "lock": "chatterbox", "venv": "runtime/maeve-voice/chatterbox-env",
             "extra_index": "https://download.pytorch.org/whl/cu124"},
            {"type": "hf", "repo": "ResembleAI/chatterbox-turbo", "rev": "749d1c1a46eb10492095d68fbcf55691ccf137cd",
             "dest": "runtime/maeve-voice/chatterbox-turbo",
             "include": ["*.json", "*.txt", "conds.pt", "s3gen_meanflow.safetensors", "t3_turbo_v1.safetensors",
                         "ve.safetensors"]},
        ],
    },
    "pictures": {
        "title": "Pictures and photo edits",
        "blurb": "She makes pictures in chat, Studio's Pictures tab (Edit mode, styles, sizes), photo edits, "
                 "upscaling and album covers (Krea 2 in ComfyUI).",
        "size": 25.0, "needs": {"nvidia": True, "vram": 8, "ram": 16}, "depends": ["core"],
        "steps": [
            {"type": "url", "url": "https://www.7-zip.org/a/7zr.exe", "dest": "runtime/downloads/7zr.exe"},
            {"type": "github_asset", "repo": "Comfy-Org/ComfyUI", "tag": "v0.45.0",
             "asset": "ComfyUI_windows_portable_nvidia.7z",
             "sha256": "60c12e8c7af778047ad0413722dd3dc0f6ca773a41cbf5cb229ee9bc92c44a6f",
             "extract": "7z", "strip": 1, "dest": COMFY},
            {"type": "pip", "lock": "comfy", "system": COMFY_PY,
             "extra_index": "https://download.pytorch.org/whl/cu130"},
            {"type": "github_source", "repo": "lbouaraba/comfyui-krea2edit",
             "commit": "13ef60f20828949becada815d3cbc371eb5ccaab",
             "dest": f"{COMFY}/ComfyUI/custom_nodes/comfyui-krea2edit"},
            {"type": "pack", "name": "comfyui-krea2-controlnet",
             "dest": f"{COMFY}/ComfyUI/custom_nodes/comfyui-krea2-controlnet"},
            {**_hf_files(*KREA, f"{COMFY}/ComfyUI/models",
                         ("diffusion_models/krea2_turbo_fp8_scaled.safetensors",
                          "diffusion_models/krea2_turbo_fp8_scaled.safetensors"),
                         ("text_encoders/qwen3vl_4b_fp8_scaled.safetensors",
                          "text_encoders/qwen3vl_4b_fp8_scaled.safetensors"),
                         ("vae/qwen_image_vae.safetensors", "vae/qwen_image_vae.safetensors")),
             # Smaller copy for 8 GB RTX 50-series cards: the same Krea 2 Turbo in NVFP4 (7.7 GB instead of 13.1).
             "variants": {"small": {"diffusion_models/krea2_turbo_fp8_scaled.safetensors":
                                    "diffusion_models/krea2_turbo_nvfp4.safetensors"}}},
            _hf_files(*EDIT, LORAS, ("krea2_general_edit_v2.safetensors", "krea2_general_edit_v2.safetensors"),
                      ("krea2_identity_edit_v2.safetensors", "krea2_identity_edit_v2.safetensors")),
            _hf_files("Patil/Krea-2-depth-controlnet", "main", LORAS,
                      ("depth-control-lora.safetensors", "krea2-depth-control.safetensors")),
            {"type": "hf", "repo": "depth-anything/Depth-Anything-V2-Small-hf",
             "rev": "5426e4f0f36572d16453bbda7a8389317b1bef99", "dest": "runtime/models/depth-anything-v2-small",
             "include": ["config.json", "model.safetensors", "preprocessor_config.json"]},
            {"type": "github_asset", "repo": "xinntao/Real-ESRGAN", "tag": "v0.2.1", "asset": "RealESRGAN_x2plus.pth",
             "dest": "runtime/models/upscalers/RealESRGAN_x2plus.pth"},
            {"type": "github_asset", "repo": "xinntao/Real-ESRGAN", "tag": "v0.1.0", "asset": "RealESRGAN_x4plus.pth",
             "dest": "runtime/models/upscalers/RealESRGAN_x4plus.pth"},
        ],
    },
    "video": {
        "title": "Video",
        "blurb": "She animates pictures into clips, in chat and in Studio's Video tab (Wan 2.2 with SVI 2.0 Pro, "
                 "Fast mode). Slow on cards under 16 GB.",
        "size": 28.0, "needs": {"nvidia": True, "vram": 8, "ram": 32, "slow_below": 16}, "depends": ["pictures"],
        "steps": [
            {"type": "github_source", "repo": "city96/ComfyUI-GGUF", "commit": "6ea2651e7df66d7585f6ffee804b20e92fb38b8a",
             "dest": "runtime/svi/custom_nodes/ComfyUI-GGUF"},
            {"type": "github_source", "repo": "kijai/ComfyUI-KJNodes", "commit": "ab72eda7ffad6280422d71ab7d54d3fb87c0ba18",
             "dest": "runtime/svi/custom_nodes/ComfyUI-KJNodes"},
            {"type": "pip", "lock": "svi_packages", "target": "runtime/svi/python-packages", "python": COMFY_PY},
            {"type": "weights", "manifest": "svi-weights", "dest": "runtime/svi",
             # Smaller copy for lighter PCs: the same Wan 2.2 stages at Q3_K_M (7.2 GB each instead of 9.7).
             "variants": {"small": {
                 "models/unet/Wan2.2-I2V-A14B-HighNoise-Q4_K_M.gguf": [
                     "HighNoise/Wan2.2-I2V-A14B-HighNoise-Q3_K_M.gguf", 7176106496,
                     "ac3a72d74330e030fe2ded047b0ef9afc21dd90afc4f300c7aa79e1b0f9dd940"],
                 "models/unet/Wan2.2-I2V-A14B-LowNoise-Q4_K_M.gguf": [
                     "LowNoise/Wan2.2-I2V-A14B-LowNoise-Q3_K_M.gguf", 7176106496,
                     "4472e4e30a9729da0e0de36c708c45344a70799d431b17371b0c513d20a1351b"]}}},
            _hf_files("lightx2v/Wan2.2-Distill-Loras", "57adea585d1d21085e2dfc91ce3c7b646cdd9345",
                      "runtime/svi/models/loras",
                      ("wan2.2_i2v_A14b_high_noise_lora_rank64_lightx2v_4step_1022.safetensors",
                       "wan2.2_i2v_A14b_high_noise_lora_rank64_lightx2v_4step_1022.safetensors"),
                      ("wan2.2_i2v_A14b_low_noise_lora_rank64_lightx2v_4step_1022.safetensors",
                       "wan2.2_i2v_A14b_low_noise_lora_rank64_lightx2v_4step_1022.safetensors")),
        ],
    },
    "studio3d": {
        "title": "3D Studio",
        "blurb": "Turn a picture into a textured 3D model (Hunyuan3D 2), open it in Blender, and auto-rig "
                 "characters (rigging is experimental on RTX 50-series cards).",
        "size": 52.0, "needs": {"nvidia": True, "vram": 8, "ram": 16}, "depends": ["pictures"],
        "steps": [
            {"type": "github_source", "repo": "Tencent-Hunyuan/Hunyuan3D-2",
             "commit": "f8db63096c8282cb27354314d896feba5ba6ff8a", "dest": "runtime/hunyuan3d/Hunyuan3D-2"},
            {"type": "venv", "path": "runtime/hunyuan3d/venv", "python": PY},
            {"type": "pip", "lock": "hunyuan3d", "venv": "runtime/hunyuan3d/venv",
             "extra_index": "https://download.pytorch.org/whl/cu128"},
            {"type": "prebuilt", "name": "hunyuan3d-custom-rasterizer", "dest": "runtime/hunyuan3d/venv/Lib/site-packages"},
            {"type": "cuda_redist", "version": "12.8.1", "dest": "runtime/hunyuan3d/cuda",
             "components": ["cuda_cudart", "cuda_nvcc", "cuda_cccl", "cuda_nvrtc", "libcublas", "libcufft",
                            "libcurand", "libcusolver", "libcusparse"]},
            {"type": "hf", "repo": "tencent/Hunyuan3D-2", "rev": "9cd649ba6913f7a852e3286bad86bfa9a2d83dcf",
             "dest": "runtime/hunyuan3d/models/tencent/Hunyuan3D-2",
             "include": ["hunyuan3d-delight-v2-0/**", "hunyuan3d-dit-v2-0/config.yaml",
                         "hunyuan3d-dit-v2-0/model.fp16.safetensors", "hunyuan3d-paint-v2-0/**",
                         "hunyuan3d-paint-v2-0-turbo/**", "hunyuan3d-vae-v2-0-turbo/**"],
             "exclude": ["*.ckpt"]},
            {"type": "hf", "repo": "tencent/Hunyuan3D-2mini", "rev": "f90a0f7df7d5e6f71109cf333f6a95a0ae3194a6",
             "dest": "runtime/hunyuan3d/models/tencent/Hunyuan3D-2mini",
             "include": ["hunyuan3d-dit-v2-mini-turbo/config.yaml", "hunyuan3d-dit-v2-mini-turbo/model.fp16.safetensors",
                         "hunyuan3d-vae-v2-mini-turbo/config.yaml", "hunyuan3d-vae-v2-mini-turbo/model.fp16.safetensors"]},
            {"type": "hf", "repo": "tencent/Hunyuan3D-2mv", "rev": "3a761b539b29fe4ff64714813aa9560fd66f5de0",
             "dest": "runtime/hunyuan3d/models/tencent/Hunyuan3D-2mv",
             "include": ["hunyuan3d-dit-v2-mv-turbo/config.yaml", "hunyuan3d-dit-v2-mv-turbo/model.fp16.safetensors"]},
            {"type": "github_asset", "repo": "danielgatis/rembg", "tag": "v0.0.0", "asset": "u2net.onnx",
             "dest": "runtime/hunyuan3d/models/u2net/u2net.onnx"},
            {"type": "url", "url": "https://download.blender.org/release/Blender5.2/blender-5.2.4-windows-x64.zip",
             "extract": "zip", "dest": "runtime/blender"},
            {"type": "github_asset", "repo": "Mustard2/MustardUI", "tag": "2026.11.0", "asset": "MustardUI-2026.11.0.zip",
             "dest": "runtime/blender/mustard-official/MustardUI-2026.11.0.zip"},
            # Auto-rigging (Make-It-Animatable): its own Python 3.11 with PyTorch 2.1.
            {"type": "github_source", "repo": "jasongzy/Make-It-Animatable",
             "commit": "edbe5b8ddda1cc4b45e54b8ccf383a264591de29", "dest": "runtime/rigging/Make-It-Animatable"},
            {"type": "hf", "repo": "jasongzy/Make-It-Animatable", "rev": "ca0daf6cb164f939e77bf32667513fc7558d5f98",
             "dest": "runtime/rigging/Make-It-Animatable", "include": ["output/best/new/*.pth"]},
            {"type": "python", "version": "3.11.18", "dir": "runtime/rigging/python"},
            {"type": "venv", "path": "runtime/rigging/venv",
             "python": "runtime/rigging/python/cpython-3.11.18-windows-x86_64-none/python.exe"},
            {"type": "pip", "lock": "rigging", "venv": "runtime/rigging/venv",
             "extra_index": "https://download.pytorch.org/whl/cu121",
             "find_links": "https://data.pyg.org/whl/torch-2.1.2+cu121.html", "skip": ["pytorch3d"]},
            {"type": "prebuilt", "name": "rigging-pytorch3d", "dest": "runtime/rigging/venv/Lib/site-packages",
             "optional": True},
        ],
    },
    "sound": {
        "title": "Music and sound-effect making",
        "blurb": "She composes songs (ACE-Step 1.5) and sound effects (AudioLDM 2) in Studio.",
        "size": 22.0, "needs": {"nvidia": True, "vram": 8, "ram": 16}, "depends": ["core"],
        "steps": [
            {"type": "github_source", "repo": "ACE-Step/ACE-Step-1.5", "commit": "ca1e85fe9430179831e6bc6be790c332190a3866",
             "dest": "runtime/audio/ACE-Step-1.5"},
            {"type": "venv", "path": "runtime/audio/ACE-Step-1.5/.venv", "python": PY},
            {"type": "pip", "lock": "acestep", "venv": "runtime/audio/ACE-Step-1.5/.venv",
             "extra_index": "https://download.pytorch.org/whl/cu128"},
            {"type": "pip_local", "path": "runtime/audio/ACE-Step-1.5/acestep/third_parts/nano-vllm",
             "venv": "runtime/audio/ACE-Step-1.5/.venv"},
            {"type": "pip_local", "path": "runtime/audio/ACE-Step-1.5", "editable": True,
             "venv": "runtime/audio/ACE-Step-1.5/.venv"},
            {"type": "hf", "repo": "ACE-Step/Ace-Step1.5", "rev": "19671f406d603126926c1b7e2adc169acbcade22",
             "dest": "runtime/audio/ACE-Step-1.5/checkpoints", "include": ["*"]},
            {"type": "hf", "repo": "cvssp/audioldm2", "rev": "c8e7e189d324425c05c4c2f81214041ef4107983",
             "dest": "runtime/audio/models/audioldm2", "include": ["*"], "exclude": ["*.bin", "*.ckpt", "*.md"]},
        ],
    },
    "training": {
        "title": "LoRA training (Studio > Train)",
        "blurb": "She trains her own look, characters and styles from your pictures (Krea 2 trainer, JoyCaption "
                 "captions). This is how you give her a face.",
        "size": 70.0, "needs": {"nvidia": True, "vram": 8, "ram": 32, "slow_below": 16}, "depends": ["pictures"],
        "steps": [
            {"type": "copy_python", "source": f"{PY_DIR}/cpython-{PYTHON}-windows-x86_64-none",
             "dest": "runtime/krea2-training/python"},
            {"type": "pip", "lock": "training", "system": "runtime/krea2-training/python/python.exe",
             "extra_index": "https://download.pytorch.org/whl/cu130"},
            {"type": "github_source", "repo": "ostris/ai-toolkit", "commit": "beb9482", "dest": "runtime/krea2-training/toolkit"},
            _hf_files(*KREA, "runtime/krea2-training/models",
                      ("diffusion_models/krea2_raw_bf16.safetensors", "krea2_raw_bf16.safetensors")),
            {"type": "hf", "repo": "Qwen/Qwen3-VL-4B-Instruct", "rev": "ebb281ec70b05090aa6165b016eac8ec08e71b17",
             "dest": "runtime/krea2-training/models/qwen3-vl", "include": ["*.json", "*.txt", "*.safetensors"]},
            _hf_files("Qwen/Qwen-Image", "75e0b4be04f60ec59a75f475837eced720f823b6", "runtime/krea2-training/models/qwen-image",
                      ("vae/config.json", "vae/config.json"),
                      ("vae/diffusion_pytorch_model.safetensors", "vae/diffusion_pytorch_model.safetensors")),
            {"type": "hf", "repo": "unsloth/Meta-Llama-3.1-8B", "rev": "e9a141a2091ea561b96483212645a2a05e6f99fc",
             "dest": "runtime/models/joycaption-pre-alpha/llama31-8b", "include": ["*.json", "*.safetensors"]},
            {"type": "hf", "repo": "google/siglip-so400m-patch14-384", "rev": "9fdffc58afc957d1a03a25b10dba0329ab15c2a3",
             "dest": "runtime/models/joycaption-pre-alpha/siglip",
             "include": ["*.json", "model.safetensors", "spiece.model"]},
            {"type": "hf", "kind": "space", "repo": "fancyfeast/joy-caption-pre-alpha",
             "rev": "eb70836628a412f52094f599e8fd6619fb99a9cb", "dest": "runtime/models/joycaption-pre-alpha/space",
             "include": ["app.py", "wpkklhc6/*"]},
        ],
    },
    "coding": {
        "title": "Coding helper model",
        "blurb": "A second, stronger model she switches to for coding and building things (Qwen4 Abliterated).",
        "size": 36.0, "needs": {"ram": 32, "vram": 12, "slow_below": 16}, "depends": ["chat"],
        "steps": [{"type": "ollama_pull", "model": CODE_MODEL}],
    },
}

ORDER = ("core", "chat", "voice", "gpuvoice", "pictures", "video", "studio3d", "sound", "training", "coding")


# Smaller versions, like the laptop's: same models, smaller copies, picked when a PC can't run the PC's own
# versions at a reasonable speed. The files keep their usual names so the app finds them; jaeger-features.json
# remembers which version went in. (feature: (label of the smaller version, when it is the better pick))
VARIANTS = {
    "chat": ("Smaller", lambda hw: (hw.get("vram") or 0) + (hw.get("ram") or 0) < 36),
    "pictures": ("Smaller (NVFP4, 8 GB)",
                 lambda hw: "RTX 50" in (hw.get("gpu") or "").upper() and (hw.get("vram") or 0) < 12),
    "video": ("Smaller (Q3_K_M)", lambda hw: (hw.get("vram") or 0) < 12 or (hw.get("ram") or 0) < 32),
}


def default_variant(feature_id, hardware):
    entry = VARIANTS.get(feature_id)
    return "small" if entry and entry[1](hardware) else "standard"


def variant_options(feature_id, hardware):
    """[(id, label)] the wizard offers for a feature ([] when there is only one version)."""
    entry = VARIANTS.get(feature_id)
    if not entry:
        return []
    if feature_id == "chat":
        model, size = chat_model_for(hardware.get("vram"), hardware.get("ram"))
        if model.endswith("Q4_K_M"):
            return []
        return [("standard", "Standard (Q4_K_M, 22 GB)"),
                ("small", f"Sized for this PC ({model.rsplit(':', 1)[-1]}, {size:.0f} GB)")]
    if feature_id == "pictures" and "RTX 50" not in (hardware.get("gpu") or "").upper():
        return []
    return [("standard", "Standard"), ("small", entry[0])]


def check(feature_id, hardware):
    """(ok, note) for a feature on this PC. hardware: {"nvidia": bool, "vram": GB, "ram": GB, "gpu": name}."""
    needs = FEATURES[feature_id].get("needs", {})
    vram, ram = hardware.get("vram") or 0, hardware.get("ram") or 0
    if needs.get("nvidia") and not hardware.get("nvidia"):
        return False, "Needs an NVIDIA graphics card."
    if vram < needs.get("vram", 0):
        return False, f"Needs {needs['vram']} GB of graphics memory (this PC has {vram:.0f} GB)."
    if needs.get("ram") and ram < needs["ram"] * 0.9:
        return True, f"Works, but runs best with {needs['ram']} GB of RAM (this PC has {ram:.0f} GB)."
    if needs.get("slow_below") and vram < needs["slow_below"]:
        return True, f"Works, but slow on cards under {needs['slow_below']} GB."
    return True, ""
