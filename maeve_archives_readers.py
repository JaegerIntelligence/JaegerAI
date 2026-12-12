"""Read a bounded amount of local document text for The Archives."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import codecs
from html.parser import HTMLParser
import os
from pathlib import Path, PurePosixPath
import posixpath
import re
import stat
from struct import unpack_from
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile
import zlib


ROOT = Path(__file__).resolve().parent
MAX_TEXT_CHARS = 500_000
MAX_TEXT_BYTES = 2 * 1024 * 1024
MAX_CONTAINER_BYTES = 64 * 1024 * 1024
MAX_MEMBER_BYTES = 6 * 1024 * 1024
MAX_BOOK_BYTES = 12 * 1024 * 1024
MAX_BOOK_MEMBERS = 4096
MAX_BOOK_DIRECTORY_BYTES = 1024 * 1024
MAX_PDF_PAGES = 100
PDF_TIMEOUT = 15
BUNDLED_PDF_READER = ROOT / "runtime/archives/bin/pdftotext.exe"
PDF_READER = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git/ucrt64/bin/pdftotext.exe"
OFFLINE_OR_LINKED = 0x1000 | 0x400 | 0x40000 | 0x400000

TEXT_EXTENSIONS = frozenset({
    ".txt", ".text", ".md", ".markdown", ".rst", ".org", ".csv", ".tsv", ".log", ".json", ".jsonl",
    ".yaml", ".yml", ".toml", ".xml", ".ini", ".cfg", ".py", ".js", ".ts", ".tsx", ".jsx", ".cs",
    ".c", ".h", ".cpp", ".hpp", ".java", ".go", ".rs", ".sql", ".sh", ".ps1", ".srt", ".vtt",
})
HTML_EXTENSIONS = frozenset({".htm", ".html", ".xhtml"})
READABLE_EXTENSIONS = TEXT_EXTENSIONS | HTML_EXTENSIONS | {".docx", ".epub", ".pdf"}
HIDDEN_HTML = {"head", "script", "style", "noscript", "template"}
BLOCK_HTML = {
    "br", "p", "div", "section", "article", "blockquote", "pre", "ul", "ol", "li", "tr", "hr",
    "h1", "h2", "h3", "h4", "h5", "h6",
}
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")
WORD_NS = (
    "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}",
    "{http://purl.oclc.org/ooxml/wordprocessingml/main}",
)


class _MarkupText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = []
        self.parts = []
        self.length = 0

    def handle_starttag(self, tag, _attrs):
        if tag in HIDDEN_HTML:
            self.hidden.append(tag)
        if tag in BLOCK_HTML:
            self.handle_data("\n")
        if tag in ("td", "th"):
            self.handle_data(" ")

    def handle_endtag(self, tag):
        if self.hidden and self.hidden[-1] == tag:
            self.hidden.pop()
        if tag in BLOCK_HTML:
            self.handle_data("\n")

    def handle_data(self, data):
        if not self.hidden and self.length < MAX_TEXT_CHARS:
            data = data[:MAX_TEXT_CHARS - self.length]
            self.parts.append(data)
            self.length += len(data)


def _file_stamp(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _local_regular(info):
    return stat.S_ISREG(info.st_mode) and not getattr(info, "st_file_attributes", 0) & OFFLINE_OR_LINKED


def _decode(data, *, truncated=False):
    for bom, encoding in (
        (codecs.BOM_UTF32_LE, "utf-32"), (codecs.BOM_UTF32_BE, "utf-32"),
        (codecs.BOM_UTF16_LE, "utf-16"), (codecs.BOM_UTF16_BE, "utf-16"),
        (codecs.BOM_UTF8, "utf-8-sig"),
    ):
        if data.startswith(bom):
            return codecs.getincrementaldecoder(encoding)().decode(data, final=not truncated)
    if b"\x00" in data:
        return ""
    try:
        return codecs.getincrementaldecoder("utf-8")().decode(data, final=not truncated)
    except UnicodeDecodeError:
        # Older Windows notes often use this encoding. Reject control-heavy input below.
        return data.decode("cp1252")


def _clean(value):
    value = value.replace("\r\n", "\n").replace("\r", "\n").replace("\f", "\n")
    value, stripped = CONTROL.subn("", value)
    if stripped > max(4, len(value) // 30):
        return ""
    return value.strip()[:MAX_TEXT_CHARS]


def _read_html(value):
    parser = _MarkupText()
    parser.feed(value)
    parser.close()
    return "".join(parser.parts)


def _read_member(archive, member, size_limit):
    info = archive.getinfo(member)
    if info.is_dir() or info.file_size > size_limit:
        return b""
    with archive.open(info) as source:
        return source.read(size_limit + 1)


def _xml(content):
    value = _decode(content)
    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", value, re.IGNORECASE):
        raise ValueError("Document XML contains a DTD.")
    return ElementTree.fromstring(value)


def _read_docx(archive):
    root = _xml(_read_member(archive, "word/document.xml", MAX_MEMBER_BYTES))
    markers = {namespace + tag: value for namespace in WORD_NS
               for tag, value in (("p", "\n"), ("tab", "\t"), ("br", "\n"), ("cr", "\n"), ("t", ""))}
    parts = []
    length = 0
    for node in root.iter():
        if node.tag in markers:
            text = markers[node.tag] or node.text or ""
            parts.append(text)
            length += len(text)
            if length >= MAX_TEXT_CHARS:
                break
    return "".join(parts)


def _local_xml_tag(node):
    return node.tag.rsplit("}", 1)[-1]


def _book_path(package, reference):
    uri = urlsplit(reference)
    if uri.scheme or uri.netloc or uri.query:
        return None
    relative = unquote(uri.path)
    if not relative or "\\" in relative or PurePosixPath(relative).is_absolute():
        return None
    path = posixpath.normpath(posixpath.join(posixpath.dirname(package), relative))
    if path == ".." or path.startswith("../"):
        return None
    return path


def _read_epub(archive):
    container = _xml(_read_member(archive, "META-INF/container.xml", MAX_TEXT_BYTES))
    packages = (node.get("full-path") for node in container.iter() if _local_xml_tag(node) == "rootfile")
    package = next((path for path in packages if path), "")
    if not package or _book_path("", package) != package:
        return ""
    book = _xml(_read_member(archive, package, MAX_TEXT_BYTES))
    manifest = {}
    spine = []
    for node in book.iter():
        tag = _local_xml_tag(node)
        if tag == "item" and node.get("media-type") in ("application/xhtml+xml", "text/html"):
            if node.get("id") and node.get("href"):
                manifest[node.get("id")] = _book_path(package, node.get("href"))
        elif tag == "itemref" and node.get("idref"):
            spine.append(node.get("idref"))
    parts = []
    length = 0
    bytes_read = 0
    seen = set()
    for idref in spine:
        member = manifest.get(idref)
        if not member or member in seen:
            continue
        seen.add(member)
        content = _read_member(archive, member, min(MAX_MEMBER_BYTES, MAX_BOOK_BYTES - bytes_read))
        bytes_read += len(content)
        text = _read_html(_decode(content)).strip()
        if text:
            parts.append(text)
            length += len(text)
        if length >= MAX_TEXT_CHARS or bytes_read >= MAX_BOOK_BYTES:
            break
    return "\n\n".join(parts)


def _read_zip(source, extension):
    # Check the central directory before ZipFile allocates one object per member.
    # These bounded single-volume documents do not need ZIP64 directory offsets.
    length = source.seek(0, os.SEEK_END)
    source.seek(max(0, length - 65_577))
    trailer = source.read()
    entry = trailer.rfind(b"PK\x05\x06")
    if entry < 0 or len(trailer) - entry < 22 or trailer[entry - 20:entry - 16] == b"PK\x06\x07":
        return ""
    disk, directory_disk, disk_items, items, directory_size, offset, comment = unpack_from(
        "<4H2IH", trailer, entry + 4,
    )
    if (disk or directory_disk or disk_items != items or items > MAX_BOOK_MEMBERS
            or directory_size > MAX_BOOK_DIRECTORY_BYTES or offset + directory_size > length
            or entry + 22 + comment != len(trailer)):
        return ""
    with ZipFile(source) as archive:
        if len(archive.infolist()) > MAX_BOOK_MEMBERS:
            return ""
        return _read_epub(archive) if extension == ".epub" else _read_docx(archive)


def _read_pdf_output(copy, reader_path):
    result = []
    command = [
        str(reader_path), "-cfg", "NUL", "-q", "-f", "1", "-l", str(MAX_PDF_PAGES),
        "-enc", "UTF-8", "-nopgbrk", str(copy), "-",
    ]
    with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as process:
        def capture():
            try:
                result.append(process.stdout.read(MAX_TEXT_BYTES + 1))
            except OSError:
                return

        reader = Thread(target=capture, daemon=True)
        reader.start()
        reader.join(PDF_TIMEOUT)
        if reader.is_alive():
            process.kill()
            reader.join()
            return ""
        if not result:
            process.kill()
            return ""
        output, = result
        truncated = len(output) > MAX_TEXT_BYTES
        if truncated:
            process.kill()
        elif process.wait(timeout=1):
            return ""
    return _decode(output[:MAX_TEXT_BYTES], truncated=truncated)


def _read_pdf(source):
    reader_path = BUNDLED_PDF_READER if BUNDLED_PDF_READER.is_file() else PDF_READER
    if not reader_path.is_file() or b"%PDF-" not in source.read(1024):
        return ""
    source.seek(0)
    with TemporaryDirectory(prefix=".maeve-pdf-", dir=ROOT / "data") as stage:
        copy = Path(stage) / "document.pdf"
        with copy.open("xb") as output:
            remaining = MAX_CONTAINER_BYTES
            while remaining and (block := source.read(min(1024 * 1024, remaining))):
                output.write(block)
                remaining -= len(block)
            if source.read(1):
                return ""
        return _read_pdf_output(copy, reader_path)


def read_text(path: Path) -> str | None:
    """Return searchable text, or None when only the filename can be indexed."""
    path = Path(path)
    extension = path.suffix.casefold()
    if extension not in READABLE_EXTENSIONS:
        return None
    try:
        before = path.lstat()
        if not _local_regular(before) or not before.st_size:
            return None
        if extension in (".pdf", ".docx", ".epub") and before.st_size > MAX_CONTAINER_BYTES:
            return None
        with path.open("rb") as source:
            opened = os.fstat(source.fileno())
            if not _local_regular(opened) or _file_stamp(opened) != _file_stamp(before):
                return None
            if extension == ".pdf":
                value = _read_pdf(source)
            elif extension in (".docx", ".epub"):
                value = _read_zip(source, extension)
            else:
                data = source.read(MAX_TEXT_BYTES + 1)
                value = _decode(data[:MAX_TEXT_BYTES], truncated=len(data) > MAX_TEXT_BYTES)
                if extension in HTML_EXTENSIONS:
                    value = _read_html(value)
            if _file_stamp(os.fstat(source.fileno())) != _file_stamp(before):
                return None
        after = path.lstat()
        if _local_regular(after) and _file_stamp(after) == _file_stamp(before):
            return _clean(value) or None
    except (OSError, ValueError, KeyError, RuntimeError, ElementTree.ParseError,
            BadZipFile, subprocess.SubprocessError, zlib.error):
        return None
    return None
