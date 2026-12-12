"""Owner-editable runtime settings, instructions and skills for Maeve.

Everything here lives in the ``custom`` folder so the user can change Maeve's behavior
without editing code. Missing or invalid values fall back to the defaults below.
"""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CUSTOM = ROOT / "custom"
SETTINGS_PATH = CUSTOM / "settings.json"
SKILLS = CUSTOM / "skills"

DEFAULTS = {
    # How long the chat model stays loaded in VRAM after a reply. Ollama duration such as "20m", "1h" or "-1".
    "keep_alive": "20m",
    # Settings for the Ollama server (same model and file). Flash attention plus a 512 MB GPU margin keeps more of the
    # model on the RTX 4080 SUPER: measured 83 -> 95 tokens/s writing and 1580 -> 1830 tokens/s reading on 2026-12-05.
    # Maeve applies these when she starts Ollama herself; tools/set_ollama_speed.ps1 applies them to the Ollama app.
    "ollama_env": {"OLLAMA_FLASH_ATTENTION": "1", "LLAMA_ARG_FIT_TARGET": "512"},
    # Load the chat model in the background when the app opens a chat workspace.
    "prewarm": True,
    # One context size for every chat-model request, so Ollama never reloads the model to change it.
    "context_size": 32768,
    # Conversation history sent with each message.
    "history_turns": 12,
    "history_chars_per_message": 4000,
    # Saved memories sent with each message (newest first).
    "memory_limit": 40,
    # When a chat ends (you start or open another chat, or reopen the app), Maeve saves a one- or two-sentence summary
    # of it to her memory, so she remembers what you did together. The newest few go with each message.
    "chat_summaries": True,
    "chat_summary_limit": 6,
    # "always": Maeve may save a memory from any message. "phrases": only after phrases such as "remember that".
    "auto_memory_mode": "always",
    # Show replies as they are written.
    "stream_replies": True,
    # Sampling options passed to Ollama for chat and tools. Qwen's recommended non-thinking values
    # (chosen by the user on 2026-12-05). Maeve used temperature 0.5 alone before that.
    "chat_options": {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "presence_penalty": 1.5},
    # While Unreal Editor is open, Maeve's model runs with this many of its 40 layers on the GPU so the editor fits
    # beside it on the 16 GB card (measured: 20 layers use 10 GB and write about 29 tokens/s instead of 95).
    # 0 turns this off.
    "editor_gpu_layers": 20,
    # Before a picture that names a character or person (Magik from Marvel Rivals), look up how they look online
    # (their wiki page's facts and official picture) and describe it in the prompt. The user asked for this on
    # 2026-12-06. Offline it's skipped.
    "look_up_characters": True,
    # How many backups (C:\MaeveAI\backups) to keep. Older ones are removed when a new one is made; the safety copy
    # a restore makes first is kept separately (newest 5). Backups never hold models or art.
    "backups_to_keep": 20,
    # Agent (tool use) settings.
    "agent": {
        "enabled": True,
        # "auto": Maeve decides when a request needs tools. "command": only /agent <task>. Coding workspace always uses tools.
        "mode": "auto",
        "max_steps": 150,
        "max_reply_tokens": 6000,
        # Tools that run without asking first. Others (write_file, edit_file, run_command, delete) ask for approval.
        "auto_approve": ["list_dir", "read_file", "find_files", "search_files", "web_search", "fetch_url",
                         "remember", "forget", "load_skill", "show_model", "list_jobs", "list_projects",
                         "start_project", "open_project", "update_project_notes", "close_project"],
        "working_directory": str(Path.home()),
        "command_timeout_seconds": 120,
        "web_access": True,
        # Optional Brave Search API key (api-dashboard.search.brave.com) for steadier web search.
        # Without one Maeve uses DuckDuckGo, then Wikipedia if DuckDuckGo asks for a human check.
        "brave_search_key": "",
        # Brave bills past its $5 monthly credit (about 1,000 searches) with no cap of its own, so Maeve stops using
        # Brave after this many searches a month (counted in data/brave-usage.json) and falls back as above.
        "brave_monthly_limit": 900,
        # Let the model reason before acting (slower, sometimes better on hard tasks).
        "think": False,
        # Before a bigger file change (at least this many changed lines) goes to the user, Maeve reviews the
        # change once herself and fixes what she finds first. Set self_review to false to skip it.
        "self_review": True,
        "self_review_min_lines": 20,
    },
}


def _merge(defaults, saved):
    result = dict(defaults)
    for key, value in saved.items():
        if key == "chat_options" and isinstance(value, dict):
            result[key] = value  # replaced whole, so a removed option really falls back to the model default
        elif key in defaults and isinstance(defaults[key], dict) and isinstance(value, dict):
            result[key] = _merge(defaults[key], value)
        elif key in defaults:
            result[key] = value
    return result


def settings():
    try:
        saved = json.loads(SETTINGS_PATH.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        saved = {}
    return _merge(DEFAULTS, saved if isinstance(saved, dict) else {})


def get(name):
    return settings()[name]


def context_size():
    value = get("context_size")
    return value if isinstance(value, int) and 2048 <= value <= 262144 else DEFAULTS["context_size"]


def ollama_env():
    value = get("ollama_env")
    return {str(key): str(item) for key, item in value.items()} if isinstance(value, dict) else {}


def keep_alive():
    value = get("keep_alive")
    return value if isinstance(value, (str, int)) else DEFAULTS["keep_alive"]


def chat_options():
    value = get("chat_options")
    return {key: item for key, item in value.items() if isinstance(item, (int, float))} if isinstance(value, dict) else {}


_COMMENT = re.compile(r"<!--.*?-->", re.S)


def _read_text(path):
    try:
        return _COMMENT.sub("", path.read_text(encoding="utf-8-sig")).strip()
    except OSError:
        return ""


def custom_instructions(profile):
    """The user's own instructions: global first, then the active profile's file."""
    parts = [_read_text(CUSTOM / "instructions.md"), _read_text(CUSTOM / f"instructions-{profile}.md")]
    return "\n\n".join(part for part in parts if part)


def _frontmatter(text):
    meta = {}
    if text.startswith("---"):
        header, _, body = text[3:].partition("\n---")
        for line in header.splitlines():
            key, sep, value = line.partition(":")
            if sep:
                meta[key.strip().casefold()] = value.strip().strip("\"'")
        text = body.lstrip("\n")
    return meta, text


def skills():
    """Return {name: (description, path)} for every custom/skills/<name>/SKILL.md (folders starting with _ are skipped)."""
    found = {}
    if not SKILLS.is_dir():
        return found
    for path in sorted(SKILLS.glob("*/SKILL.md")):
        if path.parent.name.startswith(("_", ".")):
            continue
        meta, body = _frontmatter(_read_text(path))
        name = meta.get("name") or path.parent.name
        description = meta.get("description") or (body.splitlines()[0][:200] if body else "")
        found[name] = (description, path)
    return found


def matching_skills(task):
    """Names of skills whose optional `keywords:` (comma-separated) appear in the task, so they load by themselves."""
    task = f" {str(task).casefold()} "
    found, replaced = [], set()
    for name, (_, path) in skills().items():
        meta, _ = _frontmatter(_read_text(path))
        words = [word.strip().casefold() for word in meta.get("keywords", "").split(",") if word.strip()]
        if any(re.search(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])", task) for word in words):
            found.append(name)
            # `instead_of:` names broader skills this one replaces when both match (web-games instead of the
            # Unity/Unreal game-making notes), so the narrow skill isn't crowded out of the context.
            replaced.update(word.strip() for word in meta.get("instead_of", "").split(",") if word.strip())
    return [name for name in found if name not in replaced]


def skill_text(name):
    entry = skills().get(name)
    if entry is None:
        return None
    _, body = _frontmatter(_read_text(entry[1]))
    return body


_ONLINE = {"checked": 0.0, "value": False}


def online(max_age=60):
    """True when the internet is reachable. Checked quickly and cached, so Maeve works the same offline."""
    import socket
    import time

    if not get("agent").get("web_access", True):
        return False
    now = time.monotonic()
    if now - _ONLINE["checked"] < max_age:
        return _ONLINE["value"]
    value = False
    for host in (("1.1.1.1", 443), ("8.8.8.8", 53), ("duckduckgo.com", 443)):
        try:
            with socket.create_connection(host, timeout=1.5):
                value = True
                break
        except OSError:
            continue
    _ONLINE.update(checked=now, value=value)
    return value
