"""Select bounded attachment passages from full local text, without an index on disk."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass
from heapq import heappush, heappushpop
from pathlib import Path
import re


WINDOW_CHARS = 1_450
WINDOW_OVERLAP = 240
PASSAGE_TARGET = 700
MAX_PASSAGES = 10
MAX_CANDIDATES_PER_FILE = 48
MAX_QUERY_TERMS = 32
MAX_QUERY_CHARS = 8_000
WORD = re.compile(r"[^\W_]+")
PAGE_REQUEST = re.compile(
    r"\bpages?\s*(?:#|:|no\.?\s+)?\s*(\d{1,6})(?!\d)"
    r"(?:\s*(?:[-–—]|to\b|through\b)\s*(?:page\s+)?(\d{1,6})(?!\d))?",
    re.IGNORECASE,
)
PAGE_LABEL = re.compile(r"^\s*page\s+(\d+)\b", re.IGNORECASE)
CLAUSE_BREAK = re.compile(
    r"(?<=[!?;])\s*|,\s*(?:and|also)\s+"
    r"|\s+(?:and|also)\s+(?=(?:what|which|how|when|where|why|find|explain)\b)",
    re.IGNORECASE,
)
SOURCE_NAMES = {
    ".docx": re.compile(r"\b(?:Word|DOCX)\b", re.IGNORECASE),
    ".epub": re.compile(r"\b(?:EPUB|e-book|ebook)\b", re.IGNORECASE),
    ".txt": re.compile(r"\b(?:TXT|text file)\b", re.IGNORECASE),
    ".md": re.compile(r"\b(?:Markdown|MD file)\b", re.IGNORECASE),
    ".csv": re.compile(r"\bCSV\b", re.IGNORECASE),
}
QUOTED = re.compile(r'["“]([^"”]{2,120})["”]')
DEFAULT_SUMMARY = re.compile(
    r"(?:please\s+)?(?:summari[sz]e|summarise)\s+"
    r"(?:what is visible or written in )?(?:these|this|the|all)\s+"
    r"(?:attached\s+)?(?:files?|attachments?|documents?|reports?)\s*[.?!]?",
    re.IGNORECASE,
)
STOP_WORDS = frozenset("""
    a about all also am an and any are as at be been before being both but by can compare could did do does
    each either explain file files find for from give had has have how i if in into is it its list me mention
    more most much my of on or other our out page pages per please report reports say says section sections
    see should show so some than that the their them then there these they this those through to us use
    using very was were what whatever when where whether which who why will with would you your
    attached attachment attachments content contents details document documents excerpt excerpts
    information mentioned described summarize summarise summary tell text contain contains pdf
    word docx txt epub ebook markdown csv
""".split())


@dataclass(frozen=True, slots=True)
class Passage:
    file: str
    location: str
    text: str


@dataclass(frozen=True, slots=True)
class _Candidate:
    order: int
    document: int
    section: int
    start: int
    end: int
    score: float
    terms: frozenset[str]
    body_terms: frozenset[str]


def _term(word):
    word = word.casefold()
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def _words(text):
    return [_term(match[0]) for match in WORD.finditer(text) if match[0].casefold() not in STOP_WORDS]


def _question_terms(question):
    pages = tuple(tuple(sorted((int(start), int(end or start)))) for start, end in PAGE_REQUEST.findall(question))
    cleaned = PAGE_REQUEST.sub(" ", question)
    tokens = _words(cleaned)
    terms = frozenset(list(dict.fromkeys(tokens))[:MAX_QUERY_TERMS])
    pairs = frozenset((first, second) for first, second in zip(tokens, tokens[1:])
                      if first in terms and second in terms)
    phrases = tuple(phrase.casefold().strip() for phrase in QUOTED.findall(cleaned) if phrase.strip())
    return terms, pairs, phrases, pages


def _other_questions(documents, question):
    clauses = [clause for clause in CLAUSE_BREAK.split(question) if clause.strip() and not PAGE_REQUEST.search(clause)]
    supplemental = {}
    for index, (filename, _) in enumerate(documents):
        path = Path(filename)
        expected_type = SOURCE_NAMES.get(path.suffix.casefold())
        stem = path.stem.casefold()
        named = re.compile(rf"(?<!\w){re.escape(stem)}(?!\w)") if len(stem) >= 3 else None
        related = " ".join(clause for clause in clauses if (
            (expected_type is not None and expected_type.search(clause))
            or (named is not None and named.search(clause.casefold()))
        ))
        terms, pairs, phrases, _ = _question_terms(related)
        if terms or phrases:
            supplemental[index] = terms, pairs, phrases
    return supplemental


def _windows(text):
    start = 0
    while start < len(text):
        end = min(start + WINDOW_CHARS, len(text))
        if end < len(text):
            # Prefer a paragraph or word boundary without skipping over the overlap.
            lower = start + WINDOW_CHARS * 3 // 4
            boundary = text.rfind("\n", lower, end)
            if boundary < 0:
                boundary = text.rfind(" ", lower, end)
            if boundary >= lower:
                end = boundary + 1
        yield start, end
        if end == len(text):
            break
        start = end - WINDOW_OVERLAP


def _scan(documents, primary, pages, supplemental, check_cancelled):
    retained = {}
    counts = Counter()
    order = 0
    for di, (filename, sections) in enumerate(documents):
        best = []
        best_for_term = {}
        filename_words = _words(filename)
        for si, section in enumerate(sections):
            check_cancelled()
            page = PAGE_LABEL.match(section.location)
            explicitly_paged = bool(pages and page is not None)
            if explicitly_paged:
                number = int(page[1])
                if not any(first <= number <= last for first, last in pages):
                    continue
            if pages and page is None:
                if di not in supplemental:
                    continue
                terms, pairs, phrases = supplemental[di]
            else:
                terms, pairs, phrases = primary
            file_terms = terms.intersection(filename_words)
            label_words = terms.intersection(_words(section.location))
            label = section.location.casefold()
            label_phrases = sum(phrase in label for phrase in phrases)
            exact_label = bool(label_words and terms <= label_words)
            for start, end in _windows(section.text):
                check_cancelled()
                text = section.text[start:end]
                words = _words(text)
                matches = Counter(word for word in words if word in terms)
                body_terms = frozenset(matches)
                phrases_found = sum(phrase in text.casefold() for phrase in phrases)
                if not (body_terms or exact_label or label_phrases or phrases_found or explicitly_paged):
                    continue
                counts.update(body_terms)
                pair_count = len(pairs.intersection(zip(words, words[1:])))
                score = (
                    4 * len(body_terms) + .2 * sum(min(count, 3) for count in matches.values())
                    + 2.5 * len(label_words) + 2 * pair_count + 5 * phrases_found + 7 * label_phrases
                    + min(2, len(file_terms)) + (9 if explicitly_paged else 0)
                )
                candidate = _Candidate(order, di, si, start, end, score, body_terms | label_words, body_terms)
                option = (score, -order, candidate)
                order += 1
                if len(best) < MAX_CANDIDATES_PER_FILE:
                    heappush(best, option)
                else:
                    heappushpop(best, option)
                for term in body_terms:
                    previous = best_for_term.get(term)
                    if previous is None or option[:2] > previous[:2]:
                        best_for_term[term] = option
        for _, _, candidate in (*best, *best_for_term.values()):
            retained[candidate.order] = candidate
    return list(retained.values()), counts


def _choose(candidates, counts, limit, check_cancelled):
    found = set()
    files = Counter()
    selected = []
    while candidates and len(selected) < limit:
        check_cancelled()
        candidate = max(candidates, key=lambda item: (
            item.score + sum(3 / max(1, counts[term]) ** .35 for term in item.terms - found)
            + (1.5 if not files[item.document] else -.7 * files[item.document]),
            -item.order,
        ))
        selected.append(candidate)
        found.update(candidate.terms)
        files[candidate.document] += 1
        candidates = [item for item in candidates if item.order != candidate.order and not (
            item.document == candidate.document and item.section == candidate.section
            and item.start < candidate.end and candidate.start < item.end
        )]
    return selected


def _clip_near(text, allowance, anchor=0):
    if len(text) <= allowance:
        return text.strip()
    start = min(len(text) - allowance, max(0, anchor - allowance // 3))
    return text[start:start + allowance].strip()


def _relevant_passages(documents, selected, counts, phrases, budget, check_cancelled):
    passages = []
    for index, candidate in enumerate(selected):
        check_cancelled()
        filename, sections = documents[candidate.document]
        section = sections[candidate.section]
        text = section.text[candidate.start:candidate.end]
        allowance = min(WINDOW_CHARS, budget // (len(selected) - index))
        anchor = 0
        if len(text) > allowance:
            folded = text.casefold()
            phrase_positions = [position for phrase in phrases if (position := folded.find(phrase)) >= 0]
            if phrase_positions:
                anchor = phrase_positions[0]
            elif candidate.body_terms:
                positions = ((counts[term], match.start()) for match in WORD.finditer(text)
                             if (term := _term(match[0])) in candidate.body_terms)
                anchor = min(positions, default=(0, 0))[1]
        excerpt = _clip_near(text, allowance, anchor)
        if excerpt:
            passages.append(Passage(filename, section.location, excerpt))
            budget -= len(excerpt)
    return passages


def _summary(documents, budget, check_cancelled):
    records = []
    for filename, sections in documents:
        offsets = []
        length = 0
        for section in sections:
            check_cancelled()
            length += len(section.text)
            offsets.append(length)
        records.append((filename, sections, length, offsets))
    counts = [1] * len(records)
    spread = min(3 * len(records), budget // 180)
    desired = min(MAX_PASSAGES, max(len(records), budget // PASSAGE_TARGET, spread))
    while sum(counts) < desired:
        options = [index for index, (_, sections, length, _) in enumerate(records)
                   if counts[index] < max(len(sections), length // (PASSAGE_TARGET // 2))]
        if not options:
            break
        largest = max(options, key=lambda index: records[index][2] / counts[index])
        counts[largest] += 1
    passages = []
    remaining = sum(counts)
    for (filename, sections, length, offsets), count in zip(records, counts):
        for step in range(count):
            check_cancelled()
            allowance = min(WINDOW_CHARS, budget // remaining)
            remaining -= 1
            if allowance <= 0:
                continue
            position = round((length - 1) * step / (count - 1)) if count > 1 else 0
            index = bisect_right(offsets, position)
            beginning = offsets[index - 1] if index else 0
            section = sections[index]
            excerpt = _clip_near(section.text, allowance, position - beginning)
            if excerpt:
                passage = Passage(filename, section.location, excerpt)
                if passage not in passages:
                    passages.append(passage)
                    budget -= len(excerpt)
    return passages


def select_passages(documents, question, *, char_budget: int, check_cancelled, summarize=False) -> list[Passage]:
    """Return sourced passages in a strict text budget, or no hits for an unmatched question."""
    if type(char_budget) is not int or char_budget < 0:
        raise ValueError("Passage text requires a nonnegative character budget.")
    check_cancelled()
    available = tuple((name, tuple(section for section in sections if section.text and not section.text.isspace()))
                      for name, sections in documents)
    available = tuple((name, sections) for name, sections in available if sections)
    if not char_budget or not available:
        return []

    question = question.strip()[:MAX_QUERY_CHARS]
    if summarize or not question or DEFAULT_SUMMARY.fullmatch(question):
        return _summary(available, char_budget, check_cancelled)
    terms, pairs, phrases, pages = _question_terms(question)
    if not (terms or phrases or pages):
        return []
    supplemental = _other_questions(available, question) if pages else {}
    candidates, counts = _scan(available, (terms, pairs, phrases), pages, supplemental, check_cancelled)
    limit = min(MAX_PASSAGES, max(1, char_budget // PASSAGE_TARGET))
    selected = _choose(candidates, counts, limit, check_cancelled)
    return _relevant_passages(available, selected, counts, phrases, char_budget, check_cancelled)
