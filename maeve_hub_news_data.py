"""Read public RSS and Atom headlines and cache them locally for Maeve Hub."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from http.client import HTTPException
import ipaddress
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from time import monotonic
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from unicodedata import category as unicode_category
from xml.etree import ElementTree


DEFAULT_CACHE = Path(__file__).resolve().parent / "data" / "hub-news-cache.json"
MAX_FEED_BYTES = 2 * 1024 * 1024
MAX_CACHE_BYTES = 4 * 1024 * 1024
MAX_PER_SOURCE = 10
MAX_EXCERPT_CHARS = 180
MAX_EXCERPT_INPUT = 8192
CACHE_AGE = timedelta(days=30)
FETCH_TIMEOUT = 6
MAX_FETCH_SECONDS = 10
WORKERS = 5
XML_BASE = "{http://www.w3.org/XML/1998/namespace}base"
TRACKING_PARAMS = {"fbclid", "gclid", "cmpid", "ocid", "mc_cid", "mc_eid"}
HOST_NAME = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")
FORBIDDEN_HOST_SUFFIXES = (
    ".local", ".localhost", ".localdomain", ".internal", ".lan", ".home", ".home.arpa", ".onion", ".invalid",
)


@dataclass(frozen=True)
class FeedSource:
    key: str
    name: str
    category: str
    url: str
    official: bool = True
    title_prefix: str = ""
    article_hosts: tuple[str, ...] = ()
    redirect_hosts: tuple[str, ...] = ()


@dataclass(frozen=True)
class NewsItem:
    title: str
    url: str
    source: str
    category: str
    published: datetime | None
    official: bool
    source_key: str
    summary: str = ""


@dataclass(frozen=True)
class NewsSnapshot:
    items: tuple[NewsItem, ...]
    refreshed_at: datetime | None
    failed_sources: tuple[str, ...] = ()
    cached_sources: tuple[str, ...] = ()


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


class _ExcerptText(HTMLParser):
    _HIDDEN = {"script", "style", "template", "noscript", "svg", "iframe", "object"}
    _BLOCKS = {"br", "div", "hr", "li", "p", "section", "td", "tr", "ul", "ol", "blockquote",
               "h1", "h2", "h3", "h4", "h5", "h6"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = []

    def handle_starttag(self, tag, attrs):
        tag = tag.rsplit(":", 1)[-1]
        if tag in self._HIDDEN:
            self.hidden.append(tag)
        elif not self.hidden and tag in self._BLOCKS:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        tag = tag.rsplit(":", 1)[-1]
        if self.hidden:
            if tag == self.hidden[-1]:
                self.hidden.pop()
        elif tag in self._BLOCKS:
            self.parts.append(" ")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def _title(value):
    parser = _Text()
    parser.feed(value)
    parser.close()
    return " ".join("".join(parser.parts).split())[:300]


def _clean_excerpt(value):
    if not isinstance(value, str) or len(value) > MAX_EXCERPT_INPUT:
        return ""
    text = "".join(char for char in value if char.isspace() or unicode_category(char) not in ("Cc", "Cf"))
    text = " ".join(text.split())
    if not any(char.isalnum() for char in text):
        return ""
    if len(text) > MAX_EXCERPT_CHARS:
        prefix = text[:MAX_EXCERPT_CHARS - 1]
        words = prefix.rpartition(" ")[0]
        return (words if len(words) >= MAX_EXCERPT_CHARS * 0.7 else prefix).rstrip() + "…"
    return text


def _feed_excerpt(element):
    kind = element.get("type", "").lower()
    if element.get("src") or kind not in ("", "text", "html", "xhtml", "text/plain",
                                         "text/html", "application/xhtml+xml"):
        return ""
    # Preserve block boundaries and the tags around hidden content in Atom XHTML.
    value = ElementTree.tostring(element, encoding="unicode") if len(element) else element.text or ""
    if len(value) > MAX_EXCERPT_INPUT:
        return ""
    if kind in ("text", "text/plain") and not len(element):
        return _clean_excerpt(value)
    parser = _ExcerptText()
    try:
        parser.feed(value)
        parser.close()
    except (AssertionError, ValueError):
        return ""
    return _clean_excerpt("".join(parser.parts))


def _web_address(value, *, https_only=False):
    if (not isinstance(value, str) or len(value) > 2048 or "\\" in value
            or any(ord(char) < 33 or ord(char) == 127 for char in value)):
        return None
    try:
        parts = urlsplit(value)
        host = parts.hostname
        if (parts.scheme not in (("https",) if https_only else ("http", "https")) or not host
                or parts.username or parts.password or "@" in parts.netloc
                or parts.port not in (None, 443 if parts.scheme == "https" else 80)
                or not HOST_NAME.fullmatch(host) or host.endswith(FORBIDDEN_HOST_SUFFIXES)):
            return None
        try:
            ipaddress.ip_address(host)
        except ValueError:
            return parts
    except ValueError:
        pass
    return None


def _host_matches(host, allowed):
    return any(host == domain or host.endswith("." + domain) for domain in allowed)


def valid_article_url(url):
    """Accept conventional public HTTP(S) addresses for browser navigation."""
    return _web_address(url) is not None


def _article_address(url, source):
    parts = _web_address(url)
    if parts and (not source.article_hosts or _host_matches(parts.hostname, source.article_hosts)):
        return url
    return None


def _relative(base, value):
    try:
        return urljoin(base, value)
    except ValueError:
        return ""


def _date(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        date = datetime.fromisoformat(value)
    except ValueError:
        try:
            date = parsedate_to_datetime(value)
        except (ValueError, TypeError, OverflowError):
            try:
                date = datetime.strptime(value, "%B %d, %Y")
            except ValueError:
                return None
    if date.tzinfo is None:
        date = date.replace(tzinfo=timezone.utc)
    try:
        return date.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def _local_name(element):
    return element.tag.rsplit("}", 1)[-1]


def _entry_data(entry, base, source, max_date):
    title = ""
    url = ""
    dates = {}
    excerpts = {}
    base = _relative(base, entry.get(XML_BASE, ""))
    for child in entry:
        name = _local_name(child)
        if name in ("description", "summary", "content", "encoded"):
            if name not in excerpts and (excerpt := _feed_excerpt(child)):
                excerpts[name] = excerpt
            continue
        if name not in ("title", "link", "published", "pubDate", "date", "updated", "issued"):
            continue
        value = "".join(child.itertext()).strip()
        if name == "title" and not title and len(value) <= 8192:
            title = _title(value)
        elif name == "link" and not url and child.get("rel", "alternate") == "alternate":
            href = (child.get("href") or value).strip()
            if href and child.get("type", "text/html") in ("text/html", "application/xhtml+xml"):
                address = _relative(_relative(base, child.get(XML_BASE, "")), href)
                url = _article_address(address, source) or ""
        elif name in ("published", "pubDate", "date", "updated", "issued"):
            dates[name] = value
    published = next((date for field in ("published", "pubDate", "issued", "date", "updated")
                      if (date := _date(dates.get(field))) is not None), None)
    if published and published > max_date:
        published = None
    if title and url:
        summary = next((excerpts[name] for name in ("summary", "description", "content", "encoded")
                        if name in excerpts and excerpts[name].casefold() != title.casefold()), "")
        if source.title_prefix:
            title = f"{source.title_prefix}{title}"[:300]
        return NewsItem(title, url, source.name, source.category, published, source.official, source.key, summary)
    return None


def parse_feed(content, source, *, response_url=None):
    """Parse headline metadata from RSS, RDF, or Atom without rendering feed markup."""
    if len(content) > MAX_FEED_BYTES or b"<!doctype" in content.replace(b"\x00", b"").lower():
        raise ValueError("The news feed is too large or uses unsupported declarations.")
    root = ElementTree.fromstring(content)
    kind = _local_name(root).lower()
    base = _relative(response_url or source.url, root.get(XML_BASE, ""))
    if kind == "rss":
        channel = next((child for child in root if _local_name(child) == "channel"), None)
        if channel is None:
            raise ValueError("The RSS feed did not include a channel.")
        base = _relative(base, channel.get(XML_BASE, ""))
        entries = (child for child in channel if _local_name(child) == "item")
    elif kind == "rdf":
        entries = (child for child in root if _local_name(child) == "item")
    elif kind == "feed":
        entries = (child for child in root if _local_name(child) == "entry")
    else:
        raise ValueError("The response is not a supported news feed.")
    max_date = datetime.now(timezone.utc) + timedelta(days=1)
    items = [item for entry in entries if (item := _entry_data(entry, base, source, max_date)) is not None]
    return _deduplicate(items)[:MAX_PER_SOURCE]


def _date_key(item):
    return item.published or datetime.min.replace(tzinfo=timezone.utc)


def _canonical(url):
    parts = urlsplit(url)
    query = sorted((key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
                   if not (key.casefold().startswith("utm_") or key.casefold() in TRACKING_PARAMS))
    return (parts.hostname, parts.path.rstrip("/"), urlencode(query))


def _deduplicate(items):
    result = []
    urls = set()
    titles = set()
    for item in sorted(items, key=lambda item: (item.official, _date_key(item)), reverse=True):
        canonical = _canonical(item.url)
        title = item.title.casefold()
        if canonical not in urls and title not in titles:
            result.append(item)
        urls.add(canonical)
        titles.add(title)
    return tuple(sorted(result, key=_date_key, reverse=True))


class _FeedRedirects(HTTPRedirectHandler):
    max_redirections = 3

    def __init__(self, hosts):
        self.hosts = hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parts = _web_address(newurl, https_only=True)
        if parts is None or not _host_matches(parts.hostname, self.hosts):
            raise ValueError("The feed redirected outside its configured HTTPS hosts.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _fetch(source):
    parts = _web_address(source.url, https_only=True)
    if parts is None:
        raise ValueError("A news feed needs a valid HTTPS address.")
    opener = build_opener(_FeedRedirects((parts.hostname, *source.redirect_hosts)))
    request = Request(source.url, headers={
        "User-Agent": "MaeveHub/1.0 (RSS reader)",
        "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9, */*;q=0.1",
    })
    deadline = monotonic() + MAX_FETCH_SECONDS
    with opener.open(request, timeout=FETCH_TIMEOUT) as response:
        final_url = response.geturl()
        data = bytearray()
        while len(data) <= MAX_FEED_BYTES and monotonic() < deadline:
            chunk = response.read1(min(65536, MAX_FEED_BYTES + 1 - len(data)))
            if not chunk:
                return parse_feed(bytes(data), source, response_url=final_url)
            data.extend(chunk)
    raise ValueError("The feed was too large or too slow.")


def _read_cache(path, sources):
    try:
        with path.open("rb") as file:
            raw = file.read(MAX_CACHE_BYTES + 1)
        if len(raw) > MAX_CACHE_BYTES:
            return {}
        feeds = json.loads(raw)["feeds"]
    except (OSError, ValueError, TypeError, KeyError):
        return {}
    if not isinstance(feeds, dict):
        return {}
    now = datetime.now(timezone.utc)
    cache = {}
    for source in sources:
        entry = feeds.get(source.key)
        if not isinstance(entry, dict) or entry.get("feed_url") != source.url:
            continue
        stamp = _date(entry.get("fetched_at"))
        records = entry.get("items")
        if not stamp or not now - CACHE_AGE <= stamp <= now + timedelta(minutes=5) or not isinstance(records, list):
            continue
        items = []
        for record in records[:MAX_PER_SOURCE]:
            if not isinstance(record, dict):
                continue
            title = record.get("title")
            url = _article_address(record.get("url"), source)
            if isinstance(title, str) and 0 < len(title) <= 300 and url:
                items.append(NewsItem(title, url, source.name, source.category, _date(record.get("published")),
                                      source.official, source.key, _clean_excerpt(record.get("summary"))))
        if items:
            cache[source.key] = stamp, tuple(items)
    return cache


def _write_cache(path, sources, entries):
    data = {"feeds": {
        source.key: {
            "feed_url": source.url, "fetched_at": entries[source.key][0].isoformat(),
            "items": [
                {"title": item.title, "url": item.url,
                 "published": item.published.isoformat() if item.published else None, "summary": item.summary}
                for item in entries[source.key][1]
            ],
        } for source in sources if source.key in entries
    }}
    temporary = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, prefix=".hub-news-", delete=False) as file:
            temporary = Path(file.name)
            json.dump(data, file, ensure_ascii=False, separators=(",", ":"))
        os.replace(temporary, path)
    except OSError:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def _snapshot(entries, sources, failed=(), *, cached=()):
    items = _deduplicate(item for source in sources if source.key in entries for item in entries[source.key][1])
    timestamp = max((stamp for stamp, _ in entries.values()), default=None)
    return NewsSnapshot(items, timestamp, tuple(source.name for source in sources if source.key in failed),
                        tuple(source.name for source in sources if source.key in cached))


def load_news(sources, *, cache_path=DEFAULT_CACHE):
    """Return saved headlines without making any network request."""
    sources = tuple(sources)
    cache = _read_cache(Path(cache_path), sources)
    return _snapshot(cache, sources, cached=cache)


def _try_fetch(source):
    try:
        return _fetch(source)
    except (OSError, ValueError, LookupError, HTTPException, ElementTree.ParseError):
        return ()


def refresh_news(sources, *, cache_path=DEFAULT_CACHE):
    """Fetch configured feeds in parallel, retaining saved results for failed feeds."""
    sources = tuple(sources)
    path = Path(cache_path)
    with ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="Hub news") as workers:
        results = dict(zip((source.key for source in sources), workers.map(_try_fetch, sources)))
    cache = _read_cache(path, sources)
    stamp = datetime.now(timezone.utc)
    failures = {key for key, items in results.items() if not items}
    fresh = {key: (stamp, items) for key, items in results.items() if items}
    cache.update(fresh)
    if fresh:
        _write_cache(path, sources, cache)
    return _snapshot(cache, sources, failures, cached=failures.intersection(cache))
