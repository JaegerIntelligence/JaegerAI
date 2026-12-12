"""Review and install current-tag Maeve chat model updates by content digest."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from contextlib import contextmanager
from dataclasses import dataclass, field
from hashlib import file_digest, sha256
import json
import msvcrt
import os
from pathlib import Path
import re
from shutil import disk_usage
import stat
from tempfile import NamedTemporaryFile, TemporaryDirectory
from time import monotonic
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from maeve_ollama import model_store


ROOT = Path(__file__).resolve().parent
CHAT_REPOSITORY = "HauhauCS/Qwen3.5-35B-A3B-Uncensored-HauhauCS-Aggressive"
CHAT_TAG = "Q4_K_M"
CHAT_MODEL = f"hf.co/{CHAT_REPOSITORY}:{CHAT_TAG}"
PUBLISHER_URL = f"https://huggingface.co/{CHAT_REPOSITORY}"
REGISTRY_URL = f"https://huggingface.co/v2/{CHAT_REPOSITORY}"
MANIFEST_MEDIA = "application/vnd.docker.distribution.manifest.v2+json"
CONFIG_MEDIA = "application/vnd.docker.container.image.v1+json"
WEIGHT_MEDIA = "application/vnd.ollama.image.model"
PROJECTOR_MEDIA = "application/vnd.ollama.image.projector"
DIGEST = re.compile(r"sha256:([a-f0-9]{64})\Z")
MAX_MANIFEST_BYTES = 64 * 1024
MAX_LAYER_BYTES = {CONFIG_MEDIA: 64 * 1024, WEIGHT_MEDIA: 25_000_000_000, PROJECTOR_MEDIA: 2_000_000_000}
TABLE_TITLE = "Maeve chat model"
MIB = 1024 * 1024


class ModelUpdateError(RuntimeError):
    """The installed or published model could not be verified."""


class RegistryRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        host = (target.hostname or "").lower()
        if (target.scheme != "https" or target.username is not None or target.password is not None
                or target.port not in (None, 443)
                or not (host == "huggingface.co" or host.endswith((".hf.co", ".huggingface.co")))):
            raise ModelUpdateError("The model registry redirected to an unexpected host.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


REGISTRY = build_opener(RegistryRedirects())


@dataclass(frozen=True)
class Layer:
    digest: str
    media_type: str
    size: int

    @property
    def blob_name(self):
        return self.digest.replace(":", "-", 1)

    @property
    def label(self):
        return {CONFIG_MEDIA: "model settings", WEIGHT_MEDIA: "chat weights", PROJECTOR_MEDIA: "vision projector"}[
            self.media_type
        ]


@dataclass(frozen=True)
class Manifest:
    data: bytes = field(repr=False)
    digest: str
    layers: tuple[Layer, ...]

    @property
    def size(self):
        return sum(layer.size for layer in self.layers)


@dataclass(frozen=True)
class ModelUpdate:
    title: str
    source: str
    version: str
    details: tuple[str, ...]
    can_install: bool = False
    terms: tuple[str, ...] = ()
    source_url: str = ""
    download_bytes: int = 0
    _installed: Manifest | None = field(default=None, repr=False)
    _available: Manifest | None = field(default=None, repr=False)


def _size_text(size):
    return f"{size / 1_000_000_000:.2f} GB" if size >= 100_000_000 else f"{size:,} bytes"


def _store():
    return model_store()


def _tag_path(store, name, version="manifests-v2"):
    host, owner, model_and_tag = name.split("/")
    model, tag = model_and_tag.rsplit(":", 1)
    return store / version / host / owner / model / tag


def _alias(store, kind, digest):
    name = f"maeve-chat-{kind}:{digest}"
    return name, _tag_path(store, f"ollama.com/library/{name}")


def _check_directory(path, *, create=False):
    for folder in (*reversed(path.parents), path):
        if create:
            folder.mkdir(exist_ok=True)
        info = folder.lstat()
        if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ModelUpdateError("The model store contains an unsupported linked directory.")


def _file_size(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise ModelUpdateError("The model store contains an unsupported linked file.")
    return info.st_size


def _read_small(path):
    if _file_size(path) > MAX_MANIFEST_BYTES:
        raise ModelUpdateError("The model manifest is too large.")
    with path.open("rb") as stream:
        return stream.read(MAX_MANIFEST_BYTES + 1)


def _parse_manifest(content):
    try:
        if len(content) > MAX_MANIFEST_BYTES:
            raise ValueError
        metadata = json.loads(content)
        if set(metadata) != {"schemaVersion", "mediaType", "config", "layers"}:
            raise ValueError
        if metadata["schemaVersion"] != 2 or metadata["mediaType"] != MANIFEST_MEDIA:
            raise ValueError
        descriptors = [metadata["config"], *metadata["layers"]]
        if len(descriptors) != 3:
            raise ValueError
        kinds = [descriptor["mediaType"] for descriptor in descriptors]
        if kinds[0] != CONFIG_MEDIA or set(kinds) != set(MAX_LAYER_BYTES):
            raise ValueError
        layers = []
        for descriptor in descriptors:
            kind = descriptor["mediaType"]
            size = descriptor["size"]
            digest = descriptor["digest"]
            if (set(descriptor) != {"digest", "mediaType", "size"} or not DIGEST.fullmatch(digest)
                    or type(size) is not int or not 0 < size <= MAX_LAYER_BYTES[kind]):
                raise ValueError
            layers.append(Layer(digest, kind, size))
        if len({layer.digest for layer in layers}) != len(layers):
            raise ValueError
    except (KeyError, TypeError, ValueError) as error:
        raise ModelUpdateError("The model uses a manifest format this updater does not support.") from error
    return Manifest(content, sha256(content).hexdigest(), tuple(layers))


def _installed_manifest(store):
    for version in ("manifests-v2", "manifests"):
        path = _tag_path(store, CHAT_MODEL, version)
        try:
            _check_directory(path.parent)
            return path, _parse_manifest(_read_small(path))
        except FileNotFoundError:
            continue
    raise ModelUpdateError("The configured chat model was not found in this Ollama model store.")


def _published_manifest():
    request = Request(f"{REGISTRY_URL}/manifests/{CHAT_TAG}", headers={
        "Accept": MANIFEST_MEDIA, "Accept-Encoding": "identity", "User-Agent": "MaeveHub model updates",
    })
    with REGISTRY.open(request, timeout=12) as response:
        return _parse_manifest(response.read(MAX_MANIFEST_BYTES + 1))


def _missing_layers(store, manifest):
    blobs = store / "blobs"
    _check_directory(blobs)
    missing = []
    for layer in manifest.layers:
        try:
            size = _file_size(blobs / layer.blob_name)
        except FileNotFoundError:
            missing.append(layer)
            continue
        if size != layer.size:
            raise ModelUpdateError("A local Ollama blob has an unexpected size. Check the model store before updating.")
    return tuple(missing)


def _chat_model_update():
    from maeve import MODEL

    source = "Hugging Face · HauhauCS"
    if MODEL.casefold() != CHAT_MODEL.casefold():
        return ModelUpdate(TABLE_TITLE, "Ollama", "Custom chat model", (
            f"Configured model {MODEL}.", "Automatic updates cover Maeve’s bundled Ollama model tag.",
        ))
    store = _store()
    try:
        path, installed = _installed_manifest(store)
        if _missing_layers(store, installed):
            raise ModelUpdateError("Files are missing from the installed model.")
    except (ModelUpdateError, OSError) as error:
        return ModelUpdate(TABLE_TITLE, source, "Local model unavailable", (str(error),), source_url=PUBLISHER_URL)
    installed_details = (f"{CHAT_TAG} · {_size_text(installed.size)} installed",
                         f"Installed model manifest {installed.digest}")
    try:
        available = _published_manifest()
        missing = _missing_layers(store, available)
    except (ModelUpdateError, OSError, ValueError):
        return ModelUpdate(TABLE_TITLE, source, "Publisher check unavailable",
                           installed_details + ("Refresh to retry the metadata check.",), source_url=PUBLISHER_URL)
    if not missing and installed.digest == available.digest:
        return ModelUpdate(TABLE_TITLE, source, "Up to date", installed_details, source_url=PUBLISHER_URL)
    if _tag_path(store, CHAT_MODEL) != path:
        return ModelUpdate(TABLE_TITLE, source, "Older Ollama store", installed_details + (
            "An upstream revision is available. Update Ollama before installing this model revision through the Hub.",
        ), source_url=PUBLISHER_URL)
    pending_bytes = sum(layer.size for layer in missing)
    return ModelUpdate(TABLE_TITLE, source, "Update available", installed_details + (
        f"Published model manifest {available.digest}",
        f"Download {_size_text(pending_bytes)}.",
        "Uses the installed chat tag after verification and keeps the previous model under a backup tag.",
    ), can_install=True, source_url=PUBLISHER_URL, download_bytes=pending_bytes,
                       _installed=installed, _available=available)


def _local_model(title, source, version, files, explanation, source_url=""):
    sizes = tuple(path.stat().st_size if path.is_file() else 0 for path in files)
    present = sum(size > 0 for size in sizes)
    if present == len(files):
        status = f"{version} · installed"
    elif present:
        status = f"{version} · incomplete"
    else:
        status = f"{version} · missing"
    return ModelUpdate(title, source, status, (f"{present} of {len(files)} files · {_size_text(sum(sizes))}",
                                               explanation), source_url=source_url)


def list_maeve_model_updates():
    """Scan the active chat tag without weights and inventory pinned media models."""
    from maeve import IMAGE_ADAPTER
    from tools import krea2_benchmark as krea, svi_pro_benchmark as svi
    from tools import pocket_speech

    media = krea.PORTABLE / "ComfyUI/models"
    video = svi.RUNTIME / "models"
    pinned_svi = (video / "unet" / svi.WAN_HIGH, video / "unet" / svi.WAN_LOW,
                  video / "loras" / svi.LORA_HIGH, video / "loras" / svi.LORA_LOW,
                  video / "text_encoders" / svi.ENCODER, video / "vae" / svi.VAE)
    voice_cache = pocket_speech.RUNTIME / "pocket-cache/hub/models--kyutai--pocket-tts-without-voice-cloning"
    english = tuple(voice_cache.glob("snapshots/*/languages/english_2026-04/model.safetensors"))
    voice_weights = next((path for path in english if path.is_file()), voice_cache / "missing-english-model")
    return (
        _chat_model_update(),
        _local_model("Image generation", "Comfy-Org", "Krea 2 Turbo FP8",
                     tuple(media / name for name in krea.KREA_MODELS),
                     "Maeve uses this tested image pipeline with its matching encoder and VAE.",
                     "https://huggingface.co/Comfy-Org/Krea-2"),
        _local_model("Video generation", "Stable Video Infinity", "SVI 2.0 Pro",
                     pinned_svi, "The six pinned parts are updated together after workflow and likeness testing.",
                     "https://github.com/vita-epfl/Stable-Video-Infinity/tree/svi_wan22"),
        _local_model("Offline voice model", "Kyutai", "Pocket TTS English April 2026", (voice_weights,),
                     "Maeve’s speech presets use the tested English pack stored in the local cache.",
                     "https://huggingface.co/kyutai/pocket-tts-without-voice-cloning"),
        _local_model("Maeve image identity", "Locally trained", "Krea 2 · step 1,000",
                     (media / "loras" / IMAGE_ADAPTER,), "Project-trained LoRA with no publisher update feed."),
        _local_model("Maeve video identity", "Locally trained", "Wan 2.2 · step 390",
                     (video / "loras" / svi.MAEVE_LOW,), "Project-trained LoRA with no publisher update feed."),
    )


def _download_layer(layer, stage, transferred, total, report):
    request = Request(f"{REGISTRY_URL}/blobs/{layer.digest}", headers={
        "Accept-Encoding": "identity", "User-Agent": "MaeveHub model updates",
    })
    digest = sha256()
    size = 0
    next_report = 0
    with REGISTRY.open(request, timeout=30) as response, stage.open("xb") as output:
        if response.status != 200:
            raise ModelUpdateError("The model registry did not return the requested blob.")
        content_length = response.headers.get("Content-Length")
        if content_length is not None and content_length != str(layer.size):
            raise ModelUpdateError("The model registry returned an unexpected download size.")
        while block := response.read(MIB):
            size += len(block)
            if size > layer.size:
                raise ModelUpdateError("The download exceeded the approved model size.")
            digest.update(block)
            output.write(block)
            if monotonic() >= next_report:
                report(f"Downloading {layer.label} · {100 * (transferred + size) // total}%")
                next_report = monotonic() + 1
        if size != layer.size or f"sha256:{digest.hexdigest()}" != layer.digest:
            raise ModelUpdateError("The downloaded model file did not match its reviewed checksum.")
        output.flush()
        os.fsync(output.fileno())


def _verify_blobs(store, manifest, already_verified, report):
    for layer in manifest.layers:
        path = store / "blobs" / layer.blob_name
        if _file_size(path) != layer.size:
            raise ModelUpdateError("A model file changed before activation.")
        if layer.digest not in already_verified:
            report(f"Verifying local {layer.label}…")
            with path.open("rb") as handle:
                digest = file_digest(handle, "sha256").hexdigest()
            if f"sha256:{digest}" != layer.digest:
                raise ModelUpdateError("A local model blob did not match its reviewed checksum.")


def _write_manifest(path, manifest, *, expected=None):
    _check_directory(path.parent, create=True)
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=".maeve-manifest-", delete=False) as staged:
            temporary = Path(staged.name)
            staged.write(manifest.data)
            staged.flush()
            os.fsync(staged.fileno())
        try:
            existing = _read_small(path)
        except FileNotFoundError:
            if expected is not None:
                raise ModelUpdateError("The installed model tag disappeared. Refresh before trying again.")
            # On Windows rename refuses to overwrite a path supplied by another process.
            os.rename(temporary, path)
        else:
            if expected is not None and existing != expected.data:
                raise ModelUpdateError("A model tag changed during review. Refresh before trying again.")
            if existing == manifest.data:
                return
            if expected is None:
                raise ModelUpdateError("A model tag changed during review. Refresh before trying again.")
            os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _check_ollama_model(maeve, name, manifest):
    entries = maeve.request("/api/tags", timeout=30).get("models", ())
    if not any(item.get("name", "").casefold() == name.casefold()
               and item.get("digest") in (manifest.digest, f"sha256:{manifest.digest}")
               and not (item.get("remote_host") or item.get("remote_model")) for item in entries):
        raise ModelUpdateError("Ollama did not confirm the reviewed local model revision.")
    data = maeve.request("/api/show", {"model": name}, timeout=30)
    if (data.get("remote_host") or data.get("remote_model")
            or "completion" not in data.get("capabilities", ())
            or "vision" not in data.get("capabilities", ())
            or data.get("details", {}).get("family") != "qwen35moe"
            or data.get("details", {}).get("quantization_level", "").casefold() != CHAT_TAG.casefold()):
        raise ModelUpdateError("Ollama could not verify the expected local Qwen chat and vision capabilities.")


def _activate_model(maeve, store, path, installed, candidate, report):
    new_name, new_path = _alias(store, "candidate", candidate.digest)
    _write_manifest(store / "blobs" / f"sha256-{candidate.digest}", candidate)
    _write_manifest(new_path, candidate)
    try:
        report("Checking the model revision with local Ollama…")
        _check_ollama_model(maeve, new_name, candidate)
        if _read_small(path) != installed.data:
            raise ModelUpdateError("The installed model changed. Refresh before trying again.")
        backup_name, backup_path = _alias(store, "backup", installed.digest)
        _write_manifest(store / "blobs" / f"sha256-{installed.digest}", installed)
        _write_manifest(backup_path, installed)
        _check_ollama_model(maeve, backup_name, installed)
        maeve.release_ollama_gpu()
        _write_manifest(path, candidate, expected=installed)
        try:
            _check_ollama_model(maeve, CHAT_MODEL, candidate)
        except Exception:
            _write_manifest(path, installed, expected=candidate)
            raise
    finally:
        # A verified alias can remain if Ollama or Windows still has the file open.
        try:
            if _read_small(new_path) == candidate.data:
                new_path.unlink()
        except (OSError, ModelUpdateError):
            pass
    return backup_name


@contextmanager
def _hold_update(store):
    path = store / ".maeve-model-update.lock"
    try:
        lock = path.open("x+b")
    except FileExistsError:
        _file_size(path)
        lock = path.open("r+b")
    with lock:
        if not os.path.samestat(path.lstat(), os.fstat(lock.fileno())):
            raise ModelUpdateError("The model update lock changed while opening it.")
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            raise ModelUpdateError("Another model update is already running.") from error
        yield


def install_maeve_model_update(row, *, progress=None):
    """Install the reviewed revision of Maeve's bundled Ollama model only."""
    import maeve

    if (not isinstance(row, ModelUpdate) or not row.can_install
            or row._installed is None or row._available is None
            or maeve.MODEL.casefold() != CHAT_MODEL.casefold()):
        raise ModelUpdateError("Select an available Maeve chat model update before installing.")
    report = progress or (lambda _message: None)
    store = _store()
    _check_directory(store)
    with _hold_update(store):
        return _install_model(maeve, row, store, report)


def _install_model(maeve, row, store, report):
    path, installed = _installed_manifest(store)
    if path != _tag_path(store, CHAT_MODEL) or installed != row._installed or _missing_layers(store, installed):
        raise ModelUpdateError("The local model changed after review. Refresh and review it again.")
    candidate = _published_manifest()
    if candidate != row._available or candidate.digest == installed.digest:
        raise ModelUpdateError("The published update changed after review. Refresh and review it again.")
    missing = _missing_layers(store, candidate)
    total = sum(layer.size for layer in missing)
    if total > row.download_bytes:
        raise ModelUpdateError("The required download grew after review. Refresh and review it again.")
    if disk_usage(store).free < total + 256 * MIB:
        raise ModelUpdateError(f"Not enough disk space to stage {_size_text(total)} alongside the previous model.")
    downloaded = {}
    transferred = 0
    # Stage on the Ollama volume but outside the daemon's blob tree until validated.
    with TemporaryDirectory(prefix=".maeve-model-update-", dir=store) as temp:
        stage = Path(temp)
        for layer in missing:
            part = stage / layer.blob_name
            _download_layer(layer, part, transferred, total, report)
            downloaded[layer.digest] = (part, layer)
            transferred += layer.size
        with maeve.inference_slot(), maeve.local_ollama():
            if _read_small(path) != installed.data:
                raise ModelUpdateError("The installed model changed. Refresh before trying again.")
            _check_ollama_model(maeve, CHAT_MODEL, installed)
            _check_directory(store / "blobs")
            verified = set()
            for digest, (part, layer) in downloaded.items():
                target = store / "blobs" / layer.blob_name
                try:
                    os.rename(part, target)
                except FileExistsError:
                    continue
                verified.add(digest)
            _verify_blobs(store, candidate, verified, report)
            backup = _activate_model(maeve, store, path, installed, candidate, report)
    return f"Installed {CHAT_TAG} revision {candidate.digest[:12]}. Previous model retained as {backup}."
