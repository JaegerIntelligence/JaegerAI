"""Save one of Maeve's chats as a Markdown file (pictures copied next to it) or a PDF (printed by Microsoft Edge,
which comes with Windows, so nothing extra to install)."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import base64
from datetime import datetime
import html
import mimetypes
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

EDGE_PATHS = (
    Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft/Edge/Application/msedge.exe",
    Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Microsoft/Edge/Application/msedge.exe",
)


def _when(created):
    return datetime.fromtimestamp(created).strftime("%b %d, %Y, %I:%M %p").replace(" 0", " ") if created else ""


def _clean(text):
    return re.sub(r"\n\n\[Tools used: .*\]\s*$", "", text or "", flags=re.S).strip()


def safe_name(title):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", title or "Maeve chat")
    return " ".join(name.split())[:80].rstrip(". ") or "Maeve chat"


def to_markdown(title, rows, path):
    """rows: (user text, Reply) pairs. Pictures and videos are copied into "<name> files" beside the file."""
    path = Path(path)
    files = path.with_name(path.stem + " files")
    lines = [f"# {title}", "", f"_Exported from Maeve on {_when(datetime.now().timestamp())}_", ""]
    for user, reply in rows:
        stamp = _when(reply.created)
        lines += [f"**You**{f' · {stamp}' if stamp else ''}", "", user.strip(), "",
                  "**Maeve**", "", _clean(reply.text), ""]
        for attachment in (reply.image, reply.video):
            if attachment and Path(attachment).is_file():
                files.mkdir(exist_ok=True)
                target = files / Path(attachment).name
                if not target.exists():
                    shutil.copy2(attachment, target)
                link = f"{files.name}/{target.name}".replace(" ", "%20")
                lines += [f"![{target.name}]({link})" if attachment == reply.image else f"[Video: {target.name}]({link})",
                          ""]
        lines += ["---", ""]
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def _inline(text):
    escaped = html.escape(text)
    escaped = re.sub(r"\*\*([^*\n]+)\*\*", r"<b>\1</b>", escaped)
    escaped = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", escaped)
    return escaped


def _body_html(text):
    parts = re.split(r"(?ms)^\s*```[^\n]*\n(.*?)(?:^\s*```[ \t]*$|\Z)", text)
    out = []
    for index, part in enumerate(parts):
        if index % 2:
            out.append(f"<pre>{html.escape(part.strip(chr(10)))}</pre>")
        elif part.strip():
            for paragraph in re.split(r"\n\s*\n", part.strip()):
                heading = re.match(r"^\s{0,3}#{1,6}\s+(.*)$", paragraph)
                if heading and "\n" not in paragraph:
                    out.append(f"<h3>{_inline(heading[1])}</h3>")
                else:
                    out.append("<p>" + "<br>".join(_inline(line) for line in paragraph.split("\n")) + "</p>")
    return "\n".join(out)


def to_html(title, rows):
    blocks = []
    for user, reply in rows:
        stamp = _when(reply.created)
        pictures = ""
        if reply.image and Path(reply.image).is_file():
            kind = mimetypes.guess_type(str(reply.image))[0] or "image/png"
            data = base64.b64encode(Path(reply.image).read_bytes()).decode("ascii")
            pictures = f'<img src="data:{kind};base64,{data}">'
        video = f'<p class="meta">Video: {html.escape(Path(reply.video).name)}</p>' if reply.video else ""
        blocks.append(f"""<div class="you"><div class="who">You<span>{stamp}</span></div>{_body_html(user)}</div>
<div class="maeve"><div class="who">Maeve</div>{_body_html(_clean(reply.text))}{pictures}{video}</div>""")
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>{html.escape(title)}</title><style>
body {{ font-family: "Segoe UI", sans-serif; font-size: 11pt; color: #222; margin: 0 8mm; }}
h1 {{ font-family: Georgia, serif; color: #8a2f6b; font-size: 20pt; margin-bottom: 2px; }}
.meta {{ color: #777; font-size: 9pt; }}
.who {{ font-weight: 600; color: #8a2f6b; margin-bottom: 4px; }} .who span {{ color: #888; font-weight: 400;
 margin-left: 8px; font-size: 9pt; }}
.you {{ background: #f6eef4; border-radius: 8px; padding: 8px 12px; margin: 14px 0 8px 15%; }}
.you .who {{ color: #a0407e; }}
.maeve {{ padding: 2px 4px 10px; border-bottom: 1px solid #eee; page-break-inside: auto; }}
pre {{ background: #f4f4f6; padding: 8px; border-radius: 6px; white-space: pre-wrap; font-size: 9pt; }}
code {{ background: #f4f4f6; padding: 0 3px; border-radius: 3px; }}
img {{ max-width: 100%; max-height: 180mm; border-radius: 6px; display: block; margin: 8px 0; }}
</style></head><body><h1>{html.escape(title)}</h1>
<p class="meta">Exported from Maeve on {_when(datetime.now().timestamp())}</p>
{''.join(blocks)}</body></html>"""


def find_edge():
    return next((path for path in EDGE_PATHS if path.is_file()), None)


def to_pdf(title, rows, path):
    edge = find_edge()
    if edge is None:
        raise RuntimeError("Saving as PDF uses Microsoft Edge, which wasn't found. Save as Markdown instead.")
    path = Path(path).resolve()
    with tempfile.TemporaryDirectory(prefix="maeve-export-") as work:
        page = Path(work) / "chat.html"
        page.write_text(to_html(title, rows), encoding="utf-8")
        # A separate, throwaway Edge profile, so this never touches the user's own browser or its sign-ins.
        subprocess.run([str(edge), "--headless=new", "--disable-gpu", "--no-first-run", "--no-pdf-header-footer",
                        f"--user-data-dir={Path(work) / 'profile'}", f"--print-to-pdf={path}", page.as_uri()],
                       capture_output=True, timeout=180,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if not path.is_file() or path.stat().st_size == 0:
        raise RuntimeError("Edge didn't produce the PDF. Try again, or save as Markdown.")
    return path


def export_chat(title, rows, path):
    path = Path(path)
    if path.suffix.casefold() == ".pdf":
        return to_pdf(title, rows, path)
    if path.suffix.casefold() not in (".md", ".markdown", ".txt"):
        path = path.with_suffix(".md")
    return to_markdown(title, rows, path)
