"""Extract bounded, location-labelled text from local PDF and Word documents."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from dataclasses import dataclass
import os
from pathlib import Path, PureWindowsPath
import posixpath
import re
from struct import unpack_from
import subprocess
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile
import zlib

from maeve_archives import _checked_directory, _checked_stat
from maeve_archives_readers import (
    BUNDLED_PDF_READER, CONTROL, MAX_BOOK_DIRECTORY_BYTES, MAX_BOOK_MEMBERS, MAX_CONTAINER_BYTES,
    PDF_READER, WORD_NS, _file_stamp, _local_regular, _xml,
)


DOCUMENT_EXTENSIONS = frozenset({".pdf", ".docx"})
MIB = 1024 * 1024
MAX_PDF_TEXT_BYTES = 16 * MIB
MAX_PDF_DIAGNOSTICS = 256 * 1024
MAX_DOCUMENT_SECTIONS = 50_000
MAX_XML_PART_BYTES = 16 * MIB
MAX_XML_TOTAL_BYTES = 32 * MIB
PDF_TIMEOUT = 60
HEADING_STYLE = re.compile(r"heading\s*([1-9])\Z", re.IGNORECASE)
WORD_WRAPPERS = frozenset({"sdt", "sdtContent", "customXml", "ins", "moveTo"})


@dataclass(frozen=True)
class DocumentSection:
    location: str
    text: str


def _check_source(path):
    if (not path.is_absolute() or ".." in path.parts or str(path).startswith(("\\\\", "//"))
            or any(ord(character) < 32 for character in str(path))):
        raise ValueError("Choose an available PDF or DOCX on a local drive.")
    if os.name == "nt" and any(":" in part or part.endswith((" ", ".")) or PureWindowsPath(part).is_reserved()
                               for part in path.parts[1:]):
        raise ValueError("Choose an available PDF or DOCX on a local drive.")
    try:
        _checked_directory(path.parent)
        info = _checked_stat(path, directory=False)
    except (OSError, ValueError) as error:
        raise ValueError("Choose an available PDF or DOCX on a local drive.") from error
    if not info.st_size:
        raise ValueError("The document is empty.")
    if info.st_size > MAX_CONTAINER_BYTES:
        raise ValueError(f"The document exceeds the {MAX_CONTAINER_BYTES // MIB} MiB file limit.")
    return info


def _clean(text):
    return CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n")).strip()


def _pdf_output(copy, executable, check_cancelled):
    command = [str(executable), "-cfg", "NUL" if os.name == "nt" else os.devnull, "-enc", "UTF-8",
               "-eol", "unix", str(copy), "-"]
    output, diagnostics = bytearray(), bytearray()
    overflow = Event()
    failed = []

    def capture(stream, destination, limit):
        try:
            while (block := stream.read(min(65536, limit + 1 - len(destination)))):
                if len(destination) + len(block) > limit:
                    overflow.set()
                    return
                destination.extend(block)
        except OSError as error:
            failed.append(error)

    try:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError as error:
        raise ValueError("The installed PDF text reader could not be started.") from error
    with process:
        threads = [Thread(target=capture, args=(stream, buffer, limit), daemon=True)
                   for stream, buffer, limit in ((process.stdout, output, MAX_PDF_TEXT_BYTES),
                                                 (process.stderr, diagnostics, MAX_PDF_DIAGNOSTICS))]
        for thread in threads:
            thread.start()
        deadline = monotonic() + PDF_TIMEOUT
        try:
            while process.poll() is None or any(thread.is_alive() for thread in threads):
                check_cancelled()
                if overflow.wait(.025):
                    break
                if monotonic() >= deadline:
                    raise ValueError(f"PDF text extraction exceeded {PDF_TIMEOUT} seconds.")
            if overflow.is_set():
                raise ValueError(f"The PDF exceeds the {MAX_PDF_TEXT_BYTES // MIB} MiB extracted-text limit "
                                 "or produced too many reader errors.")
            if failed:
                raise ValueError("The PDF reader output could not be read.") from failed[0]
            reason = diagnostics.decode("utf-8", errors="replace").casefold()
            if process.returncode or "syntax error" in reason:
                if process.returncode == 3 or any(word in reason for word in ("password", "encrypted", "permission")):
                    raise ValueError("The PDF is encrypted or restricts text extraction.")
                raise ValueError("The PDF is invalid or the installed reader could not extract its text.")
        finally:
            if process.poll() is None:
                process.kill()
            process.wait()
            for thread in threads:
                thread.join()
    return output


def _read_pdf(source, check_cancelled):
    executable = BUNDLED_PDF_READER if BUNDLED_PDF_READER.is_file() else PDF_READER
    if not executable.is_file():
        raise ValueError("The local PDF text reader is unavailable.")
    if b"%PDF-" not in source.read(1024):
        raise ValueError("The file does not have a valid PDF header.")
    source.seek(0)
    with TemporaryDirectory(prefix="maeve-document-") as directory:
        copy = Path(directory) / "source.pdf"
        remaining = MAX_CONTAINER_BYTES
        with copy.open("xb") as destination:
            while True:
                check_cancelled()
                block = source.read(min(MIB, remaining + 1))
                if not block:
                    break
                if len(block) > remaining:
                    raise ValueError(f"The PDF exceeds the {MAX_CONTAINER_BYTES // MIB} MiB file limit.")
                destination.write(block)
                remaining -= len(block)
        output = _pdf_output(copy, executable, check_cancelled)
    if output.count(b"\f") > MAX_DOCUMENT_SECTIONS:
        raise ValueError(f"The PDF exceeds the {MAX_DOCUMENT_SECTIONS:,}-page limit.")
    try:
        pages = output.decode("utf-8").split("\f")
    except UnicodeDecodeError as error:
        raise ValueError("The PDF reader returned invalid UTF-8 text.") from error
    if len(pages) < 2 or pages[-1].strip():
        raise ValueError("The PDF reader did not return reliable page boundaries.")
    result = []
    for number, text in enumerate(pages[:-1], 1):
        check_cancelled()
        result.append(DocumentSection(f"page {number}", _clean(text)))
    return tuple(result)


def _zip_directory(source):
    size = source.seek(0, os.SEEK_END)
    source.seek(max(0, size - 65_577))
    trailer = source.read(65_577)
    pointer = len(trailer)
    while (pointer := trailer.rfind(b"PK\x05\x06", 0, pointer)) >= 0:
        if pointer + 22 > len(trailer):
            continue
        disk, directory_disk, disk_items, items, directory_size, offset, comment = unpack_from("<4H2IH", trailer, pointer + 4)
        if pointer + 22 + comment != len(trailer):
            continue
        if disk or directory_disk or disk_items != items or trailer[max(0, pointer - 20):pointer - 16] == b"PK\x06\x07":
            raise ValueError("Split or ZIP64 Word documents are not supported.")
        if items > MAX_BOOK_MEMBERS or directory_size > MAX_BOOK_DIRECTORY_BYTES:
            raise ValueError("The Word document exceeds the ZIP directory limits.")
        if offset + directory_size > size - len(trailer) + pointer:
            break
        source.seek(0)
        return
    raise ValueError("The Word file is not a valid DOCX package. It may be encrypted or damaged.")


class _WordParts:
    def __init__(self, archive, check_cancelled):
        self.archive = archive
        self.check_cancelled = check_cancelled
        self.remaining = MAX_XML_TOTAL_BYTES
        infos = archive.infolist()
        self.entries = {item.filename: item for item in infos}
        if len(self.entries) != len(infos) or len(infos) > MAX_BOOK_MEMBERS:
            raise ValueError("The Word package has duplicate parts or exceeds the ZIP directory limits.")
        if any(item.flag_bits & 1 for item in infos):
            raise ValueError("Encrypted Word documents cannot be read.")

    def read(self, name):
        self.check_cancelled()
        info = self.entries.get(name)
        if info is None or info.is_dir():
            return None
        if info.file_size > min(MAX_XML_PART_BYTES, self.remaining):
            raise ValueError("The Word document exceeds the expanded XML size limit.")
        with self.archive.open(info) as source:
            data = source.read(info.file_size + 1)
        if len(data) != info.file_size:
            raise ValueError("The Word document contains an invalid XML part.")
        self.remaining -= len(data)
        return _xml(data)

    def relationships(self, path):
        folder, name = posixpath.split(path)
        root = self.read(posixpath.join(folder, "_rels", name + ".rels"))
        relations = {}
        for relation in () if root is None else root:
            if relation.tag.rsplit("}", 1)[-1] != "Relationship" or relation.get("TargetMode") == "External":
                continue
            uri = urlsplit(relation.get("Target", ""))
            if uri.scheme or uri.netloc or uri.query or uri.fragment:
                continue
            target = unquote(uri.path)
            if not target or "\\" in target:
                continue
            resolved = posixpath.normpath(target.lstrip("/") if target.startswith("/") else posixpath.join(folder, target))
            if resolved.startswith("../") or resolved in ("..", "."):
                continue
            relations[relation.get("Id")] = (relation.get("Type", "").rsplit("/", 1)[-1], resolved)
        return relations


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _blocks(parent, namespace, targets, check_cancelled):
    levels = [iter(parent)]
    while levels:
        child = next(levels[-1], None)
        if child is None:
            levels.pop()
            continue
        check_cancelled()
        tag = _local(child.tag)
        if child.tag.startswith(namespace):
            if tag in targets:
                yield child
            elif tag in WORD_WRAPPERS:
                levels.append(iter(child))
            elif tag == "altChunk":
                raise ValueError("Word documents with linked or imported body chunks are not supported.")
        elif tag == "AlternateContent":
            alternative = next((branch for branch in child if _local(branch.tag) in ("Choice", "Fallback")), None)
            if alternative is not None:
                levels.append(iter(alternative))


def _paragraph_text(paragraph, namespace, check_cancelled):
    pieces = []
    nodes = [paragraph]
    while nodes:
        check_cancelled()
        node = nodes.pop()
        tag = _local(node.tag)
        if node.tag.startswith(namespace):
            if tag in ("del", "moveFrom", "instrText", "delText", "pPr", "rPr"):
                continue
            if tag == "t":
                pieces.append(node.text or "")
            elif tag in ("br", "cr") or (tag == "p" and node is not paragraph):
                pieces.append("\n")
            elif tag in ("tab", "ptab"):
                pieces.append("\t")
            elif tag == "noBreakHyphen":
                pieces.append("\u2011")
            elif tag in ("footnoteReference", "endnoteReference"):
                if note_id := node.get(namespace + "id"):
                    pieces.append(f" [{tag.removesuffix('Reference').title()} ID {note_id}]")
        if tag == "AlternateContent":
            alternative = next((branch for branch in node if _local(branch.tag) in ("Choice", "Fallback")), None)
            if alternative is not None:
                nodes.append(alternative)
        else:
            nodes.extend(reversed(list(node)))
    return _clean("".join(pieces))


def _outline(element, namespace):
    level = element.find(f"{namespace}pPr/{namespace}outlineLvl")
    value = level.get(namespace + "val", "") if level is not None else ""
    return int(value) + 1 if value in "0123456789" and len(value) == 1 else None


def _style_levels(styles, namespace, check_cancelled):
    declared = {}
    for style in () if styles is None else styles.findall(namespace + "style"):
        check_cancelled()
        style_id = style.get(namespace + "styleId")
        if not style_id:
            continue
        name_node = style.find(namespace + "name")
        base_node = style.find(namespace + "basedOn")
        name = name_node.get(namespace + "val", "") if name_node is not None else ""
        base = base_node.get(namespace + "val", "") if base_node is not None else ""
        builtin = HEADING_STYLE.fullmatch(name) or HEADING_STYLE.fullmatch(style_id or "")
        declared[style_id] = (_outline(style, namespace) or (int(builtin[1]) if builtin else None), base)
    resolved = {}
    for style in declared:
        check_cancelled()
        chain = []
        visited = set()
        current = style
        level = None
        while current in declared and current not in visited and current not in resolved:
            check_cancelled()
            visited.add(current)
            chain.append(current)
            level, current = declared[current]
            if level is not None:
                break
        if level is None:
            if current in resolved:
                level = resolved[current]
            elif current not in visited and (builtin := HEADING_STYLE.fullmatch(current)):
                level = int(builtin[1])
        resolved.update((style_id, level) for style_id in chain)
    return resolved


class _WordSections:
    def __init__(self, namespace, check_cancelled):
        self.namespace = namespace
        self.check_cancelled = check_cancelled
        self.sections = []
        self.tables = 0

    def add(self, location, text):
        if not text:
            return
        if len(self.sections) >= MAX_DOCUMENT_SECTIONS:
            raise ValueError(f"The Word document exceeds the {MAX_DOCUMENT_SECTIONS:,}-section limit.")
        self.sections.append(DocumentSection(location, text))

    def blocks(self, parent, targets):
        return _blocks(parent, self.namespace, targets, self.check_cancelled)

    def paragraph(self, paragraph):
        return _paragraph_text(paragraph, self.namespace, self.check_cancelled)

    def table(self, table, under, depth=0):
        if depth > 64:
            raise ValueError("The Word document contains too many nested tables.")
        self.tables += 1
        title = f"{under} > Table {self.tables}" if under else f"Table {self.tables}"
        for row_number, row in enumerate(self.blocks(table, {"tr"}), 1):
            for number, cell in enumerate(self.blocks(row, {"tc"}), 1):
                self.region(cell, f"{title}, row {row_number}, cell {number}", depth + 1)

    def region(self, region, label, depth=0):
        paragraphs = []
        for block in self.blocks(region, {"p", "tbl"}):
            if _local(block.tag) == "tbl":
                self.add(label, "\n".join(paragraphs))
                paragraphs.clear()
                self.table(block, label, depth)
            elif text := self.paragraph(block):
                paragraphs.append(text)
        self.add(label, "\n".join(paragraphs))

    def body(self, body, style_levels):
        headings = []
        paragraphs = []
        ordinal = 0
        for block in self.blocks(body, {"p", "tbl"}):
            current = " > ".join(title for _, title in headings)
            if _local(block.tag) == "tbl":
                self.add(current, "\n".join(paragraphs))
                paragraphs.clear()
                self.table(block, current)
                continue
            ordinal += 1
            text = self.paragraph(block)
            if not text:
                continue
            level = _outline(block, self.namespace)
            if level is None:
                style = block.find(f"{self.namespace}pPr/{self.namespace}pStyle")
                style_id = style.get(self.namespace + "val", "") if style is not None else ""
                builtin = HEADING_STYLE.fullmatch(style_id)
                level = style_levels.get(style_id, int(builtin[1]) if builtin else None)
            if level is not None and level <= 9:
                self.add(current, "\n".join(paragraphs))
                paragraphs.clear()
                while headings and headings[-1][0] >= level:
                    headings.pop()
                title = " ".join(text.split())
                headings.append((level, title if len(title) <= 240 else title[:239] + "…"))
                paragraphs.append(text)
            elif current:
                paragraphs.append(text)
            else:
                self.add(f"Paragraph {ordinal}", text)
        self.add(" > ".join(title for _, title in headings), "\n".join(paragraphs))


def _read_word(source, check_cancelled):
    _zip_directory(source)
    with ZipFile(source) as archive:
        parts = _WordParts(archive, check_cancelled)
        root_links = parts.relationships("")
        main = next((path for kind, path in root_links.values() if kind == "officeDocument"), "word/document.xml")
        document = parts.read(main)
        namespace = next((prefix for prefix in WORD_NS if document is not None and document.tag == prefix + "document"), None)
        body = document.find(namespace + "body") if namespace else None
        if body is None:
            raise ValueError("The Word package does not contain a document body.")
        relationships = parts.relationships(main)
        folder = posixpath.dirname(main)
        styles = next((path for kind, path in relationships.values() if kind == "styles"), posixpath.join(folder, "styles.xml"))
        sections = _WordSections(namespace, check_cancelled)
        sections.body(body, _style_levels(parts.read(styles), namespace, check_cancelled))
        extras = dict.fromkeys((kind, path) for kind, path in relationships.values()
                               if kind in ("header", "footer", "footnotes", "endnotes"))
        for kind in ("footnotes", "endnotes"):
            if not any(item[0] == kind for item in extras):
                path = posixpath.join(folder, kind + ".xml")
                if path in parts.entries:
                    extras[kind, path] = None
        for kind, path in extras:
            part = parts.read(path)
            if part is None:
                raise ValueError("The Word document refers to a missing text part.")
            if kind in ("footnotes", "endnotes"):
                for note in part.findall(namespace + kind.removesuffix("s")):
                    if note.get(namespace + "type") in (None, "normal"):
                        label = f"{kind.removesuffix('s').title()} ID {note.get(namespace + 'id', 'unknown')}"
                        sections.region(note, label)
            else:
                sections.region(part, f"{kind.title()} ({posixpath.basename(path)})")
    return tuple(sections.sections)


def read_sections(path, check_cancelled):
    """Return all supported text in order, or raise a clear error when a bound is exceeded."""
    path = Path(path)
    extension = path.suffix.casefold()
    if extension not in DOCUMENT_EXTENSIONS:
        raise ValueError("Choose a PDF or DOCX document.")
    check_cancelled()
    initial = _file_stamp(_check_source(path))
    try:
        with path.open("rb") as source:
            opened = os.fstat(source.fileno())
            if not _local_regular(opened) or _file_stamp(opened) != initial:
                raise ValueError("The document changed before it could be read.")
            result = (_read_pdf if extension == ".pdf" else _read_word)(source, check_cancelled)
            if _file_stamp(os.fstat(source.fileno())) != initial:
                raise ValueError("The document changed while it was being read.")
        if _file_stamp(_checked_stat(path, directory=False)) != initial:
            raise ValueError("The document changed while it was being read.")
    except (BadZipFile, ElementTree.ParseError, KeyError, NotImplementedError, zlib.error) as error:
        raise ValueError("The Word document is invalid or uses an unsupported package format.") from error
    except OSError as error:
        raise ValueError("The document could not be read from the local drive.") from error
    check_cancelled()
    return result
