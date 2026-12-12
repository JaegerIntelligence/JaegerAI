"""Check or benchmark SVI 2.0 Pro in its isolated local ComfyUI runtime."""

import argparse
from contextlib import contextmanager
from datetime import datetime
from math import ceil
import json
import re
import os
from pathlib import Path
from secrets import randbits
import socket
import subprocess
import sys
from time import perf_counter, sleep
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener


ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
from maeve_appearance import PERSONAL, PROFESSIONAL, image_root_for, image_roots_for
from tools import krea2_benchmark as comfy
from tools.maeve_video import FFPROBE, REFERENCE, VIDEO_ROOT, conditioning_filter, digest, extract_frame, save_json


RUNTIME = ROOT / "runtime/svi"
PORT = 8191
HTTP = build_opener(ProxyHandler({}))
WIDTH, HEIGHT, FPS = 832, 480, 16
OVERLAP = 5
SHIFT, BOUNDARY, CFG = 5.0, .875, 4.0
SEED = 42
WAN_HIGH = "Wan2.2-I2V-A14B-HighNoise-Q4_K_M.gguf"
WAN_LOW = "Wan2.2-I2V-A14B-LowNoise-Q4_K_M.gguf"
LORA_HIGH = "SVI_v2_PRO_Wan2.2-I2V-A14B_HIGH_lora_rank_128_fp16.safetensors"
LORA_LOW = "SVI_v2_PRO_Wan2.2-I2V-A14B_LOW_lora_rank_128_fp16.safetensors"
ENCODER = "umt5-xxl-encoder-Q5_K_M.gguf"
VAE = "wan_2.1_vae.safetensors"
MAEVE_LOW = "_not_installed_.safetensors"
FRAMES_PER_SEGMENT, STEPS = 33, 20
# Fast mode: LightX2V 4-step distill LoRAs (found by name in models/loras), CFG 1, longer 81-frame pieces.
FAST_STEPS, FAST_CFG, FAST_SEGMENT = 4, 1.0, 81
MAX_SECONDS = 60
# Extra Wan 2.2 LoRAs the user added: (file in models/loras, "high"/"low"/"both" noise model, strength).
EXTRA_LORAS = (("SFW-22-H-e8.safetensors", "high", 1.0),)
BENCHMARK_APPEARANCE = (
    "Photoreal close-up of the same adult woman in the reference, dark wavy hair, "
    "and black sweater. Her cheek rests on her hand "
    "in a cozy pink-lit gaming room. The camera remains still. "
)
BENCHMARK_PROMPTS = (
    BENCHMARK_APPEARANCE + "She blinks softly and begins a small, affectionate smile.",
    BENCHMARK_APPEARANCE + "The same continuous take. She makes gentle eye contact with the camera and lets the smile settle.",
)
NEGATIVE_PROMPT = (
    "blurry face, smoothed freckles, distorted features, changing clothes, changing jewelry, "
    "camera jump, background jump, extra fingers, text, watermark"
)
BOOTSTRAP = """
import runpy
import sys

packages, application = sys.argv[1:3]
del sys.argv[1:3]
sys.path.insert(0, packages)
runpy.run_path(application, run_name="__main__")
"""


def fast_loras():
    """The installed LightX2V I2V 4-step LoRA pair (newest version), or None."""
    folder = RUNTIME / "models/loras"

    def pick(noise):
        found = sorted(p.name for p in folder.glob(f"*i2v*{noise}_noise*lightx2v*4step*.safetensors"))
        return found[-1] if found else None

    pair = pick("high"), pick("low")
    return pair if all(pair) else None


def extra_loras():
    return tuple(item for item in EXTRA_LORAS if (RUNTIME / "models/loras" / item[0]).is_file())


MODE_WORDS = re.compile(r"^\s*(fast|quick|quality|hq|high[- ]quality|slow)(?:\s+mode)?\b[\s,:;.-]*", re.I)
LENGTH_WORDS = re.compile(
    r"\b(?:(an?|one)|(\d{1,3}))[\s-]*(seconds?|secs?|s|minutes?|mins?)\b(?:\s+long)?[\s,;.]*", re.I)


def video_request(motion):
    """Read an optional leading mode ("fast", "quality") and a length ("20s", "10 seconds", "a minute")
    from the motion text. Returns (mode or None, seconds or None, motion without those words)."""
    motion = motion or ""
    mode = None
    if match := MODE_WORDS.match(motion):
        mode = "quality" if match.group(1).casefold() in ("quality", "hq", "high-quality", "high quality", "slow") \
            else "fast"
        motion = motion[match.end():]
    seconds = None
    if match := LENGTH_WORDS.search(motion):
        amount = 1 if match.group(1) else int(match.group(2))
        unit = match.group(3).casefold()
        if not (unit == "s" and match.group(1)):
            seconds = amount * (60 if unit.startswith("m") else 1)
            motion = (motion[:match.start()] + motion[match.end():]).strip()
            motion = re.sub(r"^(?:an?\s+)?(?:clip|video)\s+(?:of\s+)?", "", motion, flags=re.I)
    if seconds is not None:
        seconds = max(2, min(MAX_SECONDS, seconds))
    return mode, seconds, " ".join(motion.split())


def plan_segments(fast, seconds):
    """Frames per piece and how many pieces make the asked-for length (each new piece reuses OVERLAP frames)."""
    frames = FAST_SEGMENT if fast else FRAMES_PER_SEGMENT
    if seconds is None:
        return (frames,) * (1 if fast else 2)
    total, lengths = max(9, seconds * FPS + 1), [frames]
    while sum(lengths) - (len(lengths) - 1) * OVERLAP < total:
        missing = total - (sum(lengths) - (len(lengths) - 1) * OVERLAP) + OVERLAP
        lengths.append(min(frames, max(9, 4 * ceil((missing - 1) / 4) + 1)))
    if len(lengths) == 1 and total < frames:
        lengths = [max(9, 4 * ceil((total - 1) / 4) + 1)]
    return tuple(lengths)


def segment_lengths(frames, prompts):
    lengths = (frames,) * len(prompts) if isinstance(frames, int) else tuple(frames)
    if len(lengths) != len(prompts) or not lengths or any(n < 9 or n % 4 != 1 for n in lengths):
        raise ValueError("Provide one frame count of the form 4n+1, at least 9, for each SVI segment.")
    return lengths


def graph(image, frames, steps, *, prompts=BENCHMARK_PROMPTS, identity_low=None, seed=SEED,
          negative_prompt=NEGATIVE_PROMPT, fast=None, extras=(), cfg=CFG):
    lengths = segment_lengths(frames, prompts)
    nodes = {}

    def add(class_type, **inputs):
        node_id = str(len(nodes) + 1)
        nodes[node_id] = {"class_type": class_type, "inputs": inputs}
        return [node_id, 0]

    source = add("LoadImage", image=image)
    vae = add("VAELoader", vae_name=VAE)
    anchor = add("VAEEncode", pixels=source, vae=vae)
    encoder = add("CLIPLoaderGGUF", clip_name=ENCODER, type="wan")
    negative = add("CLIPTextEncode", clip=encoder, text=negative_prompt)
    models = []
    for noise, model, adapter in (("high", WAN_HIGH, LORA_HIGH), ("low", WAN_LOW, LORA_LOW)):
        unet = add("UnetLoaderGGUF", unet_name=model)
        patched = add("LoraLoaderModelOnly", model=unet, lora_name=adapter, strength_model=1.0)
        if fast:
            patched = add("LoraLoaderModelOnly", model=patched, lora_name=fast[0 if noise == "high" else 1],
                          strength_model=1.0)
        for name, which, strength in extras:
            if which in (noise, "both"):
                patched = add("LoraLoaderModelOnly", model=patched, lora_name=name, strength_model=strength)
        if model == WAN_LOW and identity_low:
            patched = add("LoraLoaderModelOnly", model=patched, lora_name=identity_low, strength_model=.65)
        models.append(add("ModelSamplingSD3", model=patched, shift=SHIFT))

    # The simple scheduler samples the shifted Wan training schedule.
    switch = ceil(steps * (1 - BOUNDARY / (SHIFT - (SHIFT - 1) * BOUNDARY)))
    previous = None
    decoded = []
    for index, (prompt, length) in enumerate(zip(prompts, lengths)):
        if identity_low:
            prompt = f"jaegerchar, {prompt}"
        positive = add("CLIPTextEncode", clip=encoder, text=prompt)
        motion = {"prev_samples": previous} if previous else {}
        condition, _ = add(
            "WanImageToVideoSVIPro", positive=positive, negative=negative, length=length,
            anchor_samples=anchor, motion_latent_count=1, **motion,
        )
        sampling = {
            "noise_seed": seed + index, "steps": steps, "cfg": cfg, "sampler_name": "euler",
            "scheduler": "simple", "positive": [condition, 0], "negative": [condition, 1],
        }
        noisy = add("KSamplerAdvanced", model=models[0], add_noise="enable", start_at_step=0,
                    end_at_step=switch, return_with_leftover_noise="enable", latent_image=[condition, 2], **sampling)
        previous = add("KSamplerAdvanced", model=models[1], add_noise="disable", start_at_step=switch,
                       end_at_step=steps, return_with_leftover_noise="disable", latent_image=noisy, **sampling)
        decoded.append(add("VAEDecodeTiled", samples=previous, vae=vae, tile_size=384, overlap=64,
                           temporal_size=32, temporal_overlap=8))
    joined = decoded[0]
    for segment in decoded[1:]:
        node_id, _ = add("ImageBatchExtendWithOverlap", source_images=joined, new_images=segment,
                         overlap=OVERLAP, overlap_side="new_images", overlap_mode="cut")
        joined = [node_id, 2]
    video = add("CreateVideo", images=joined, fps=float(FPS))
    saved, _ = add("SaveVideo", video=video, filename_prefix="maeve-svi-pro", format="mp4")
    return nodes, saved


def request(path, payload=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    query = Request(f"http://127.0.0.1:{PORT}{path}", data=data, headers={"Content-Type": "application/json"})
    try:
        with HTTP.open(query, timeout=10) as response:
            return json.load(response)
    except HTTPError as error:
        raise RuntimeError(f"ComfyUI {path} returned HTTP {error.code}: {error.read().decode()}") from error


@contextmanager
def local_svi(output, input_directory, *, cpu, check_cancelled=None):
    with socket.socket() as probe:
        probe.settimeout(1)
        if probe.connect_ex(("127.0.0.1", PORT)) == 0:
            raise RuntimeError(f"Port {PORT} is already in use.")
    portable = comfy.PORTABLE
    command = [
        str(portable / "python_embeded/python.exe"), "-B", "-s", "-c", BOOTSTRAP,
        str(RUNTIME / "python-packages"), str(portable / "ComfyUI/main.py"),
        "--base-directory", str(RUNTIME), "--listen", "127.0.0.1", "--port", str(PORT),
        "--offline", "--disable-assets", "--disable-auto-launch", "--preview-method", "none",
        "--disable-all-custom-nodes", "--whitelist-custom-nodes", "ComfyUI-GGUF", "ComfyUI-KJNodes",
        "--input-directory", str(input_directory), "--output-directory", str(output),
    ]
    command.extend(("--cpu",) if cpu else ("--disable-dynamic-vram", "--lowvram", "--reserve-vram", "1.0"))
    env = dict(os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    log_path = output / "comfyui.log"
    with log_path.open("w", encoding="utf-8") as log:
        server = subprocess.Popen(command, cwd=portable, env=env, stdout=log, stderr=subprocess.STDOUT,
                                  creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            for _ in range(120):
                if check_cancelled:
                    check_cancelled()
                if server.poll() is not None:
                    raise RuntimeError(f"ComfyUI exited with code {server.returncode}. See {log_path}.")
                try:
                    stats = request("/system_stats")
                    break
                except (URLError, TimeoutError):
                    sleep(.5)
            else:
                raise RuntimeError(f"ComfyUI did not become ready. See {log_path}.")
            yield server, stats
        finally:
            if server.poll() is None:
                server.terminate()
                server.wait(timeout=15)


def check_graph(workflow, *, check_choices):
    schema = request("/object_info")
    for node_id, node in workflow.items():
        kind = node["class_type"]
        if kind not in schema:
            raise RuntimeError(f"The isolated ComfyUI runtime did not load {kind}.")
        spec = schema[kind]["input"]
        required, optional = spec.get("required", {}), spec.get("optional", {})
        inputs = node["inputs"]
        missing = required.keys() - inputs.keys()
        unexpected = inputs.keys() - (required.keys() | optional.keys())
        if missing or unexpected:
            raise RuntimeError(f"{node_id} {kind} inputs differ from its schema. Missing {missing}, unexpected {unexpected}.")
        for field, value in inputs.items():
            choices = (required | optional)[field][0]
            if check_choices and isinstance(choices, list) and value not in choices:
                raise RuntimeError(f"{kind} did not find {value} for {field}.")


def render(server, workflow, saved_id, output, expected_frames, *, check_cancelled=None, timeout=1800):
    start = perf_counter()
    before = comfy.sample_memory()
    peak = before.copy()
    if check_cancelled:
        check_cancelled()
    job = request("/prompt", {"prompt": workflow})["prompt_id"]
    print(f"Queued SVI Pro {job}. See {output / 'comfyui.log'}.", flush=True)
    while perf_counter() - start < timeout:
        if check_cancelled:
            check_cancelled()
        if server.poll() is not None:
            raise RuntimeError(f"ComfyUI exited during sampling with code {server.returncode}.")
        for key, value in comfy.sample_memory().items():
            peak[key] = max(peak[key], value)
        result = request(f"/history/{job}").get(job)
        if result:
            if result["status"]["status_str"] != "success":
                raise RuntimeError(json.dumps(result["status"]["messages"], indent=2))
            files = result["outputs"][saved_id]["images"]
            if len(files) != 1:
                raise RuntimeError("Expected one SVI Pro MP4.")
            file = files[0]
            clip = (output / file["subfolder"] / file["filename"]).resolve()
            if clip.parent != output.resolve() or clip.suffix.lower() != ".mp4":
                raise RuntimeError(f"Unexpected video path from ComfyUI: {clip}")
            stream, = json.loads(subprocess.check_output([
                str(FFPROBE), "-v", "error", "-select_streams", "v:0", "-count_frames", "-show_entries",
                "stream=width,height,avg_frame_rate,nb_read_frames,duration,codec_name", "-of", "json", str(clip),
            ], timeout=60, text=True, creationflags=subprocess.CREATE_NO_WINDOW))["streams"]
            if (stream["width"], stream["height"], stream["avg_frame_rate"], int(stream["nb_read_frames"])) != (
                WIDTH, HEIGHT, f"{FPS}/1", expected_frames,
            ):
                raise RuntimeError(f"Unexpected video stream: {stream}")
            return {"prompt_id": job, "clip": clip.name, "stream": stream, "baseline": before,
                    "peak_sampled": peak, "elapsed_seconds": round(perf_counter() - start, 2)}
        sleep(.8)
    raise TimeoutError(f"The SVI Pro render exceeded {timeout / 60:g} minutes.")


def require_runtime():
    manifest = json.loads((RUNTIME / "weights.json").read_text(encoding="utf-8"))
    if len(manifest) != 6:
        raise ValueError("The SVI Pro weight manifest must contain its six verified model files.")
    for item in manifest:
        path = RUNTIME / item["destination"]
        if not path.is_file() or path.stat().st_size != item["bytes"]:
            raise FileNotFoundError(f"Missing or incomplete SVI weight: {path}")
    for directory in ("custom_nodes/ComfyUI-GGUF", "custom_nodes/ComfyUI-KJNodes", "python-packages/gguf"):
        if not (RUNTIME / directory).is_dir():
            raise FileNotFoundError(f"The SVI Pro runtime is missing {directory}.")


def available():
    try:
        require_runtime()
    except (OSError, ValueError, KeyError):
        return False
    return True


def prepare_workflow(source, output, frames, steps, *, prompts=BENCHMARK_PROMPTS, identity_low=None,
                     seed=SEED, negative_prompt=NEGATIVE_PROMPT, preserve_framing=False, fast=None, extras=(),
                     cfg=CFG):
    inputs = output / "input"
    inputs.mkdir(parents=True, exist_ok=True)
    prepared = inputs / "photo.png"
    extract_frame(source, prepared, conditioning_filter(WIDTH, HEIGHT, preserve_framing=preserve_framing))
    workflow, saved = graph(prepared.name, frames, steps, prompts=prompts, identity_low=identity_low, seed=seed,
                            negative_prompt=negative_prompt, fast=fast, extras=extras, cfg=cfg)
    save_json(output / "workflow.json", workflow)
    return inputs, workflow, saved


def run_clip(source, output, frames, steps, *, prompts=BENCHMARK_PROMPTS, identity_low=None,
             seed=SEED, check_cancelled=None, negative_prompt=NEGATIVE_PROMPT, timeout=1800, preserve_framing=False,
             fast=None, extras=(), cfg=CFG):
    lengths = segment_lengths(frames, prompts)
    expected_frames = sum(lengths) - (len(lengths) - 1) * OVERLAP
    require_runtime()
    reference_hash = digest(source)
    inputs, workflow, saved = prepare_workflow(source, output, lengths, steps, prompts=prompts,
                                               identity_low=identity_low, seed=seed, negative_prompt=negative_prompt,
                                               preserve_framing=preserve_framing, fast=fast, extras=extras, cfg=cfg)
    if check_cancelled:
        check_cancelled()
    memory = subprocess.check_output(
        ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
        text=True, timeout=5, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    free_vram = int(memory.splitlines()[0])
    with local_svi(output, inputs, cpu=False, check_cancelled=check_cancelled) as (server, stats):
        check_graph(workflow, check_choices=True)
        result = render(server, workflow, saved, output, expected_frames, check_cancelled=check_cancelled,
                        timeout=timeout)
    result.update({
        "backend": "svi-2.0-pro", "source": str(source.relative_to(ROOT)) if source.is_relative_to(ROOT) else str(source),
        "source_sha256": reference_hash, "conditioning_image": "input/photo.png",
        "preserve_framing": preserve_framing,
        "segment_frames": frames, "overlap_frames": OVERLAP, "steps": steps, "seed": seed,
        "free_vram_mib_before_loading": free_vram,
        "comfyui_version": stats["system"]["comfyui_version"], "identity_lora": identity_low,
        "fast_loras": list(fast or ()), "cfg": cfg, "extra_loras": [list(item) for item in extras],
    })
    return result


def generate_clip(source, motion, check_cancelled, *, output_root=None, preserve_framing=False,
                  use_maeve_identity=None, seed=None, output=None):
    """Animate the source, inferring Maeve's identity from its path unless explicitly set. seed None is random;
    output is an exact job folder to use (Maeve Studio's Video tab) instead of a new one under output_root."""
    root = VIDEO_ROOT if output_root is None else output_root
    output = Path(output) if output is not None else root / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    continuity = "Photoreal video of the reference. Keep the same subject, appearance, clothes, setting, and lighting. "
    mode, seconds, motion = video_request(motion)
    fast = fast_loras() if mode == "fast" else None
    if mode == "fast" and fast is None:
        raise RuntimeError("Fast video needs the LightX2V 4-step LoRAs in runtime/svi/models/loras.")
    action = motion or "Small natural movements. The camera remains steady."
    frames = plan_segments(bool(fast), seconds)
    pieces = len(frames)
    prompts = (continuity + action,) + (continuity + "Continue the same shot smoothly. " + action,) * (pieces - 1)
    steps, cfg = (FAST_STEPS, FAST_CFG) if fast else (STEPS, CFG)
    timeout = max(1800, pieces * (420 if fast else 600))
    if use_maeve_identity is None:
        use_maeve_identity = source.is_relative_to(REFERENCE.parent) or any(
            source.is_relative_to(root) for profile in (PERSONAL, PROFESSIONAL) for root in image_roots_for(profile)
        )
    identity = MAEVE_LOW if use_maeve_identity and (RUNTIME / "models/loras" / MAEVE_LOW).is_file() else None
    try:
        result = run_clip(source, output, frames, steps, prompts=prompts,
                          identity_low=identity, seed=randbits(32) if seed is None else int(seed) % 2 ** 32,
                          check_cancelled=check_cancelled,
                          preserve_framing=preserve_framing, fast=fast, extras=extra_loras(), cfg=cfg,
                          timeout=timeout)
        check_cancelled()
        clip = output / result["clip"]
        extract_frame(clip, output / "poster.png", "scale=320:-2:flags=lanczos")
        check_cancelled()
        result.update({"poster": "poster.png", "motion_prompt": motion, "mode": "fast" if fast else "quality",
                       "asked_seconds": seconds})
        save_json(output / "clip.json", result)
        return clip
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as error:
        check_cancelled()
        raise RuntimeError(f"{error} Video job folder: {output}") from error


def main():
    from maeve import inference_slot, release_ollama_gpu

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Load the isolated nodes on CPU and validate graph inputs.")
    parser.add_argument("--frames", type=int, default=FRAMES_PER_SEGMENT, help="Frames per segment, of the form 4n+1.")
    parser.add_argument("--steps", type=int, default=STEPS)
    parser.add_argument("--identity-low", help="A low-noise Wan identity adapter filename in the isolated LoRA directory.")
    args = parser.parse_args()
    if args.frames < 9 or args.frames % 4 != 1 or args.steps < 4:
        parser.error("Use at least 9 frames per segment in increments of 4 and at least 4 sampling steps.")
    if args.identity_low:
        lora = Path(args.identity_low)
        if lora.name != args.identity_low or lora.suffix != ".safetensors" or not (
            RUNTIME / "models/loras" / lora
        ).is_file():
            parser.error("Choose a .safetensors filename from runtime/svi/models/loras.")
    if args.check:
        output = ROOT / "data/svi/preflight"
        inputs, workflow, _ = prepare_workflow(REFERENCE, output, args.frames, args.steps, identity_low=args.identity_low)
        with local_svi(output, inputs, cpu=True) as (_, stats):
            check_graph(workflow, check_choices=False)
        save_json(output / "check.json", {"validated_nodes": len(workflow), "comfyui_version": stats["system"]["comfyui_version"]})
        print(f"Validated {len(workflow)} SVI Pro nodes on CPU. See {output}.", flush=True)
        return
    output = ROOT / "outputs/svi-pro-benchmark" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    with inference_slot():
        release_ollama_gpu()
        result = run_clip(REFERENCE, output, args.frames, args.steps, identity_low=args.identity_low)
    save_json(output / "benchmark.json", result)
    print(f"Verified {result['stream']['nb_read_frames']} frames. Clip: {output / result['clip']}", flush=True)


# The tray icon (maeve_tray.py) shows "Making a video" while a clip renders, wherever it was started from.
try:
    import functools as _functools
    import maeve_activity as _activity

    _plain_generate_clip = generate_clip

    @_functools.wraps(_plain_generate_clip)
    def generate_clip(*args, **kwargs):
        with _activity.doing("video"):
            return _plain_generate_clip(*args, **kwargs)
except ImportError:
    pass


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
