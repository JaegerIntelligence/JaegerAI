"""Extract spoken sentences from a partial, structured Ollama reply."""

import json
import re

from tools.maeve_voice_session import DELIVERY


_DECODER = json.JSONDecoder()
_STRING_PREFIX = re.compile(r'^"((?:[^"\\\x00-\x1f]|\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4}))*)')
_SURROGATE_TAIL = re.compile(r"[\ud800-\udfff]+$")
_BOUNDARY = re.compile(r'''(?P<punct>[.!?]+|\n+)[”’"')\]]*(?=\s|$)''')
_OPENING_BOUNDARY = re.compile(r'''(?P<punct>[.!?]+|\n+|[,;:—])[”’"')\]]*(?=\s|$)''')
_ABBREVIATION = re.compile(r"\b(?:(?i:mr|mrs|ms|dr|prof|st|vs|e\.g|i\.e|etc)|[A-Z])\.$")


def _read_fields(text, field="answer"):
    """Read complete top-level fields plus an unfinished reply string, if present."""
    text = text.lstrip()
    if not text.startswith("{"):
        return {}, ""
    fields = {}
    text = text[1:].lstrip()
    while text and not text.startswith("}"):
        try:
            key, end = _DECODER.raw_decode(text)
        except json.JSONDecodeError:
            break
        if not isinstance(key, str) or key in fields:
            return {}, ""
        tail = text[end:].lstrip()
        if not tail.startswith(":"):
            break
        text = tail[1:].lstrip()
        try:
            value, end = _DECODER.raw_decode(text)
        except json.JSONDecodeError:
            if key == field and (match := _STRING_PREFIX.match(text)):
                prefix = json.loads('"' + match[1] + '"')
                return fields, _SURROGATE_TAIL.sub("", prefix)
            break
        fields[key] = value
        tail = text[end:].lstrip()
        if not tail.startswith(","):
            break
        text = tail[1:].lstrip()
    reply = fields.get(field, "")
    return fields, reply if isinstance(reply, str) else ""


class VoiceSentences:
    def __init__(self, offer):
        self.offer = offer
        self.spoken = 0

    def update(self, structured_reply):
        fields, reply = _read_fields(structured_reply)
        delivery = fields.get("action")
        if not isinstance(delivery, str) or delivery not in DELIVERY:
            return
        pending = reply[self.spoken:]
        quoted_code = pending.find("```")
        boundaries = _BOUNDARY if self.spoken else _OPENING_BOUNDARY
        for match in boundaries.finditer(pending):
            end = match.end()
            if quoted_code != -1 and end > quoted_code:
                break
            if (end == len(pending) and "answer" not in fields) or _ABBREVIATION.search(pending[:match.end("punct")]):
                continue
            minimum_words = 7 if self.spoken or match["punct"] in ",;:—" else 3
            if len(pending[:end].split()) < minimum_words:
                continue
            if self.offer(pending[:end].strip(), delivery) is not False:
                self.spoken += end
            break

    def finish(self, reply, delivery):
        remaining = reply[self.spoken:].strip()
        if remaining:
            self.offer(remaining, delivery)
