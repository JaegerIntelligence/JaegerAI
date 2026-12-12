"""Validate references and read passages from Crossway's ESV service."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from dataclasses import dataclass
from http.client import HTTPException
import json
import os
import re
from urllib.error import HTTPError
from urllib.parse import quote_plus, urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener


SOURCE = "https://www.esv.org/"
ENDPOINT = "https://api.esv.org/v3/passage/text/"
APPLICATION_URL = "https://api.esv.org/account/create-application/"
TRANSLATION = "English Standard Version"
BOOKS = (
    ("GEN", "Genesis", "Ge Gn"), ("EXO", "Exodus", "Ex Exod"), ("LEV", "Leviticus", "Lv"),
    ("NUM", "Numbers", "Nu Nm Nb"), ("DEU", "Deuteronomy", "Deut Dt"),
    ("JOS", "Joshua", "Josh Jos"), ("JDG", "Judges", "Jdg Jg Jdgs"),
    ("RUT", "Ruth", "Ru"), ("1SA", "1 Samuel", "1Sam 1Sa 1Sm"), ("2SA", "2 Samuel", "2Sam 2Sa 2Sm"),
    ("1KI", "1 Kings", "1Kgs 1Ki 1K"), ("2KI", "2 Kings", "2Kgs 2Ki 2K"),
    ("1CH", "1 Chronicles", "1Chron 1Chr 1Ch"), ("2CH", "2 Chronicles", "2Chron 2Chr 2Ch"),
    ("EZR", "Ezra", "Ezr"), ("NEH", "Nehemiah", "Neh Ne"), ("EST", "Esther", "Est Es"),
    ("JOB", "Job", "Jb"), ("PSA", "Psalm", "Psalms Ps Psa Pss"),
    ("PRO", "Proverbs", "Prov Pro Pr"), ("ECC", "Ecclesiastes", "Eccl Ecc Ec"),
    ("SOL", "Song of Solomon", "Song Songs So Canticles Sos"),
    ("ISA", "Isaiah", "Isa Is"), ("JER", "Jeremiah", "Jer Je"),
    ("LAM", "Lamentations", "Lam La"), ("EZE", "Ezekiel", "Ezek Eze Ezk"),
    ("DAN", "Daniel", "Dan Da Dn"), ("HOS", "Hosea", "Hos Ho"), ("JOE", "Joel", "Joe Jl"),
    ("AMO", "Amos", "Am"), ("OBA", "Obadiah", "Obad Ob"), ("JON", "Jonah", "Jon Jnh"),
    ("MIC", "Micah", "Mic Mi"), ("NAH", "Nahum", "Nah Na"), ("HAB", "Habakkuk", "Hab Hb"),
    ("ZEP", "Zephaniah", "Zeph Ze Zp"), ("HAG", "Haggai", "Hag Hg"),
    ("ZEC", "Zechariah", "Zech Zec Zc"), ("MAL", "Malachi", "Mal Ml"),
    ("MAT", "Matthew", "Matt Mat Mt"), ("MAR", "Mark", "Mrk Mar Mk Mr"),
    ("LUK", "Luke", "Luk Lk Lu"), ("JOH", "John", "John Jhn Jn"),
    ("ACT", "Acts", "Act Ac"), ("ROM", "Romans", "Rom Ro Rm"),
    ("1CO", "1 Corinthians", "1Cor 1Co"), ("2CO", "2 Corinthians", "2Cor 2Co"),
    ("GAL", "Galatians", "Gal Ga"), ("EPH", "Ephesians", "Eph Ep"),
    ("PHI", "Philippians", "Phil Php Pp"), ("COL", "Colossians", "Col Co"),
    ("1TH", "1 Thessalonians", "1Thess 1Thes 1Th"), ("2TH", "2 Thessalonians", "2Thess 2Thes 2Th"),
    ("1TI", "1 Timothy", "1Tim 1Ti 1Tm"), ("2TI", "2 Timothy", "2Tim 2Ti 2Tm"),
    ("TIT", "Titus", "Tit Ti"), ("PHM", "Philemon", "Philem Phm Pm"),
    ("HEB", "Hebrews", "Heb He"), ("JAM", "James", "Jas Jam Jm"),
    ("1PE", "1 Peter", "1Pet 1Pe 1Pt"), ("2PE", "2 Peter", "2Pet 2Pe 2Pt"),
    ("1JO", "1 John", "1John 1Jn 1Jo"), ("2JO", "2 John", "2John 2Jn 2Jo"),
    ("3JO", "3 John", "3John 3Jn 3Jo"), ("JUD", "Jude", "Jud Jd"),
    ("REV", "Revelation", "Rev Re Apocalypse"),
)


def book_key(name):
    name = re.sub(r"\.", "", name.casefold().strip())
    ordinals = {"first": "1", "second": "2", "third": "3", "i": "1", "ii": "2", "iii": "3"}
    name = re.sub(r"^(first|second|third|iii|ii|i)\s+",
                  lambda match: ordinals[match[1]], name)
    return "".join(name.split())


ALIASES = {
    book_key(label): (code, name)
    for code, name, aliases in BOOKS
    for label in (code, name, *aliases.split())
}
ALIASES["songofsongs"] = ("SOL", "Song of Solomon")

# Chapter counts shared by the ESV's 66 books, in canonical order.
CHAPTERS = dict(zip((code for code, _, _ in BOOKS), (
    50, 40, 27, 36, 34, 24, 21, 4, 31, 24, 22, 25, 29, 36, 10, 13, 10, 42, 150, 31, 12, 8,
    66, 52, 5, 48, 12, 14, 3, 9, 1, 4, 7, 3, 3, 3, 2, 14, 4,
    28, 16, 24, 21, 28, 16, 16, 13, 6, 6, 4, 4, 5, 3, 6, 4, 3, 1, 13, 5, 5, 3, 5, 1, 1, 1, 22,
), strict=True))


@dataclass(frozen=True)
class Reference:
    reference: str
    exceeds_inline_limit: bool = False

    @property
    def url(self):
        return f"{SOURCE}{quote_plus(self.reference, safe=':')}/"


def parse_reference(text):
    """Parse a chapter or a range of verses within a chapter."""
    text = text.strip().replace("–", "-").replace("—", "-")
    match = re.fullmatch(
        r"([1-3]?\s*[A-Za-z][A-Za-z. \t\d]*?)\s*(\d{1,3})"
        r"(?:\s*:\s*(\d{1,3})(?:\s*-\s*(\d{1,3}))?)?", text,
    )
    if not match:
        raise ValueError("Enter a chapter or verse range, such as Psalm 23 or John 3:16–18.")
    book, chapter_str, start, end = match.groups()
    code, name = ALIASES.get(book_key(book), (None, None))
    if code is None:
        raise ValueError(f"Bible book not found for “{book.strip()}”.")
    chapter = int(chapter_str)
    if not 1 <= chapter <= CHAPTERS[code]:
        raise ValueError(f"{name} has no chapter {chapter}.")
    # Crossway limits inline display to half a book. Only these chapters can exceed it.
    inline_limit = {"OBA": 10, "HAG": 19, "PHM": 12, "2JO": 6, "3JO": 7, "JUD": 12}.get(code)
    if start is None:
        return Reference(f"{name} {chapter}", inline_limit is not None and (code != "HAG" or chapter == 2))
    first, last = int(start), int(end or start)
    if not 1 <= first <= last <= 176:
        raise ValueError("Enter a positive verse number or a range in ascending order.")
    annotation = f"{first}-{last}" if first != last else str(first)
    return Reference(f"{name} {chapter}:{annotation}", inline_limit is not None and last - first + 1 > inline_limit)


def esv_key():
    return os.environ.get("MAEVE_ESV_API_KEY", "").strip()


def validate_key(key):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", key):
        raise ValueError("Enter the API key from your Crossway application.")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


HTTP = build_opener(NoRedirect())


def read_esv(reference, key):
    """Return the service's text for one reference without saving a local copy."""
    if reference.exceeds_inline_limit:
        raise ValueError("Read this longer passage on ESV.org, or choose a shorter range for the in-app reader.")
    query = urlencode({
        "q": reference.reference,
        "include-passage-references": "false",
        "include-first-verse-numbers": "true",
        "include-footnotes": "false",
        "include-headings": "false",
        "include-short-copyright": "false",
        "include-copyright": "true",
    })
    validate_key(key)
    request = Request(f"{ENDPOINT}?{query}", headers={"Authorization": f"Token {key}", "Accept": "application/json"})
    try:
        with HTTP.open(request, timeout=12) as response:
            payload = json.load(response)
    except HTTPError as error:
        if error.code in (401, 403):
            raise ValueError("Crossway rejected the ESV API key.") from None
        if error.code == 429:
            raise ValueError("Crossway is limiting lookups. Try again in a moment.") from None
        raise ValueError("Crossway couldn’t return this passage.") from None
    except (OSError, ValueError, HTTPException):
        raise ValueError("Couldn’t reach or read the ESV service.") from None
    if not isinstance(payload, dict) or not isinstance(payload.get("passages"), list):
        raise ValueError("Crossway returned an unexpected response.")
    parts = payload["passages"]
    if not parts or not all(isinstance(part, str) and part.strip() for part in parts):
        raise ValueError("Crossway didn’t find that ESV passage. Check the reference.")
    return "\n\n".join(part.strip() for part in parts)
