"""Recognize direct desktop requests for Maeve's built-in Windows actions."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class WindowsRequest:
    action: str
    folder: str = ""


FOLDER_NAMES = r"desktop|downloads|documents|pictures|music|videos"
REQUEST_PREFIX = re.compile(
    r"^(?:(?:hey\s+)?maeve[, ]+)?(?:please\s+)?"
    r"(?:(?:can|could|would|will) you\s+|i (?:want|need) you to\s+|(?:can|could) we\s+)?(?:please\s+)?",
    re.I,
)
ORGANIZE = re.compile(r"^(?:organize|organise|tidy(?: up)?|sort)\s+(.+)$", re.I)
INSPECT = re.compile(
    r"^(?:list|inspect|show me|show|tell me|look through)\s+"
    r"(?:(?:the\s+)?(?:files|contents)\s+(?:in|under|of)\s+)?(.+)$", re.I,
)
INSIDE = re.compile(r"^what(?:'s|’s| is)\s+(?:in|inside)\s+(.+)$", re.I)
GENERIC_FOLDER = re.compile(r"^(?:(?:a|the|this|my|some)\s+)?(?:local\s+)?(?:folders?|director(?:y|ies))$", re.I)
NAMED_FOLDER = re.compile(rf"^(?:the\s+|my\s+)?(?:{FOLDER_NAMES})(?:\s+folder)?$", re.I)
LOCAL_PATH = re.compile(r"^(?:[a-z]:[\\/]|~[\\/])", re.I)
DRIVER = re.compile(r"\bdrivers?\b", re.I)
NON_DRIVER_CONTEXT = re.compile(
    r"\b(?:photo|picture|image|video of|race|delivery|truck|bus|taxi|character|"
    r"how (?:to|do|can|should)|does .* mean|is an? (?:\w+ )?driver|driver code)\b", re.I,
)
DRIVER_UPDATE = re.compile(
    r"(?:^(?:update|upgrade|install|find|search|review|look for)\b|\b(?:out of date|up to date|outdated)\b"
    r"|\b(?:updated|latest|newer|new|available)\b|\bupdates?\b)", re.I,
)
DRIVER_REQUEST = re.compile(
    r"^(?:check|show|list|find|search|review|look for|inspect|tell me|update|upgrade|install|are my|is my"
    r"|what(?:'s|’s| is) my|what (?:drivers?|\w+ driver) (?:do i have|are installed)"
    r"|what version of my|do i (?:have|need))\b", re.I,
)

COMMANDS = {
    "/folder": "inspect_folder",
    "/organize": "organize_folder",
}


def _folder_target(text):
    text = re.sub(r"\s+(?:for me|please)$", "", text, flags=re.I).strip()
    if GENERIC_FOLDER.fullmatch(text):
        return ""
    if NAMED_FOLDER.fullmatch(text):
        return re.search(rf"\b(?:{FOLDER_NAMES})\b", text, re.I).group()
    if len(text) >= 2 and text[0] in "\"'" and text[0] == text[-1]:
        return text[1:-1] if LOCAL_PATH.match(text[1:-1]) else None
    if re.search(r"\s+(?:by|into|and|then|except|without|only)\s+", text, re.I):
        # A plan for an explicit path must not silently drop additional instructions.
        return None
    return text if LOCAL_PATH.match(text) else None


def parse_windows_request(line):
    """Return only known actions grounded in the latest user message."""
    if not line or "\n" in line or "\r" in line:
        return None
    command, _, argument = line.strip().partition(" ")
    if command in COMMANDS:
        return WindowsRequest(COMMANDS[command], argument.strip())
    if command == "/drivers":
        action = {"": "installed_drivers", "updates": "driver_updates", "settings": "open_driver_settings"}
        return WindowsRequest(action.get(argument.strip().casefold(), "driver_usage"))
    text = REQUEST_PREFIX.sub("", line.strip(), count=1).rstrip("?!").strip()
    if not LOCAL_PATH.match(text) and not text.endswith(('"', "'")):
        text = text.removesuffix(".")
    if re.fullmatch(r"(?:open|launch)\s+(?:windows update|(?:windows )?driver update settings|optional updates)"
                    r"(?:\s+(?:settings|for me|please))*", text, re.I):
        return WindowsRequest("open_driver_settings")
    if DRIVER.search(text) and DRIVER_REQUEST.search(text):
        if NON_DRIVER_CONTEXT.search(text):
            return None
        return WindowsRequest("driver_updates" if DRIVER_UPDATE.search(text) else "installed_drivers")
    for action, pattern in (("organize_folder", ORGANIZE), ("inspect_folder", INSPECT), ("inspect_folder", INSIDE)):
        match = pattern.fullmatch(text)
        if match:
            target = _folder_target(match[1])
            return WindowsRequest(action, target) if target is not None else None
    return None
