"""Portrait candidates for the Pictures tab's Character picker icons (2026-12-09).

Each character is drawn with "The user's Mix" (custom/picture-presets.json) with that character in place of Maeve,
the same two seeds for everyone, square, into outputs/character-icons/<id>-1.png and -2.png. Candidates only:
an icon is used once the user approves it and it is copied to assets/studio3d/characters/<id>.png.

    python tools/character_portraits.py maeve harin izumi shadowheart [desire]
    python tools/character_portraits.py --look game --as shadowheart-both shadowheart

--look picks one of a character's looks (maeve_picture_studio.LOOKS; default its first). --as names the files
(<name>-1.png, -2.png, <name>.json) so earlier candidates are kept.
"""

from pathlib import Path
import json
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import maeve  # noqa: E402
import maeve_picture_studio as studio  # noqa: E402
from tools import krea2_benchmark as krea  # noqa: E402

OUT = ROOT / "outputs/character-icons"
SEEDS = (424242, 777001)
SCENE = ("Head-and-shoulders facial portrait of her looking straight at the camera, calm natural expression, "
         "wearing her usual outfit, soft even studio lighting, plain neutral grey studio backdrop, sharp focus on the face")


def main(ids, look="", name=""):
    mix = next(p for p in studio.presets() if p["name"] == "The user's Mix")
    OUT.mkdir(parents=True, exist_ok=True)
    work = OUT / ".work"
    work.mkdir(exist_ok=True)
    jobs = []
    for character in ids:
        settings = studio.clean_settings({**mix, "character": character, "look": look, "character_strength": 1.0,
                                          "width": 1024, "height": 1024, "count": 1})
        if settings["character"] != character:
            raise SystemExit(f"{character}: its LoRA isn't installed.")
        adapter, strength = studio._character(settings)
        jobs.append((name or character, studio.character_prompt(SCENE, None, character, settings["look"]), adapter, strength,
                     studio._adapters(settings, None),
                     {key: settings[key] for key in ("steps", "cfg", "sampler", "scheduler", "negative")}))
    with maeve.inference_slot():
        maeve.release_ollama_gpu()
        with krea.local_comfy(work, log_name="comfyui-portraits.log") as (server, _, _):
            for character, prompt, adapter, strength, adapters, sampling in jobs:
                for index, seed in enumerate(SEEDS, 1):
                    result = krea.render(server, work, seed, prompt, adapter, label=f"{character}-{index}",
                                         strength=strength, size=(1024, 1024), extra_adapters=adapters,
                                         sampling=sampling)
                    target = OUT / f"{character}-{index}.png"
                    (work / result["image"]).replace(target)
                    print(target, flush=True)
                (OUT / f"{character}.json").write_text(json.dumps(
                    {"character": character, "look": look, "prompt": prompt, "adapter": adapter, "strength": strength,
                     "adapters": adapters, "seeds": SEEDS, "sampling": sampling, "size": [1024, 1024],
                     "from": "The user's Mix with the character in place of Maeve"}, indent=2) + "\n", encoding="utf-8")
    shutil.copyfile(work / "comfyui-portraits.log", OUT / f"comfyui-{'-'.join(ids)}.log")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("ids", nargs="*", default=["maeve", "harin", "izumi", "shadowheart"])
    parser.add_argument("--look", default="")
    parser.add_argument("--as", dest="name", default="")
    args = parser.parse_args()
    if args.name and len(args.ids) != 1:
        raise SystemExit("--as names the files of one character.")
    main(args.ids, args.look, args.name)
