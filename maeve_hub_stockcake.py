"""StockCake search source for Secret Random Maeve."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from hashlib import sha256
from io import BytesIO
import json
from random import randint, sample
import re
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

from maeve_hub_photo_reference import (
    GalleryRedirect, MAX_GALLERY_BYTES, MAX_GALLERY_PIXELS, allowed_url, decode_reference, fetch, reference_size,
)


# Paste a StockCake search page URL here. A blank value hides the source button.
STOCKCAKE_SEARCH_URL = ""
HOST = "stockcake.com"
IMAGE_HOST = "images.stockcake.com"
MCP_ENDPOINT = f"https://{HOST}/api/mcp"
MAX_REPLY_BYTES = 512_000
_conversation_id = None


def configured_query():
    try:
        address = urlsplit(STOCKCAKE_SEARCH_URL.strip())
    except ValueError:
        return ""
    if address.scheme != "https" or address.netloc != HOST:
        return ""
    match = re.fullmatch(r"/s/([a-zA-Z0-9]+(?:-[a-zA-Z0-9]+)*)/?", address.path)
    return match[1].replace("-", " ")[:300] if match else ""


def mcp_post(opener, headers, method, params, request_id=None):
    payload = {"jsonrpc": "2.0", "method": method, "params": params}
    if request_id is not None:
        payload["id"] = request_id
    request = Request(MCP_ENDPOINT, data=json.dumps(payload).encode("utf-8"), headers=headers)
    with opener.open(request, timeout=12) as response:
        if session := response.headers.get("Mcp-Session-Id"):
            headers["Mcp-Session-Id"] = session
        if request_id is None:
            return None
        if response.headers.get_content_type() == "text/event-stream":
            remaining = MAX_REPLY_BYTES
            while remaining:
                line = response.readline(remaining + 1)
                if not line or len(line) > remaining:
                    break
                remaining -= len(line)
                if line.startswith(b"data:"):
                    message = json.loads(line[5:])
                    if isinstance(message, dict) and message.get("id") == request_id:
                        return mcp_result(message)
        else:
            data = response.read(MAX_REPLY_BYTES + 1)
            if len(data) <= MAX_REPLY_BYTES:
                return mcp_result(json.loads(data))
    raise ValueError("StockCake did not return a complete response.")


def mcp_result(message):
    if not isinstance(message, dict) or not isinstance(message.get("result"), dict):
        raise ValueError("StockCake could not complete the image search.")
    return message["result"]


def search_previews(query):
    global _conversation_id
    opener = build_opener(GalleryRedirect(HOST))
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json",
               "User-Agent": "MaeveAI/1.0"}
    header = mcp_post(opener, headers, "initialize", {
        "protocolVersion": "2025-03-26", "capabilities": {},
        "clientInfo": {"name": "MaeveAI", "version": "1.0"},
    }, 1)
    protocol = header.get("protocolVersion")
    if not isinstance(protocol, str):
        raise ValueError("StockCake did not identify its protocol version.")
    headers["MCP-Protocol-Version"] = protocol
    mcp_post(opener, headers, "notifications/initialized", {})
    arguments = {
        "query": query, "limit": 12, "page": randint(1, 5),
        "context": "Find an illustration for a local adult character portrait.", "llm_model": "unknown",
    }
    for request_id in (2, 3):
        if _conversation_id:
            arguments["conversation_id"] = _conversation_id
        result = mcp_post(opener, headers, "tools/call", {"name": "search_images", "arguments": arguments}, request_id)
        if result.get("isError"):
            raise ValueError("StockCake could not complete the image search.")
        content = result.get("content")
        if not isinstance(content, list):
            raise ValueError("StockCake returned an invalid search response.")
        block = next((item["text"] for item in content if isinstance(item, dict)
                      and item.get("type") == "text" and isinstance(item.get("text"), str)), "{}")
        data = json.loads(block)
        if not isinstance(data, dict) or not isinstance(data.get("results"), list):
            raise ValueError("StockCake returned invalid image results.")
        if isinstance(conversation := data.get("conversation_id"), str) and conversation:
            _conversation_id = conversation
        urls = [item["preview_url"] for item in data["results"] if isinstance(item, dict)
                and isinstance(item.get("preview_url"), str) and allowed_url(item["preview_url"], IMAGE_HOST)]
        if urls or arguments["page"] == 1:
            return urls
        arguments["page"] = 1
    return []


def random_stockcake_reference(seen):
    query = configured_query()
    if not query:
        raise ValueError("Enter a StockCake search URL in STOCKCAKE_SEARCH_URL.")
    candidates = [(key, url) for url in search_previews(query)
                  if (key := sha256(url.encode("utf-8")).digest()) not in seen]
    for key, url in sample(candidates, min(3, len(candidates))):
        try:
            data = fetch(url, MAX_GALLERY_BYTES, host=IMAGE_HOST)
            fingerprint = sha256(data).digest()
            if fingerprint in seen:
                seen.add(key)
                continue
            frame = decode_reference(BytesIO(data), formats=("JPEG",), max_pixels=MAX_GALLERY_PIXELS)
        except (OSError, ValueError):
            continue
        seen.update((key, fingerprint))
        return frame, reference_size(frame.size)
    raise ValueError("No fresh still was available from StockCake.")
