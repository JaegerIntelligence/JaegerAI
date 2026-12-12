"""Run a local Krea 2 Turbo benchmark with the isolated ComfyUI runtime."""

import argparse
from contextlib import contextmanager
import ctypes
from datetime import datetime
from hashlib import file_digest
import json
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
PORTABLE = ROOT / "runtime/krea2/ComfyUI_windows_portable"
BASE_URL = "http://127.0.0.1:8190"
HTTP = build_opener(ProxyHandler({}))
MODEL = "krea2_turbo_fp8_scaled.safetensors"
DEPTH_CONTROL = "krea2-depth-control.safetensors"
DEPTH_NODES = "comfyui-krea2-controlnet"
ENCODER = "qwen3vl_4b_fp8_scaled.safetensors"
VAE = "qwen_image_vae.safetensors"
KREA_MODELS = (f"diffusion_models/{MODEL}", f"text_encoders/{ENCODER}", f"vae/{VAE}")
PROMPT = (
    "Photorealistic portrait of an adult woman with her own hair, "
    ""
    "and silver jewelry. She wears a black elegant a black evening dress"
    "in a cozy gaming room lit in soft pink and magenta. Eye-level portrait, realistic skin texture."
)
EVALUATION_PROMPTS = {
    "daylight": PROMPT.replace(
        "She wears a black elegant a black evening dress.",
        "She wears a black crewneck shirt outdoors in soft natural daylight.",
    ),
    "magenta": PROMPT,
    "candlelight": PROMPT.replace(
        "a cozy gaming room lit in soft pink and magenta", "an antique candlelit elegant library",
    ),
}
GENERALIZATION_PROMPT = (
    "Photorealistic waist-up portrait of an adult woman in a cream knit sweater and blue jeans, "
    "seated at a sunlit coffee shop table. Relaxed candid expression, eye-level camera, natural skin texture."
)
CAFE_IDENTITY_PROMPT = (
    PROMPT.partition(" She wears")[0]
    + " She wears a cream knit sweater and blue jeans at a sunlit coffee shop table. "
    "Waist-up, relaxed candid expression, eye-level camera, natural skin texture."
)
FULL_BODY_IDENTITY = (
    "Photorealistic head-to-toe photograph of an adult woman with her own hair, "
    "natural freckles, . "
)
FULL_BODY_FRAMING = (
    " Standing upright in a relaxed pose with her hands at her sides, photographed straight on at eye level. "
    "Show the entire figure from the top of her head to the soles of her shoes, with room above and below."
)
PHYSIQUE_PROMPTS = {}
for scene, outfit in (
    ("full-body-elegant", "She wears a black evening dress."),
    ("full-body-casual", "She wears a fitted cream knit sweater, blue jeans, and white sneakers on a sunlit café patio."),
):
    PHYSIQUE_PROMPTS[scene] = FULL_BODY_IDENTITY + outfit + FULL_BODY_FRAMING
    PHYSIQUE_PROMPTS[f"{scene}-curvy"] = (
        FULL_BODY_IDENTITY + "She has a curvy figure with a defined waist and full hips. " + outfit + FULL_BODY_FRAMING
    )


def request(path, payload=None):
    data = None if payload is None else json.dumps(payload).encode()
    query = Request(BASE_URL + path, data, {"Content-Type": "application/json"})
    try:
        with HTTP.open(query, timeout=5) as response:
            return json.load(response)
    except HTTPError as error:
        raise RuntimeError(f"ComfyUI {path} returned HTTP {error.code}: {error.read().decode()}") from error


def graph(seed, prompt=PROMPT, adapter=None, prefix=None, strength=0.8, *, size=(1024, 1024),
          source_image=None, denoise=1.0, mask_image=None, extra_adapters=(), depth_image=None, depth_strength=1.0,
          sampling=None):
    """sampling: optional overrides for the Picture Studio: steps, cfg, sampler, scheduler and negative (a negative
    prompt, which only matters when cfg is above 1). Without it the turbo defaults are used, as chat always does.
    extra_adapters: (lora file, strength) pairs stacked after the main adapter, such as a style LoRA.
    depth_image: a depth map (near = white) in the input folder; the Krea 2 depth control LoRA then holds the
    picture to that layout (custom_nodes/comfyui-krea2-controlnet, loras/krea2-depth-control.safetensors)."""
    if mask_image and not source_image:
        raise ValueError("A mask requires a source image.")
    nodes = {
        "1": ("UNETLoader", {"unet_name": MODEL, "weight_dtype": "default"}),
        "2": ("CLIPLoader", {"clip_name": ENCODER, "type": "krea2", "device": "default"}),
        "3": ("VAELoader", {"vae_name": VAE}),
        "4": ("CLIPTextEncode", {"clip": ["2", 0], "text": prompt}),
        "5": ("ConditioningZeroOut", {"conditioning": ["4", 0]}),
        "6": ("EmptyLatentImage", {"width": size[0], "height": size[1], "batch_size": 1}),
        "7": ("KSampler", {
            "model": ["1", 0], "positive": ["4", 0], "negative": ["5", 0],
            "latent_image": ["6", 0], "seed": seed, "steps": 8, "cfg": 1.0,
            "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0,
        }),
        "8": ("VAEDecode", {"samples": ["7", 0], "vae": ["3", 0]}),
        "9": ("SaveImage", {"images": ["8", 0], "filename_prefix": prefix or f"maeve-krea2-turbo-{seed}"}),
    }
    if sampling:
        sampler = nodes["7"][1]
        sampler.update({key: sampling[name] for key, name in (("steps", "steps"), ("cfg", "cfg"),
                       ("sampler_name", "sampler"), ("scheduler", "scheduler")) if sampling.get(name) is not None})
        if sampling.get("negative") and float(sampler["cfg"]) > 1.0:
            nodes["5"] = ("CLIPTextEncode", {"clip": ["2", 0], "text": sampling["negative"]})
    if source_image:
        if not 0 < denoise <= 1:
            raise ValueError("Image-conditioned denoise must be in (0, 1].")
        nodes["11"] = ("LoadImage", {"image": source_image})
        nodes["6"] = ("VAEEncode", {"pixels": ["11", 0], "vae": ["3", 0]})
        nodes["7"][1]["denoise"] = denoise
    if mask_image:
        nodes["12"] = ("LoadImageMask", {"image": mask_image, "channel": "red"})
        nodes["13"] = ("SetLatentNoiseMask", {"samples": ["6", 0], "mask": ["12", 0]})
        nodes["7"][1]["latent_image"] = ["13", 0]
        # Reuse the unchanged input pixels wherever the mask is black.
        nodes["14"] = ("ImageCompositeMasked", {
            "destination": ["11", 0], "source": ["8", 0], "x": 0, "y": 0,
            "resize_source": False, "mask": ["12", 0],
        })
        nodes["9"][1]["images"] = ["14", 0]
    if adapter:
        nodes["10"] = ("LoraLoaderModelOnly", {
            "model": ["1", 0], "lora_name": adapter, "strength_model": strength,
        })
        nodes["7"][1]["model"] = ["10", 0]
    for index, (extra, extra_strength) in enumerate(extra_adapters):
        key = str(20 + index)
        nodes[key] = ("LoraLoaderModelOnly", {
            "model": nodes["7"][1]["model"], "lora_name": extra, "strength_model": extra_strength,
        })
        nodes["7"][1]["model"] = [key, 0]
    if depth_image:
        nodes["30"] = ("LoadImage", {"image": depth_image})
        nodes["31"] = ("Krea2ControlLoRALoader", {
            "model": nodes["7"][1]["model"], "lora_name": DEPTH_CONTROL, "strength": depth_strength,
        })
        nodes["32"] = ("Krea2ControlImageEncode", {
            "control_image": ["30", 0], "vae": ["3", 0], "latent": nodes["7"][1]["latent_image"],
            "resize": "match_latent_size", "upscale_method": "lanczos", "crop": "center",
            "channel_mode": "grayscale", "normalize": "per_image_minmax", "invert": False,
            "batch_mode": "independent_images",
        })
        nodes["33"] = ("Krea2ControlApply", {"model": ["31", 0], "control_latent": ["32", 0]})
        nodes["7"][1]["model"] = ["33", 0]
    return {key: {"class_type": name, "inputs": inputs} for key, (name, inputs) in nodes.items()}


def sample_memory():
    status = ctypes.create_string_buffer(64)
    struct.pack_into("<I", status, 0, len(status))
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(status):
        raise ctypes.WinError()
    total, available = struct.unpack_from("<QQ", status, 8)
    usage = {"system_ram_used_mib": (total - available) // 2**20}
    try:
        output = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            text=True, timeout=5, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        usage["gpu_used_mib"] = int(output.splitlines()[0].strip())
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        # A missed telemetry sample shouldn't abort a render already running on the GPU.
        pass
    return usage


def wait_for_server(server, *, check_cancelled=None):
    for _ in range(120):
        if check_cancelled is not None:
            check_cancelled()
        if server.poll() is not None:
            raise RuntimeError(f"ComfyUI exited with code {server.returncode}. See comfyui.log.")
        try:
            return request("/system_stats")
        except (URLError, TimeoutError):
            time.sleep(0.5)
    raise RuntimeError("ComfyUI did not become ready. See comfyui.log.")


def _port_open(port=8190):
    with socket.socket() as probe:
        probe.settimeout(1)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def _listener(port=8190):
    """The process listening on the port: {pid, parent, command, created, parent_created} (None if unknown)."""
    script = (
        f"$c = Get-NetTCPConnection -LocalPort {int(port)} -State Listen -ErrorAction SilentlyContinue | "
        "Select-Object -First 1; if ($c) { $p = Get-CimInstance Win32_Process -Filter \"ProcessId=$($c.OwningProcess)\"; "
        "$q = Get-CimInstance Win32_Process -Filter \"ProcessId=$($p.ParentProcessId)\"; "
        "[pscustomobject]@{pid=$p.ProcessId; parent=$p.ParentProcessId; command=$p.CommandLine; "
        "created=$p.CreationDate.ToFileTimeUtc(); "
        "parent_created=$(if ($q) { $q.CreationDate.ToFileTimeUtc() } else { $null })} | ConvertTo-Json -Compress }")
    try:
        done = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                              capture_output=True, text=True, timeout=30,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return json.loads(done.stdout) if done.stdout.strip() else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def is_leftover(info):
    """A Krea ComfyUI of Maeve's own whose launching process is gone: nothing can use it or close it any more."""
    if not info or not info.get("pid"):
        return False
    command = str(info.get("command") or "").replace("/", "\\").casefold()
    ours = str(PORTABLE / "ComfyUI" / "main.py").replace("/", "\\").casefold() in command
    # The parent is gone, or its id now belongs to a newer process (Windows reuses ids).
    orphaned = info.get("parent_created") is None or info["parent_created"] > (info.get("created") or 0)
    return ours and orphaned


def end_leftover_comfy(port=8190):
    """End a leftover Krea ComfyUI holding the port (a job whose app was closed mid-picture). True if one ended.
    A ComfyUI some running Maeve job still owns, or anything else on the port, is never touched."""
    if not _port_open(port):
        return False
    info = _listener(port)
    if not is_leftover(info):
        return False
    subprocess.run(["taskkill", "/PID", str(int(info["pid"])), "/T", "/F"], capture_output=True, timeout=30,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    for _ in range(20):
        if not _port_open(port):
            return True
        time.sleep(0.5)
    return not _port_open(port)


@contextmanager
def local_comfy(output, *, required_models=KREA_MODELS, input_directory=None, check_cancelled=None,
                log_name="comfyui.log", custom_nodes=()):
    """custom_nodes: custom node folders to load (all others stay off), such as DEPTH_NODES for depth control."""
    app = PORTABLE / "ComfyUI"
    python = PORTABLE / "python_embeded/python.exe"
    for relative in required_models:
        model = app / "models" / relative
        if not model.is_file():
            raise FileNotFoundError(model)
    if _port_open() and not end_leftover_comfy():
        raise RuntimeError("Port 8190 is already in use. Close the existing ComfyUI session on that port.")
    command = [
        str(python), "-B", "-s", str(app / "main.py"), "--windows-standalone-build",
        "--listen", "127.0.0.1", "--port", "8190", "--disable-auto-launch",
        "--offline", "--disable-assets", "--disable-all-custom-nodes", "--enable-dynamic-vram",
        "--preview-method", "none", "--output-directory", str(output),
    ]
    if input_directory is not None:
        command.extend(("--input-directory", str(input_directory)))
    if custom_nodes:
        command.extend(("--whitelist-custom-nodes", *custom_nodes))
    env = dict(os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    with (output / log_name).open("w", encoding="utf-8") as log:
        server = subprocess.Popen(
            command, cwd=PORTABLE, env=env, stdout=log, stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        try:
            stats = wait_for_server(server, check_cancelled=check_cancelled)
            yield server, stats, command
        finally:
            if server.poll() is None:
                server.terminate()
                server.wait(timeout=15)


def render(server, output, seed, prompt=PROMPT, adapter=None, label=None, strength=0.8, *, size=(1024, 1024),
           source_image=None, denoise=1.0, check_cancelled=None, mask_image=None, extra_adapters=(),
           depth_image=None, depth_strength=1.0, sampling=None):
    workflow = graph(seed, prompt, adapter, label, strength, size=size, source_image=source_image,
                     denoise=denoise, mask_image=mask_image, extra_adapters=extra_adapters,
                     depth_image=depth_image, depth_strength=depth_strength, sampling=sampling)
    (output / f"workflow-{label or seed}.json").write_text(json.dumps(workflow, indent=2), encoding="utf-8")
    before = sample_memory()
    peaks = before.copy()
    start = time.perf_counter()
    if check_cancelled is not None:
        check_cancelled()
    job = request("/prompt", {"prompt": workflow})["prompt_id"]
    while time.perf_counter() - start < 600:
        if check_cancelled is not None:
            check_cancelled()
        if server.poll() is not None:
            raise RuntimeError(f"ComfyUI exited during generation with code {server.returncode}.")
        for key, value in sample_memory().items():
            peaks[key] = max(value, peaks[key])
        history = request(f"/history/{job}").get(job)
        if history:
            status = history["status"]
            if status["status_str"] != "success":
                raise RuntimeError(json.dumps(status["messages"], indent=2))
            images = history["outputs"]["9"]["images"]
            if len(images) != 1 or not (output / images[0]["filename"]).is_file():
                raise RuntimeError(f"Expected one saved image, got {images}")
            stamps = {event: details["timestamp"] for event, details in status["messages"]
                      if "timestamp" in details}
            return {
                "seed": seed,
                "adapter": adapter,
                "strength": strength if adapter else None,
                "image": images[0]["filename"],
                "elapsed_seconds": round(time.perf_counter() - start, 2),
                "execution_seconds": (stamps["execution_success"] - stamps["execution_start"]) / 1000,
                "baseline": before,
                "peak_sampled": peaks,
            }
        time.sleep(0.4)
    raise TimeoutError("ComfyUI exceeded ten minutes on this image.")


def read_adapter_step(file):
    header_size, = struct.unpack("<Q", file.read(8))
    if not 0 < header_size <= 10_000_000:
        raise ValueError(f"Invalid SafeTensors header size in {file.name}")
    metadata = json.loads(file.read(header_size)).get("__metadata__", {})
    return json.loads(metadata.get("training_info", "{}")).get("step")


def install_adapters(paths, app):
    model_dir = app / "models/loras"
    model_dir.mkdir(exist_ok=True)
    installed = []
    for path in paths:
        if path.suffix != ".safetensors":
            raise ValueError(f"Expected a .safetensors adapter: {path}")
        with path.open("rb") as file:
            step = read_adapter_step(file)
            file.seek(0)
            digest = file_digest(file, "sha256").hexdigest()
        filename = f"maeve-krea2-{digest[:16]}.safetensors"
        target = model_dir / filename
        if not target.is_file():
            shutil.copyfile(path, target)
        label = "pilot" if len(paths) == 1 else (f"step-{step}" if step is not None else digest[:8])
        if any(prior_label == label for _, prior_label in installed):
            raise ValueError(f"Duplicate adapter label {label}; use one checkpoint per step.")
        installed.append((filename, label))
    return installed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adapter", type=Path, action="append", help="Compare local Krea 2 LoRAs against Turbo.")
    parser.add_argument("--seed", type=int, action="append", help="Seed to use for every comparison.")
    parser.add_argument("--generalization", action="store_true", help="Also test a new setting and outfit.")
    parser.add_argument("--scene", choices=(*EVALUATION_PROMPTS, "cafe", "cafe-detailed", *PHYSIQUE_PROMPTS), action="append")
    parser.add_argument("--strength", type=float, default=0.8, help="LoRA strength for the comparison.")
    parser.add_argument("--skip-base", action="store_true", help="Reuse matching base renders from an earlier run.")
    args = parser.parse_args()
    if not args.adapter and (args.seed or args.generalization or args.scene or args.skip_base or args.strength != 0.8):
        parser.error("Comparison options require --adapter")
    if args.seed and (len(set(args.seed)) != len(args.seed) or not all(0 <= seed < 2**64 for seed in args.seed)):
        parser.error("--seed values must be unique unsigned 64-bit integers")
    if not 0.0 < args.strength <= 100.0:
        parser.error("--strength must be positive and at most 100")
    if args.scene and len(set(args.scene)) != len(args.scene):
        parser.error("--scene values must be unique")
    app = PORTABLE / "ComfyUI"
    runs = [(seed, PROMPT, None, None) for seed in (42, 43)]
    output_root = ROOT / "outputs/krea2-benchmark"
    if args.adapter:
        adapters = install_adapters(args.adapter, app)
        if not args.skip_base:
            adapters.insert(0, (None, "base"))
        prompts = EVALUATION_PROMPTS.copy()
        if args.scene:
            prompts.update(cafe=GENERALIZATION_PROMPT, **{"cafe-detailed": CAFE_IDENTITY_PROMPT})
            prompts.update(PHYSIQUE_PROMPTS)
            prompts = {scene: prompts[scene] for scene in args.scene}
        elif args.generalization:
            prompts["cafe"] = GENERALIZATION_PROMPT
        seeds = args.seed or [42]
        runs = [
            (seed, f"jaegerchar, {prompt}", adapter, f"{scene}-{label}" + (f"-seed-{seed}" if len(seeds) > 1 else ""))
            for scene, prompt in prompts.items()
            for seed in seeds
            for adapter, label in adapters
        ]
        output_root = ROOT / "outputs/krea2-pilot/comparisons"
    output = output_root / datetime.now().strftime("%Y%m%d-%H%M%S")
    output.mkdir(parents=True)
    print(f"Benchmark output: {output}", flush=True)
    with local_comfy(output) as (server, stats, command):
        report = {"server": stats, "command": command, "runs": []}
        for seed, prompt, adapter, label in runs:
            result = render(server, output, seed, prompt, adapter, label, args.strength)
            report["runs"].append(result)
            (output / "benchmark.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
            print(json.dumps(result), flush=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, KeyError, ValueError, struct.error) as error:
        sys.exit(str(error))
