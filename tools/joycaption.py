"""JoyCaption Pre-Alpha (2024-07-30a) captions for the LoRA trainer (Dec 12, the user picked it after a side-by-side
test against Maeve's own one-sentence captions and Generate prompt: outputs/caption-test/caption-comparison.md).

Run by runtime/krea2-training's Python, offline:  python -I tools/joycaption.py LIST.json OUT.json [MAX_TOKENS]
(Dec 12: Generate prompt in Maeve's chat uses it too, one picture at a time, with a higher MAX_TOKENS.)
LIST.json is a list of picture paths. OUT.json gets {path: caption}, rewritten after every picture, and a line
"caption N/M" is printed for each so the trainer can show progress.

Same pipeline as the model's Hugging Face Space: SigLIP so400m's second-to-last layer -> the two-layer image
adapter -> Llama 3.1 8B base, prompted with "A descriptive caption for this image:". Llama is loaded in 8-bit
(bitsandbytes) so the whole thing fits in about 10 GB of VRAM. Greedy decoding, so the same picture always gets the
same caption. Files: runtime/models/joycaption-pre-alpha (space/wpkklhc6/image_adapter.pt, siglip/, llama31-8b/).
"""

import json
import os
from pathlib import Path
import sys

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"

BASE = Path(__file__).resolve().parents[1] / "runtime" / "models" / "joycaption-pre-alpha"
PROMPT = "A descriptive caption for this image:\n"
MAX_NEW_TOKENS = 300


def files_ready(base=BASE):
    return ((base / "space/wpkklhc6/image_adapter.pt").is_file() and (base / "siglip/config.json").is_file()
            and (base / "llama31-8b/config.json").is_file())


def load():
    import torch
    from transformers import AutoModel, AutoModelForCausalLM, AutoProcessor, AutoTokenizer, BitsAndBytesConfig

    class ImageAdapter(torch.nn.Module):
        def __init__(self, input_features, output_features):
            super().__init__()
            self.linear1 = torch.nn.Linear(input_features, output_features)
            self.activation = torch.nn.GELU()
            self.linear2 = torch.nn.Linear(output_features, output_features)

        def forward(self, x):
            return self.linear2(self.activation(self.linear1(x)))

    processor = AutoProcessor.from_pretrained(BASE / "siglip")
    vision = AutoModel.from_pretrained(BASE / "siglip", dtype=torch.float16).vision_model.eval().to("cuda")
    tokenizer = AutoTokenizer.from_pretrained(BASE / "llama31-8b")
    # 8-bit needs about 10 GB; cards under 12 GB (the 8 GB laptop RTX 5060) load Llama in 4-bit (~6 GB) instead.
    small_card = torch.cuda.get_device_properties(0).total_memory < 12 * 1024 ** 3
    quantized = (BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_compute_dtype=torch.bfloat16, bnb_4bit_quant_type="nf4")
                 if small_card else BitsAndBytesConfig(load_in_8bit=True))
    text_model = AutoModelForCausalLM.from_pretrained(
        BASE / "llama31-8b", quantization_config=quantized,
        device_map={"": 0}, dtype=torch.bfloat16).eval()
    adapter = ImageAdapter(vision.config.hidden_size, text_model.config.hidden_size)
    adapter.load_state_dict(torch.load(BASE / "space/wpkklhc6/image_adapter.pt", map_location="cpu",
                                       weights_only=True))
    return processor, vision, tokenizer, text_model, adapter.eval().to("cuda")


def caption(models, path, max_new_tokens=MAX_NEW_TOKENS):
    import torch
    from PIL import Image

    processor, vision, tokenizer, text_model, adapter = models
    with torch.no_grad():
        pixels = processor(images=Image.open(path).convert("RGB"), return_tensors="pt").pixel_values
        pixels = pixels.to("cuda", torch.float16)
        grabbed = {}
        # hidden_states[-2] in the Space = the output of the second-to-last encoder layer (transformers 5 no longer
        # returns hidden_states from the bare vision model, so it is read with a hook).
        hook = vision.encoder.layers[-2].register_forward_hook(
            lambda _m, _i, out: grabbed.setdefault("x", out[0] if isinstance(out, tuple) else out))
        try:
            with torch.autocast("cuda", dtype=torch.bfloat16):
                vision(pixel_values=pixels)
                image = adapter(grabbed["x"].float()).to(torch.bfloat16)
        finally:
            hook.remove()
        prompt = tokenizer.encode(PROMPT, return_tensors="pt", add_special_tokens=False).to("cuda")
        embed = text_model.get_input_embeddings()
        bos = torch.tensor([[tokenizer.bos_token_id]], device="cuda")
        embeds = torch.cat([embed(bos), image, embed(prompt)], dim=1)
        ids = torch.cat([bos, torch.zeros((1, image.shape[1]), dtype=torch.long, device="cuda"), prompt], dim=1)
        out = text_model.generate(input_ids=ids, inputs_embeds=embeds, attention_mask=torch.ones_like(ids),
                                  max_new_tokens=max_new_tokens, do_sample=False, suppress_tokens=None,
                                  repetition_penalty=1.05 if max_new_tokens > MAX_NEW_TOKENS else None)
        if out.shape[1] > ids.shape[1]:
            out = out[:, ids.shape[1]:]
        return " ".join(tokenizer.batch_decode(out, skip_special_tokens=True)[0].split())


def main(list_file, out_file, max_tokens=None):
    max_new_tokens = int(max_tokens) if max_tokens else MAX_NEW_TOKENS
    pictures = json.loads(Path(list_file).read_text(encoding="utf-8"))
    out = Path(out_file)
    models = load()
    results = {}
    for index, path in enumerate(pictures):
        try:
            results[path] = caption(models, path, max_new_tokens)
        except Exception as error:  # noqa: BLE001  (one bad picture gets Maeve's own caption instead)
            print(f"failed {path}: {error}", file=sys.stderr, flush=True)
        out.write_text(json.dumps(results, indent=1, ensure_ascii=False), encoding="utf-8")
        print(f"caption {index + 1}/{len(pictures)}", flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:4])
