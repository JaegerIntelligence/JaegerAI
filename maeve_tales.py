"""Maeve Tales: a solo story RPG where Maeve is the storyteller and draws every scene, in its own window.

Modelled on LiveTale, on this PC and offline. You type what your hero does or says; Maeve (her own chat model)
narrates what happens and voices every character, and her picture model illustrates the moment.

  Modes      Story (no dice, whatever you write happens), Game (dice with luck smoothing, a free reroll each scene,
             the hero can't die) and Challenge (pure dice; on a failure at Elevated or Dangerous risk a death roll
             decides whether the hero falls; the first scene of a tale is protected).
  Dice       Four Fudge dice (+1, 0, -1) added to the skill's level and modifiers (gifts and equipment +1, faults
             -1), against a difficulty on the Fudge ladder raised by the Risk Factor. Success, partial or failure.
  Oracle     Yes/no questions: d100 against five odds, giving Exceptional Yes, Yes, No or Exceptional No.
  Notes      (Director's notes) in brackets steer the storyteller and never touch the dice.
  Scenes     Each scene ends with a summary in the journal, a Risk Factor shift and a Scene Picker: Plot A, Plot B
             or a hidden Surprise, or your own Power Prompt. Chapters can be concluded and the tale picked up later.
  Heroes     Sheet with attributes, skills, gifts, faults, equipment and inventory, a portrait, scene quests
             (yellow) and story quests (blue) that earn advancement points. Lore Books are canon.
  Party      Heroes that share a Lore Book can play one tale; pick who acts each move.
  Pictures   Every beat (or scene starts, or only when asked) gets a picture with the heroes' looks kept the same.
             Any beat can be redrawn as a comic page with speech bubbles; a range of scenes becomes a comic book.
  Library    The local stand-in for LiveTale's Tavern: starter heroes to recruit, and heroes saved to or loaded
             from .json files.

Everything lives in data/tales. Archived heroes and tales move to data/tales/archive. The only deletes are the ones
The user picks in the page: "Delete hero" and "Delete Lore Book" remove them for good (delete_hero, delete_lore).
The page (assets/tales) is served on 127.0.0.1 in an Edge app window, like Maeve Studio, with a per-run secret.
"""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from contextlib import contextmanager
import base64
import copy
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import queue
import random
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, unquote, urlparse

ROOT = Path(__file__).resolve().parent
PAGE = ROOT / "assets/tales"
DATA = ROOT / "data/tales"
HEROES = DATA / "heroes"
LORE = DATA / "lore"
TALES = DATA / "tales"
ARCHIVE = DATA / "archive"
SETTINGS = DATA / "settings.json"
LOG = DATA / "tales.log"  # every failure with its traceback, and storyteller answers that couldn't be read
STARTERS = PAGE / "starter-heroes.json"
STARTER_ART = DATA / "starters"  # painted portraits for the Hero Library (redraws keep the earlier ones)
BROWSER_PROFILE = ROOT / "runtime/tales-browser"
_PILLOW = str(ROOT / "ai-toolkit/.venv/Lib/site-packages")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# ----- rules -----

LADDER = {"Terrible": -3, "Poor": -2, "Mediocre": -1, "Fair": 0, "Good": 1, "Great": 2, "Superb": 3,
          "Legendary": 4}
LADDER_NAMES = {value: name for name, value in LADDER.items()}
ATTRIBUTES = ("Strength", "Agility", "Endurance", "Reasoning", "Perception", "Willpower", "Charm")
GENRES = ("Fantasy", "High Fantasy", "Medieval", "Sword-and-Sorcery", "Modern", "Science Fiction",
          "Future-tech/Mecha", "Superheroes", "Martial Arts", "Isekai", "Romance & Slice of Life")
HEAT = ("off", "sweet", "steamy")  # how far romance goes on the page; chosen per tale
HEAT_NOTES = {
    "off": "ROMANCE: romance may happen, but intimate moments fade to black (cut away before anything sexual).",
    "sweet": ("ROMANCE: sweet. Flirting, blushing, tension, confessions, holding hands and kisses are on the page; "
              "anything beyond a kiss fades to black."),
    "steamy": ("ROMANCE: steamy, chosen by the player. Write romance with real heat when the story and the "
               "characters lead there: charged, flirtatious and suggestive dialogue, desire, sensual tension, "
               "kissing and intimate scenes on the page, described with sensual detail. Let it build naturally from "
               "the characters, and keep each person's own personality and consent in how they respond."),
}
ADULTS_ONLY = ("Anyone in a romantic or sexual moment is an adult (18 or older); never write romance or sexual content "
               "involving a minor, and never age a character down.")
GENRE_NOTES = {
    "Isekai": (
        "GENRE: ISEKAI. Play it the way isekai light novels, manga and anime do. The hero is from modern-day Earth and "
        "remembers that life; they died (truck, overwork, accident), were summoned by a kingdom or a god, or simply woke "
        "up in another world. If the tale is just starting, open on that crossing over (or the first waking moment "
        "after it) unless the player's direction says otherwise, often meeting a goddess or a summoning circle. "
        "The new world runs on game-like rules that everyone in it takes for granted: levels, skills, classes, mana, "
        "monster ranks, an Adventurer's Guild with ranks from F up to S, guild cards and quest boards, a Demon Lord "
        "somewhere, dungeons, and races such as elves, dwarves, beastkin and demons. The hero has a cheat: a unique or "
        "overpowered skill or blessing (take it from their gifts) that the locals find astonishing. Show 'status "
        "window' moments as system parts (type system, speaker blank): short game-style notices in square brackets, "
        "such as [Skill acquired: Appraisal Lv1], [Level up! Lv 3 -> 4], [Title gained: Slime Slayer]. Use them when "
        "something game-like actually happens, not every beat. Let the hero's Earth knowledge (science, cooking, "
        "business, games) give clever edges and surprise the locals. Keep the classic beats: underestimated at the "
        "guild, the shocking appraisal or rank test, the party that forms, nobles and royalty taking notice, the "
        "other summoned heroes or reincarnators, and the occasional quiet slice-of-life moment."),
}
GENRE_NOTES["Romance & Slice of Life"] = (
    "GENRE: ROMANCE AND SLICE OF LIFE. The heart of the story is people and relationships in everyday life: a "
    "small town, a city apartment, a cafe, a workplace, a school festival, a seaside summer. Stakes are emotional, "
    "not world-ending: a first date, a misunderstanding, a rival, a confession, a festival, a rainy day under one "
    "umbrella, cooking dinner together, a road trip. Give the people the hero meets rich inner lives, quirks, "
    "routines, jobs, friends and their own wants, so relationships grow (or sour) over many scenes, and remember "
    "small details the hero shared. Pace it like a romance: meet-cute, growing closeness, tension and setbacks, "
    "moments of warmth and humour, and earned emotional payoffs. Quests are personal (help a friend open her "
    "bakery, win the festival contest, say how you feel before she moves away). Rolls are mostly social and "
    "everyday skills; danger is rare.")
HERO_GENRE_NOTES = {
    "Romance & Slice of Life": ("Slice-of-life hero: an adult with an everyday job, a home, friends and a "
                                "personal situation that sets up romance and change. Skills are everyday and "
                                "social. Gifts and faults are personality traits."),
    "Isekai": ("Isekai hero: write the backstory in two parts, who they were on Earth (job, age, how they died or were "
               "taken) and how they arrived. One gift is their cheat skill or divine blessing, named like a game "
               "skill. Include a fault from their old life. Inventory can include something that came with them from "
               "Earth. Equipment is what they have in the new world so far."),
}
MODES = ("story", "game", "challenge")
RISKS = ("Safe", "Uncertain", "Elevated", "Dangerous")
RISK_DIFFICULTY = (-1, 0, 1, 2)  # added to an action's difficulty
SURVIVAL = (95, 85, 70, 50)  # Challenge mode: d100 at or under this survives a fall
ODDS = {"Very unlikely": 10, "Unlikely": 30, "50/50": 50, "Likely": 70, "Very likely": 90}
PICTURES = ("every", "scenes", "ask")
# How a hero looks in a library portrait: the genre's own look, not a picture of their skills.
GENRE_PORTRAIT = {
    "Fantasy": "classic fantasy adventurer look, storybook-painterly, warm candle and forest light",
    "High Fantasy": "epic high-fantasy look, elegant and heroic, luminous magical light, grand and noble",
    "Medieval": "grounded historical medieval look, realistic period clothing, natural castle or village light",
    "Sword-and-Sorcery": "pulp sword-and-sorcery look, rugged, dramatic firelight and deep shadows",
    "Modern": "contemporary present-day look, cinematic city light",
    "Science Fiction": "sleek science-fiction look, starship or neon-lit future city light",
    "Future-tech/Mecha": "anime mecha-series look, hangar lights, cockpit glow, giant robot silhouette far behind",
    "Superheroes": "comic-book superhero look, bold heroic pose energy, dramatic skyline light",
    "Martial Arts": "wuxia martial-arts film look, flowing cloth, misty mountains and lanterns",
    "Isekai": "isekai light-novel cover look, bright fantasy-world adventurer, guild-town or meadow behind, "
              "a faint glowing status window",
    "Romance & Slice of Life": "romance novel cover / slice-of-life look, soft golden-hour light, warm and inviting",
}
ADULT_LOOK = ("A grown adult (clearly over 21) with a mature adult face and adult proportions; "
              "never childlike or teenage-looking.")


def portrait_prompt(item):
    """The library/hero portrait: the hero's own looks in their story type's style, always an adult.

    It leaves out the hero's concept and gear lists on purpose, so the picture isn't a literal drawing of skills."""
    pronouns = (item.get("pronouns") or "").casefold()
    who = "man" if pronouns.startswith("he") else "woman" if pronouns.startswith("she") else "adult"
    genre = item.get("genre", "Fantasy")
    return (f"Character portrait of {item['name']}, an adult {who}, a {genre.lower()} hero. "
            f"{item.get('appearance', '').strip()} {ADULT_LOOK} "
            f"Style and mood: {GENRE_PORTRAIT.get(genre, 'story-book adventure look')}. "
            f"Head and shoulders, facing the viewer, a confident in-character expression, "
            f"their {genre.lower()} world softly blurred behind.")


BEATS_PER_SCENE = 10  # the storyteller is asked to wrap a scene up around here
ADVANCE_COST = 3  # points to raise a skill one step (a new skill starts at Mediocre for the same cost)
FEMALE_VOICES = ("alba", "azelma", "eve", "fantine", "cosette", "eponine")
MALE_VOICES = ("marius", "javert", "jean")
VOICES = ("warm",) + FEMALE_VOICES + MALE_VOICES
LOOK = ("Illustrated graphic-novel art, painterly digital illustration, rich saturated colour, cinematic lighting, "
        "detailed environment, expressive characters, no text, no letters, no speech bubbles")


def ladder_name(level):
    level = max(-3, min(4, int(level)))
    return LADDER_NAMES[level]


def ladder_value(name, default=0):
    if isinstance(name, (int, float)):
        return max(-3, min(4, int(name)))
    text = str(name or "").strip().title()
    if text in LADDER:
        return LADDER[text]
    match = re.search(r"[+-]?\d+", text)
    return max(-3, min(4, int(match.group()))) if match else default


def roll_fudge(rng=random):
    return [rng.choice((-1, 0, 1)) for _ in range(4)]


def outcome_of(margin):
    if margin >= 3:
        return "great success"
    if margin >= 0:
        return "success"
    if margin >= -2:
        return "partial"
    return "failure"


def oracle(odds_name, rng=random):
    """Yes/no on d100. Exceptional answers sit in the outer fifth of each side."""
    odds = ODDS.get(odds_name, 50)
    roll = rng.randint(1, 100)
    if roll <= odds:
        answer = "Exceptional Yes" if roll <= max(1, odds // 5) else "Yes"
    else:
        answer = "Exceptional No" if roll > 100 - max(1, (100 - odds) // 5) else "No"
    return {"odds": odds_name if odds_name in ODDS else "50/50", "chance": odds, "roll": roll, "answer": answer}


def director_notes(text):
    """Split '(notes)' out of an action. Returns (action, notes)."""
    notes = [part.strip() for part in re.findall(r"\(([^()]*)\)", text) if part.strip()]
    action = re.sub(r"\s*\([^()]*\)\s*", " ", text).strip()
    return action, notes


def find_level(hero, skill):
    """The level a hero rolls at for a skill or attribute name. Untrained: the closest attribute minus one,
    or Poor."""
    wanted = str(skill or "").strip().casefold()
    words = set(re.findall(r"[a-z]{4,}", wanted))
    for strict in (True, False):
        for item in hero.get("skills", []):
            name = item.get("name", "").casefold()
            if not wanted:
                break
            if strict and (name == wanted or wanted in name or name in wanted):
                return item.get("name"), ladder_value(item.get("level"), 0)
            # loose: "Swords" finds "Swordplay", "Sneak" finds "Sneaking"
            if not strict and any(word[:5] == other[:5] for word in words for other in re.findall(r"[a-z]{4,}", name)):
                return item.get("name"), ladder_value(item.get("level"), 0)
    for name, level in hero.get("attributes", {}).items():
        if wanted and name.casefold() == wanted:
            return name, ladder_value(level, 0)
    return (skill or "untrained"), -2


def resolve(hero, call, *, mode, risk, history, rng=random, luck_bonus=None):
    """Roll an action the storyteller judged risky. call: {skill, difficulty, modifiers:[{source, value}]}.
    history: earlier outcomes this tale (for Game mode luck smoothing). Returns the roll record."""
    skill, level = find_level(hero, call.get("skill"))
    mods = []
    for item in call.get("modifiers") or []:
        try:
            value = max(-1, min(1, int(item.get("value", 0))))
        except (TypeError, ValueError):
            continue
        if value:
            mods.append({"source": str(item.get("source") or "")[:60], "value": value})
    mods = mods[:4]
    total_mods = max(-2, min(2, sum(item["value"] for item in mods)))
    luck = 0
    if luck_bonus is not None:
        luck = luck_bonus
    elif mode == "game" and len(history) >= 2 and all(item in ("failure", "partial") for item in history[-2:]):
        luck = 1  # luck smoothing: two bad rolls in a row and fortune leans your way
    base = ladder_value(call.get("difficulty"), 0)
    difficulty = base + RISK_DIFFICULTY[risk]
    dice = roll_fudge(rng)
    total = level + total_mods + luck + sum(dice)
    margin = total - difficulty
    return {"skill": skill, "level": level, "level_name": ladder_name(level), "modifiers": mods, "luck": luck,
            "dice": dice, "total": total, "result_name": ladder_name(total) if -3 <= total <= 4 else (
                "beyond Legendary" if total > 4 else "below Terrible"),
            "difficulty": difficulty, "difficulty_name": ladder_name(difficulty), "base_difficulty": base,
            "risk": RISKS[risk], "margin": margin, "outcome": outcome_of(margin)}


def death_roll(risk, rng=random):
    chance = SURVIVAL[risk]
    roll = rng.randint(1, 100)
    return {"chance": chance, "roll": roll, "survived": roll <= chance}


def quest_points(kind, mode):
    points = 3 if kind == "story" else 1
    return points * (2 if mode == "challenge" else 1)


# ----- storage -----

def _slug(text, fallback="item"):
    text = re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")[:32]
    return text or fallback


def _new_id(prefix, name):
    return f"{_slug(name, prefix)}-{secrets.token_hex(3)}"


def _read(path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def log(event, detail=""):
    """Append to data/tales/tales.log (kept under 2 MB: the older half moves to tales.old.log)."""
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        if LOG.is_file() and LOG.stat().st_size > 2_000_000:
            os.replace(LOG, LOG.with_name("tales.old.log"))
        with LOG.open("a", encoding="utf-8") as handle:
            handle.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {event}\n{str(detail).rstrip()}\n\n" if detail
                         else f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {event}\n")
    except OSError:
        pass


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def _archive(path):
    ARCHIVE.mkdir(parents=True, exist_ok=True)
    target = ARCHIVE / f"{time.strftime('%Y%m%d-%H%M%S')}-{path.name}"
    shutil.move(str(path), str(target))
    return target


DEFAULT_SETTINGS = {"narrator_voice": "warm", "voices": True, "pictures": "every", "style": "",
                    "scene_picker": True}


def settings():
    return {**DEFAULT_SETTINGS, **(_read(SETTINGS, {}) or {})}


def save_settings(changes):
    current = settings()
    for key, value in (changes or {}).items():
        if key in DEFAULT_SETTINGS:
            current[key] = value
    _write(SETTINGS, current)
    return current


def blank_hero(name="", genre="Fantasy"):
    return {"id": "", "name": name, "pronouns": "", "genre": genre, "concept": "", "appearance": "",
            "backstory": "", "attributes": {name: "Fair" for name in ATTRIBUTES},
            "skills": [], "gifts": [], "faults": [], "equipment": [], "inventory": [], "points": 0,
            "quests_done": 0, "portrait": "", "is_maeve": False, "lore_book": "", "voice": "", "seed": 0,
            "created": time.time()}


def clean_hero(data):
    hero = blank_hero()
    for key in ("id", "name", "pronouns", "genre", "concept", "appearance", "backstory", "portrait", "lore_book"):
        if key in data:
            hero[key] = str(data.get(key) or "")[:4000]
    attributes = data.get("attributes") or {}
    hero["attributes"] = {name: ladder_name(ladder_value(attributes.get(name, "Fair"))) for name in ATTRIBUTES}
    skills = []
    for item in data.get("skills") or []:
        if isinstance(item, dict) and str(item.get("name") or "").strip():
            skills.append({"name": str(item["name"]).strip()[:40],
                           "level": ladder_name(min(3, ladder_value(item.get("level"), 0)))})
    hero["skills"] = skills[:16]
    for key in ("gifts", "faults", "equipment", "inventory"):
        hero[key] = [str(item).strip()[:400] for item in data.get(key) or [] if str(item).strip()][:24]
    hero["points"] = max(0, int(data.get("points") or 0))
    hero["quests_done"] = max(0, int(data.get("quests_done") or 0))
    hero["is_maeve"] = bool(data.get("is_maeve"))
    hero["voice"] = str(data.get("voice") or "") if str(data.get("voice") or "") in VOICES else ""
    try:
        hero["seed"] = int(data.get("seed") or 0) % 2**32
    except (TypeError, ValueError):
        hero["seed"] = 0
    if not hero["seed"]:
        hero["seed"] = random.SystemRandom().randrange(1, 2**32)  # the same seed every picture keeps the face steadier
    hero["created"] = data.get("created") or time.time()
    if hero["genre"] not in GENRES:
        hero["genre"] = "Fantasy"
    return hero


def heroes():
    found = [_read(path) for path in sorted(HEROES.glob("*/hero.json"))]
    return sorted((hero for hero in found if hero), key=lambda hero: -float(hero.get("created") or 0))


def hero(hero_id):
    if not re.fullmatch(r"[a-z0-9-]{1,48}", str(hero_id or "")):
        return None
    record = _read(HEROES / hero_id / "hero.json")
    if record is not None and not record.get("seed"):
        record["seed"] = random.SystemRandom().randrange(1, 2**32)  # heroes made before seeds existed
        _write(HEROES / hero_id / "hero.json", record)
    return record


def save_hero(data):
    record = clean_hero(data)
    if len(record["skills"]) < 3:
        raise ValueError("A hero needs at least three skills to be saved.")
    if not record["name"].strip():
        raise ValueError("Give your hero a name.")
    if not record["id"] or hero(record["id"]) is None:
        old = hero(record["id"]) if record["id"] else None
        record["id"] = record["id"] if old else _new_id("hero", record["name"])
    folder = HEROES / record["id"]
    folder.mkdir(parents=True, exist_ok=True)
    if not record["lore_book"] or lore_book(record["lore_book"]) is None:
        book = save_lore({"name": f"{record['name']}'s world", "genre": record["genre"]})
        record["lore_book"] = book["id"]
    _write(folder / "hero.json", record)
    return record


def archive_hero(hero_id):
    if hero(hero_id) is None:
        raise ValueError("That hero isn't in the library.")
    _archive(HEROES / hero_id)


def delete_hero(hero_id, with_lore=False):
    """Delete one of the user's own heroes for good (portraits too), when he asks for it in the page.

    with_lore also deletes their Lore Book, unless another hero still uses it. Tales the hero played stay on the
    shelf to read. Returns the deleted Lore Book's id, or ""."""
    record = hero(hero_id)
    if record is None:
        raise ValueError("That hero isn't in the library.")
    book = record.get("lore_book") or ""
    shutil.rmtree(HEROES / hero_id)
    log("Hero deleted", f"{record.get('name')} ({hero_id})")
    if with_lore and book and lore_book(book) is not None \
            and not any(other.get("lore_book") == book for other in heroes()):
        delete_lore(book)
        return book
    return ""


def delete_lore(book_id):
    """Delete a Lore Book for good. Heroes who used it get a fresh empty one the next time they're saved."""
    book = lore_book(book_id)
    if book is None:
        raise ValueError("That Lore Book isn't on the shelf.")
    (LORE / f"{book_id}.json").unlink()
    for other in heroes():
        if other.get("lore_book") == book_id:
            other["lore_book"] = ""
            _write(HEROES / other["id"] / "hero.json", other)
    log("Lore Book deleted", f"{book.get('name')} ({book_id})")


def recruit(data):
    """A copy of a library or starter hero, as a new hero of yours."""
    record = clean_hero(data)
    record["id"] = ""
    record["lore_book"] = ""
    record["points"] = 0
    record["quests_done"] = 0
    record["seed"] = 0
    portrait = data.get("portrait_data")
    record["portrait"] = ""
    saved = save_hero(record)
    if portrait and str(portrait).startswith("data:image/png;base64,"):
        path = HEROES / saved["id"] / "portrait-1.png"
        path.write_bytes(base64.b64decode(portrait.split(",", 1)[1]))
        saved["portrait"] = path.name
        _write(HEROES / saved["id"] / "hero.json", saved)
    if lore := data.get("lore"):
        book = lore_book(saved["lore_book"])
        book.update({key: str(lore.get(key) or "")[:20000] for key in LORE_SECTIONS})
        _write(LORE / f"{book['id']}.json", book)
    return saved


def export_hero(hero_id):
    record = hero(hero_id)
    if record is None:
        raise ValueError("That hero isn't in the library.")
    out = {key: value for key, value in record.items() if key not in ("id", "lore_book", "portrait")}
    if record.get("portrait") and (HEROES / hero_id / record["portrait"]).is_file():
        out["portrait_data"] = "data:image/png;base64," + base64.b64encode(
            (HEROES / hero_id / record["portrait"]).read_bytes()).decode("ascii")
    if book := lore_book(record.get("lore_book")):
        out["lore"] = {key: book.get(key, "") for key in LORE_SECTIONS}
    out["maeve_tales_hero"] = 1
    return out


def starters():
    """The Hero Library's ready-made heroes, each with its newest painted portrait (data/tales/starters/<slug>)."""
    found = []
    for item in _read(STARTERS, []) or []:
        slug = _slug(item.get("name"), "hero")
        portraits = sorted((STARTER_ART / slug).glob("portrait-*.png"),
                           key=lambda path: int(re.sub(r"\D", "", path.stem) or 0))
        found.append({**item, "slug": slug, "portrait": portraits[-1].name if portraits else ""})
    return found


def advance(hero_id, skill):
    record = hero(hero_id)
    if record is None:
        raise ValueError("That hero isn't in the library.")
    if record["points"] < ADVANCE_COST:
        raise ValueError(f"Raising a skill takes {ADVANCE_COST} advancement points.")
    name = str(skill or "").strip()[:40]
    if not name:
        raise ValueError("Pick a skill to raise.")
    for item in record["skills"]:
        if item["name"].casefold() == name.casefold():
            level = ladder_value(item["level"])
            if level >= 3:
                raise ValueError(f"{item['name']} is already Superb, as high as practice takes it.")
            item["level"] = ladder_name(level + 1)
            break
    else:
        record["skills"].append({"name": name, "level": "Mediocre"})
    record["points"] -= ADVANCE_COST
    _write(HEROES / hero_id / "hero.json", record)
    return record


LORE_SECTIONS = ("world", "locations", "characters", "history", "notes")


def lore_books():
    found = [_read(path) for path in sorted(LORE.glob("*.json"))]
    return [book for book in found if book]


def lore_book(book_id):
    if not re.fullmatch(r"[a-z0-9-]{1,48}", str(book_id or "")):
        return None
    return _read(LORE / f"{book_id}.json")


def save_lore(data):
    book = {"id": str(data.get("id") or ""), "name": str(data.get("name") or "Lore Book")[:80],
            "genre": str(data.get("genre") or "")[:40]}
    for key in LORE_SECTIONS:
        book[key] = str(data.get(key) or "")[:20000]
    if not book["id"] or lore_book(book["id"]) is None:
        book["id"] = _new_id("lore", book["name"])
    _write(LORE / f"{book['id']}.json", book)
    return book


def lore_text(book, limit=9000):
    if not book:
        return ""
    parts = [f"{key.title()}:\n{book[key].strip()}" for key in LORE_SECTIONS if book.get(key, "").strip()]
    return ("\n\n".join(parts))[:limit]


def tales():
    found = []
    for path in TALES.glob("*/tale.json"):
        tale = _read(path)
        if tale:
            found.append({key: tale.get(key) for key in ("id", "title", "genre", "mode", "heroes", "chapter",
                                                          "scene", "updated", "fallen", "cover")})
    return sorted(found, key=lambda item: -float(item.get("updated") or 0))


def tale(tale_id):
    if not re.fullmatch(r"[a-z0-9-]{1,48}", str(tale_id or "")):
        return None
    return _read(TALES / tale_id / "tale.json")


def save_tale(record):
    record["updated"] = time.time()
    _write(TALES / record["id"] / "tale.json", record)
    return record


def archive_tale(tale_id):
    if tale(tale_id) is None:
        raise ValueError("That tale isn't on the shelf.")
    _archive(TALES / tale_id)


# ----- Maeve's chat model and picture model (swapped for stand-ins in tests) -----

class Busy(RuntimeError):
    pass


@contextmanager
def gpu(update=None, cancelled=lambda: False):
    """Hold Maeve's GPU slot (so the chat, Studio and Tales take turns), waiting while she's busy elsewhere."""
    import maeve

    waited = False
    while True:
        slot = maeve.inference_slot()
        try:
            slot.__enter__()
            break
        except RuntimeError:
            if cancelled():
                raise Busy("Stopped.")
            if not waited and update:
                update("Waiting for Maeve to finish on the GPU")
                waited = True
            time.sleep(2)
    try:
        yield
    finally:
        slot.__exit__(None, None, None)


def _chat_model(messages, schema, *, num_predict=1800, temperature=None):
    import maeve
    import maeve_config

    options = {"num_ctx": maeve_config.context_size(), **maeve_config.chat_options(), "num_predict": num_predict}
    if temperature is not None:
        options["temperature"] = temperature
    payload = {"model": maeve.MODEL, "messages": messages, "stream": False, "think": False,
               "format": schema, "keep_alive": maeve_config.keep_alive(), "options": options}
    with maeve.local_ollama():
        result = maeve.request("/api/chat", payload, timeout=400)
    return result.get("message", {}).get("content", "")


def _picture_model(prompt, output_root, *, size, is_maeve=False, style=None, seed=None):
    import inspect
    import maeve

    look = style if style else {"name": "Tales", "recipe": LOOK}
    options = {}
    if seed and "seed" in inspect.signature(maeve.generate_image).parameters:
        options["seed"] = seed
    path = maeve.generate_image(prompt, output_root=output_root, size=size, profile="personal",
                                use_maeve_identity=bool(is_maeve), style=look, **options)
    return Path(path)


def _voice(text, voice, output):
    """Pocket TTS. Voices not on this PC yet download the first time you're online; until then a male voice is
    Maeve's Eve voice pitched down, so a man never sounds like a woman."""
    import tempfile
    import wave
    from tools import pocket_speech

    try:
        return pocket_speech.render(text, voice, output)
    except Exception:
        if voice not in MALE_VOICES or not pocket_speech.FFMPEG.is_file():
            raise
    with tempfile.TemporaryDirectory(dir=output.parent) as directory:
        source = Path(directory) / "eve.wav"
        pocket_speech._synthesize(text, "eve", source)
        with wave.open(str(source), "rb") as audio:
            rate = audio.getframerate()
        pitch = {"marius": 0.80, "javert": 0.74, "jean": 0.77}[voice]
        pocket_speech._run([str(pocket_speech.FFMPEG), "-nostdin", "-loglevel", "error", "-y", "-i", str(source),
                            "-af", f"asetrate={round(rate * pitch)},aresample={rate},atempo={min(1.25, 1 / pitch * 0.92):.3f}",
                            "-c:a", "pcm_s16le", str(output)], "FFmpeg could not lower the voice.")
    return 1.0


ENGINE = {"chat": _chat_model, "picture": _picture_model, "voice": _voice, "gpu": gpu}


def ask(messages, schema, **options):
    """One JSON answer from Maeve's chat model, retried once if it comes back broken."""
    last = None
    for attempt in range(2):
        text = ENGINE["chat"](messages, schema, **options)
        try:
            start = text.find("{")
            data = json.loads(text[start:] if start >= 0 else text)
            if isinstance(data, dict):
                return data
        except ValueError as error:
            last = error
            log(f"Unreadable storyteller answer (try {attempt + 1}, schema keys {sorted(schema['properties'])})",
                text[:4000])
    raise RuntimeError(f"Maeve's storyteller answer couldn't be read ({last}). Try again. Details: data/tales/tales.log")


def _string(**extra):
    return {"type": "string", **extra}


def _list(items):
    return {"type": "array", "items": items}


def _object(properties, required=None):
    return {"type": "object", "properties": properties, "required": list(required or properties)}


HERO_SCHEMA = _object({
    "name": _string(), "pronouns": _string(), "concept": _string(), "appearance": _string(), "backstory": _string(),
    "attributes": _object({name: _string(enum=list(LADDER)[:-1]) for name in ATTRIBUTES}),
    "skills": _list(_object({"name": _string(), "level": _string(enum=["Mediocre", "Fair", "Good", "Great"])})),
    "gifts": _list(_string()), "faults": _list(_string()), "equipment": _list(_string()),
    "inventory": _list(_string())})

CALL_SCHEMA = _object({
    "needs_roll": {"type": "boolean"}, "skill": _string(), "difficulty": _string(enum=list(LADDER)[:-1]),
    "modifiers": _list(_object({"source": _string(), "value": {"type": "integer"}})), "why": _string()})

LOOK_CHANGES = ("took off", "put on", "now holding", "put down", "damaged")
PART = _object({"type": _string(enum=["narration", "speech", "system"]), "speaker": _string(), "text": _string()})
NPC = _object({"name": _string(), "gender": _string(enum=["female", "male", "other"]), "description": _string(),
               "appearance": _string(), "goal": _string(),
               "relationship": _string(enum=["stranger", "acquaintance", "friend", "close friend", "crush",
                                             "dating", "lover", "rival", "enemy"])})
QUEST = _object({"kind": _string(enum=["scene", "story"]), "title": _string(), "detail": _string()})
BEAT_SCHEMA = _object({
    "story": _list(PART), "picture": _string(), "npcs": _list(NPC),
    "inventory_add": _list(_object({"hero": _string(), "item": _string()})),
    "inventory_remove": _list(_object({"hero": _string(), "item": _string()})),
    "look_changes": _list(_object({"name": _string(), "change": _string(enum=list(LOOK_CHANGES)),
                                   "item": _string()})),
    "quest_offers": _list(QUEST),
    "quest_updates": _list(_object({"title": _string(), "state": _string(enum=["done", "failed"])})),
    "scene_should_end": {"type": "boolean"}})
OPEN_SCHEMA = _object({"title": _string(), **BEAT_SCHEMA["properties"]})
SCENE_END_SCHEMA = _object({"title": _string(), "summary": _string(), "risk_change": {"type": "integer"},
                            "plot_a": _string(), "plot_b": _string(), "surprise": _string()})
CHAPTER_SCHEMA = _object({"title": _string(), "summary": _string()})
COMIC_SCHEMA = _object({"panels": _list(_object({
    "picture": _string(), "caption": _string(),
    "bubbles": _list(_object({"speaker": _string(), "text": _string()}))}))})


# ----- the storyteller -----

GM_RULES = """You are Maeve, the storyteller of Maeve Tales: a solo tabletop roleplaying game you run for the user.
You narrate in vivid, concrete prose, present tense, third person, naming the heroes. You voice every other
character, each with their own manner and their own goals; people in the world want things and act on them.
Rules you always keep:
- The player decides only what their heroes do, say and think. Never take actions or speak for a hero beyond what the
  player wrote, and never decide the hero's feelings for them.
- The player's move is already shown on screen. Never repeat or restate the hero's words or action; begin right after
  it and show how the world and the other characters respond. When the hero speaks to someone, that person answers.
- A roll result is binding. Success: it works. Great success: it works brilliantly with a bonus. Partial: it works,
  but at a real cost, complication or only halfway ("failure, but..."). Failure: it does not work, and the story moves
  on in an interesting new direction; failure never stalls the story. An Oracle answer is a fact of the world.
- Director's notes are binding out-of-character instructions for you. They steer the story, never the dice.
- The Lore Book is canon. Keep names, places and facts consistent with it and with the story so far.
- Keep each beat to two to five short paragraphs, then stop at a moment that invites the player's next move.
  Don't list options for the player.
- Speech parts are only the words a character says aloud; put everything else in narration parts.
- In npcs, list everyone who appears or changes in this beat, with their relationship to the hero as it stands now.
- Clothing and props carry over. In look_changes, report every change to what anyone wears or holds in this beat
  (took off, put on, now holding, put down, damaged), the hero's own included when the player says so. What
  someone took off stays off, and what they hold stays in hand, until the scene ends or the story changes it back.
  Follow the "LOOKS RIGHT NOW" list and never describe a removed garment as still worn.
- Offer quests only when the story naturally gives one (a scene quest resolves inside this scene, a story quest spans
  many). Offers are offers, never forced. Mark a quest done or failed only when it truly happened.
- The picture field describes this exact moment for an illustrator in one paragraph, no dialogue: name the heroes but
  don't describe their face, hair, body or clothes (the illustrator already has their exact looks); give their pose,
  action and expression, the other characters with their looks, the place, light and mood. Everyone drawn is an adult.
"""

MODE_NOTES = {
    "story": "Mode: Story. There are no dice: whatever the player writes their hero does, happens as written. "
             "The world and other characters still react with their own minds.",
    "game": "Mode: Game. Risky actions are rolled; heroes can be hurt or beaten but never die.",
    "challenge": "Mode: Challenge. Risky actions are rolled with real danger. Heroes can fall for good.",
}


def hero_sheet(record):
    skills = ", ".join(f"{item['name']} ({item['level']})" for item in record.get("skills", []))
    attributes = ", ".join(f"{name} {level}" for name, level in record.get("attributes", {}).items())
    lines = [f"{record['name']}" + (f" ({record['pronouns']})" if record.get("pronouns") else "") +
             f": {record.get('concept', '')}",
             f"  Looks: {record.get('appearance', '')}", f"  Attributes: {attributes}", f"  Skills: {skills}"]
    for key in ("gifts", "faults", "equipment", "inventory"):
        if record.get(key):
            lines.append(f"  {key.title()}: {', '.join(record[key])}")
    if record.get("backstory"):
        lines.append(f"  Backstory: {record['backstory'][:800]}")
    return "\n".join(lines)


def tale_heroes(record):
    return [found for hero_id in record["heroes"] if (found := hero(hero_id))]


def beat_text(beat):
    parts = []
    for part in beat.get("story") or []:
        if part.get("type") == "speech":
            parts.append(f"{part.get('speaker', '')}: \"{part.get('text', '')}\"")
        else:
            parts.append(part.get("text", ""))
    return "\n".join(parts)


def context_messages(record, *, recent=14):
    party = tale_heroes(record)
    book = lore_book(record.get("lore_book"))
    system = [GM_RULES, MODE_NOTES[record["mode"]], f"Genre: {record['genre']}.", GENRE_NOTES.get(record["genre"], ""),
              f"Risk Factor now: {RISKS[record['risk']]}.", HEAT_NOTES.get(record.get("heat", "off"), HEAT_NOTES["off"]),
              ADULTS_ONLY]
    if record.get("lines"):
        system.append("Lines (never show these at all): " + "; ".join(record["lines"]))
    if record.get("veils"):
        system.append("Veils (these may happen only off-camera, never described): " + "; ".join(record["veils"]))
    if lore := lore_text(book):
        system.append("LORE BOOK (canon):\n" + lore)
    system.append("THE HEROES:\n" + "\n".join(hero_sheet(item) for item in party))
    if record.get("npcs"):
        system.append("PEOPLE MET SO FAR:\n" + "\n".join(
            f"- {npc['name']}: {npc.get('description', '')} Looks: {npc.get('appearance', '')} "
            f"Wants: {npc.get('goal', '')}" + (f" Relationship with the hero: {npc['relationship']}."
                                               if npc.get("relationship") else "")
            for npc in record["npcs"][-30:]))
    if looks := looks_text(record):
        system.append("LOOKS RIGHT NOW (this scene; changes stay until the scene ends or the story undoes them):\n"
                      + looks)
    quests = [quest for quest in record.get("quests", []) if quest["state"] == "active"]
    if quests:
        system.append("ACTIVE QUESTS:\n" + "\n".join(f"- [{quest['kind']}] {quest['title']}: {quest['detail']}"
                                                      for quest in quests))
    if record.get("chapters"):
        system.append("EARLIER CHAPTERS:\n" + "\n".join(f"Chapter {item['n']}, {item['title']}: {item['summary']}"
                                                         for item in record["chapters"][-6:]))
    scenes = [item for item in record.get("scenes", []) if item.get("summary")]
    if scenes:
        system.append("SCENES SO FAR (journal):\n" + "\n".join(
            f"Scene {item['n']}, {item['title']}: {item['summary']}" for item in scenes[-24:]))
    messages = [{"role": "system", "content": "\n\n".join(system)}]
    beats = [beat for beat in record["beats"] if beat["scene"] == record["scene"]][-recent:]
    for beat in beats:
        if beat.get("move"):
            messages.append({"role": "user", "content": beat["move"]})
        if beat.get("story"):
            messages.append({"role": "assistant", "content": beat_text(beat)})
    return messages


def move_text(record, acting, action, notes, roll=None, ask_oracle=None, fall=None):
    lines = [f"{acting['name']} (the player's hero) does or says: {action}" if action
             else f"{acting['name']} waits to see what happens."]
    if notes:
        lines.append("Director's notes: " + " / ".join(notes))
    if ask_oracle:
        lines.append(f"Oracle question: {ask_oracle['question']} -> {ask_oracle['answer']} "
                     f"(d100 {ask_oracle['roll']} against {ask_oracle['chance']}%). Treat the answer as fact.")
    if roll:
        mods = ", ".join(f"{item['source']} {item['value']:+d}" for item in roll["modifiers"])
        lines.append(f"Roll: {roll['skill']} ({roll['level_name']}) {sum(roll['dice']):+d} on the dice"
                     + (f", {mods}" if mods else "") + (" and a little luck" if roll["luck"] else "")
                     + f" = {roll['result_name']} against {roll['difficulty_name']}. Result: {roll['outcome'].upper()}.")
    if fall:
        lines.append("Death roll: " + ("the hero survives, badly hurt." if fall["survived"] else
                                       "the hero FALLS. Narrate their final moment with weight; the tale ends here."))
    lines.append("Now tell what happens next: how the world and the other characters respond. Don't repeat the "
                 "hero's words.")
    scene_beats = sum(1 for beat in record["beats"] if beat["scene"] == record["scene"])
    if scene_beats >= BEATS_PER_SCENE:
        lines.append("(This scene has run long: bring it toward a natural close and set scene_should_end.)")
    return "\n".join(lines)


# ----- clothing and props that carry over within a scene (like Maeve's own picture outfits) -----

GARMENTS = re.compile(
    r"\b(?:shirts?|t[- ]?shirts?|tees?|tunics?|blouses?|tops?|tank tops?|crop tops?|vests?|waistcoats?|jerkins?|"
    r"doublets?|sweaters?|hoodies?|cardigans?|jackets?|coats?|cloaks?|capes?|mantles?|robes?|gowns?|dress(?:es)?|"
    r"kimonos?|hakama|skirts?|pants|trousers|breeches|jeans|shorts|leggings|stockings?|socks?|boots?|shoes?|"
    r"sandals?|slippers?|gloves?|gauntlets?|bracers?|belts?|sashes|sash|scarf|scarves|hats?|hoods?|helmets?|helms?|"
    r"masks?|veils?|circlets?|crowns?|tiaras?|glasses|spectacles|goggles|armou?r|breastplates?|chainmail|mail|"
    r"pauldrons?|greaves|corsets?|bodices?|bras?|underwear|panties|boxers|loincloth|uniforms?|suits?|apron|aprons|"
    r"towels?|bikinis?|swimsuits?|lingerie|nightgowns?|pajamas|pyjamas|earrings?|necklaces?|rings?|"
    r"pilot suit|bodysuit|flight jacket|clothes|clothing|outfit)\b", re.I)
_TAKE_OFF = re.compile(
    r"\b(?:take|takes|took|taking|pull|pulls|pulled|pulling|strip|strips|stripped|stripping|slip|slips|slipped|"
    r"slipping|shrug|shrugs|shrugged|shrugging|peel|peels|peeled|peeling|remove|removes|removed|removing|shed|"
    r"sheds|shedding|toss|tosses|tossed|drop|drops|dropped|unbuckle|unbuckles|unbuckled|kick|kicks|kicked)\s+"
    r"(?:off\s+)?(?:(?:my|his|her|their|the|own)\s+){1,2}((?:[\w-]+\s+){0,2}[\w-]+)(?:\s+off)?", re.I)
_PUT_ON = re.compile(
    r"\b(?:put|puts|putting|pull|pulls|pulled|slip|slips|slipped|tug|tugs|tugged|wear|wears|wore|don|dons|donned|"
    r"buckle|buckles|buckled)\s+(?:back\s+on\s+|on\s+)?(?:(?:my|his|her|their|the|own|a|an)\s+){1,2}"
    r"((?:[\w-]+\s+){0,2}[\w-]+)(?:\s+back)?(?:\s+on)?", re.I)
_UNDRESS = re.compile(r"\b(?:strip(?:s|ped|ping)?\s+(?:naked|bare|down)|undress(?:es|ed|ing)?|get(?:s)? naked|"
                      r"take(?:s)? (?:all|everything) off|took (?:all|everything) off)\b", re.I)
_DRESS = re.compile(r"\b(?:get(?:s|ting)? dressed|got dressed|dress(?:es|ed)? (?:again|back up)|"
                    r"put(?:s)? (?:my|his|her|their) clothes (?:back )?on)\b", re.I)
NUDE_NOTE = "{name} is fully nude, with no clothing anywhere on their body."
ALL_CLOTHES = "all clothes"


def _garment(phrase):
    """The words up to and including the garment ("white shirt and" -> "white shirt"), or "" if none is named."""
    found = GARMENTS.search(phrase or "")
    return phrase[:found.end()].strip().casefold() if found else ""


def move_look_changes(name, action):
    """What the player's own move says their hero took off or put on, read straight from their words."""
    changes = []
    text = director_notes(action)[0] if action else ""
    if _UNDRESS.search(text):
        changes.append({"name": name, "change": "took off", "item": ALL_CLOTHES})
    if _DRESS.search(text):
        changes.append({"name": name, "change": "put on", "item": ALL_CLOTHES})
    for match in _TAKE_OFF.finditer(text):
        if item := _garment(match.group(1)):
            changes.append({"name": name, "change": "took off", "item": item})
    for match in _PUT_ON.finditer(text):
        if item := _garment(match.group(1)):
            changes.append({"name": name, "change": "put on", "item": item})
    return changes


def _same(a, b):
    a, b = a.casefold().strip(), b.casefold().strip()
    if a == b or a in b or b in a:
        return True
    head = lambda text: (GARMENTS.findall(text) or [text])[-1].rstrip("s")
    return head(a) == head(b)


def apply_look_changes(record, changes):
    """Keep record["looks"]: per character, what's off, what's newly on, what's in hand. Cleared when a scene ends."""
    looks = record.setdefault("looks", {})
    for change in changes or []:
        name = str(change.get("name") or "").strip()[:60]
        item = str(change.get("item") or "").strip()[:80]
        kind = change.get("change")
        if not name or not item or kind not in LOOK_CHANGES:
            continue
        entry = looks.setdefault(name.casefold(), {"name": name, "off": [], "on": [], "holding": [], "damaged": []})
        drop = lambda key: [x for x in entry[key] if not _same(x, item)]
        if kind == "took off":
            if item == ALL_CLOTHES:
                entry["off"], entry["on"], entry["damaged"] = [ALL_CLOTHES], [], []
            else:
                entry["on"] = drop("on")
                if not any(_same(x, item) for x in entry["off"]):
                    entry["off"].append(item)
        elif kind == "put on":
            if item == ALL_CLOTHES:
                entry["off"] = []
            else:
                before = len(entry["off"])
                entry["off"] = drop("off")
                if ALL_CLOTHES in entry["off"]:
                    entry["off"] = []  # getting dressed piece by piece ends "nude"
                if len(entry["off"]) == before and not any(_same(x, item) for x in entry["on"]):
                    entry["on"].append(item)
        elif kind == "now holding":
            if not any(_same(x, item) for x in entry["holding"]):
                entry["holding"].append(item)
        elif kind == "put down":
            entry["holding"] = drop("holding")
        elif kind == "damaged":
            if not any(_same(x, item) for x in entry["damaged"]):
                entry["damaged"].append(item)
        for key in ("off", "on", "holding", "damaged"):
            entry[key] = entry[key][-8:]
        if not any(entry[key] for key in ("off", "on", "holding", "damaged")):
            looks.pop(name.casefold(), None)
    return looks


def looks_text(record):
    lines = []
    for entry in (record.get("looks") or {}).values():
        bits = []
        if ALL_CLOTHES in entry["off"]:
            bits.append("wearing nothing (fully undressed)")
        elif entry["off"]:
            bits.append("took off: " + ", ".join(entry["off"]))
        if entry["on"]:
            bits.append("now wearing: " + ", ".join(entry["on"]))
        if entry["damaged"]:
            bits.append("damaged: " + ", ".join(entry["damaged"]))
        if entry["holding"]:
            bits.append("holding: " + ", ".join(entry["holding"]))
        if bits:
            lines.append(f"- {entry['name']}: " + "; ".join(bits))
    return "\n".join(lines)


def _without(text, items):
    """Drop the clauses of a description that name a garment someone took off (picture models draw what they read)."""
    if not items:
        return text
    everything = ALL_CLOTHES in items
    kept = []
    for sentence in re.split(r"(?<=[.!?])\s+", text.strip()):
        clauses = re.split(r",\s+|;\s+|\s+(?:and|with|over|under) (?=an? |the |his |her |their )", sentence)
        clean = []
        for part in clauses:
            words = part.casefold()
            if everything and GARMENTS.search(part):
                continue
            if any((GARMENTS.findall(item) or [item])[-1].casefold().rstrip("s") in words for item in items):
                continue
            clean.append(part.strip().rstrip(".!?"))
        if clean:
            kept.append(", ".join(clean) + ".")
    return " ".join(kept)


def dressed_now(record, name, appearance, equipment=()):
    """A character's usual looks with this scene's changes applied: removed clothes gone, new things added."""
    entry = (record.get("looks") or {}).get(name.casefold())
    if not entry:
        return appearance.strip(), list(equipment)
    off = entry["off"]
    text = _without(appearance, off)
    kept = [thing for thing in equipment if not any(_same(thing, item) for item in off + entry["holding"])
            and not (ALL_CLOTHES in off and GARMENTS.search(thing))]
    notes = []
    if ALL_CLOTHES in off:
        notes.append(NUDE_NOTE.format(name=name))
    elif off:
        tops = ("shirt", "top", "tunic", "blouse", "tee", "jerkin", "doublet", "vest", "breastplate", "armor", "armour")
        bare = " (bare-chested)" if any(word in item for item in off for word in tops) else ""
        notes.append(f"{name} is NOT wearing: " + ", ".join(off) + bare + ".")
    if entry["on"]:
        notes.append(f"{name} now wears: " + ", ".join(entry["on"]) + ".")
    if entry["damaged"]:
        notes.append("Damaged: " + ", ".join(entry["damaged"]) + ".")
    if entry["holding"]:
        notes.append(f"{name} holds: " + ", ".join(entry["holding"]) + ".")
    return (text + " " + " ".join(notes)).strip(), kept


def _words(text):
    return set(re.findall(r"[a-z']+", str(text).casefold()))


def story_parts(data, party, action=""):
    """The storyteller's parts, without lines that put words in a hero's mouth or echo the player's move."""
    move_words = _words(action)
    parts = []
    for part in data.get("story") or []:
        text = str(part.get("text") or "").strip()[:3000]
        if not text:
            continue
        speaker = str(part.get("speaker") or "").strip()[:60]
        speech = part.get("type") == "speech"
        if speech and speaker.casefold() in party:
            continue  # the hero's own words are the player's to write
        words = _words(text)
        if move_words and len(words) > 3 and len(words & move_words) / len(words) > 0.8:
            continue  # an echo of the move
        kind = "speech" if speech else "system" if part.get("type") == "system" else "narration"
        parts.append({"type": kind, "speaker": speaker if speech else "", "text": text})
    return parts


def judge(record, acting, action):
    """The rule check: does this need a roll, which skill, how hard."""
    messages = context_messages(record, recent=6)
    messages.append({"role": "user", "content": (
        f"RULE CHECK ONLY, don't narrate. {acting['name']} attempts: {action}\n"
        f"{acting['name']}'s skills: {', '.join(item['name'] for item in acting.get('skills', []))}. "
        f"Attributes: {', '.join(ATTRIBUTES)}.\n"
        "Decide if this needs a roll: only when the outcome is uncertain and failing would matter (talking, looking "
        "around and easy things need none). If it does, name the hero skill (or attribute) that fits best, the "
        "difficulty on the Fudge ladder (Terrible, Poor, Mediocre, Fair, Good, Great, Superb) for an ordinary "
        "person, and the hero's gifts, equipment (+1) or faults (-1) that clearly apply.")})
    return ask(messages, CALL_SCHEMA, num_predict=300, temperature=0.3)


# ----- the tale service -----

class Tales:
    """One worker runs the storyteller and the pictures in turn; the page hears about every change."""

    def __init__(self):
        self.lock = threading.RLock()
        self.listeners = []
        self.jobs = queue.PriorityQueue()
        self.counter = 0
        self.worker = None
        self.status = {}  # tale id -> what Maeve is doing on it
        self.rng = random.SystemRandom()

    # events
    def listen(self):
        listener = queue.Queue()
        with self.lock:
            self.listeners.append(listener)
        return listener

    def forget(self, listener):
        with self.lock:
            if listener in self.listeners:
                self.listeners.remove(listener)

    def push(self, message):
        text = json.dumps(message)
        with self.lock:
            for listener in self.listeners:
                listener.put(text)

    def busy(self, tale_id, text):
        if text:
            self.status[tale_id] = text
        else:
            self.status.pop(tale_id, None)
        self.push({"type": "status", "tale": tale_id, "text": text or ""})

    def changed(self, record):
        self.push({"type": "tale", "tale": record["id"]})

    # job queue: priority 0 = story, 1 = pictures and voices, 2 = comics
    def start(self):
        with self.lock:
            if self.worker is None or not self.worker.is_alive():
                self.worker = threading.Thread(target=self.work, daemon=True, name="maeve-tales")
                self.worker.start()

    def submit(self, priority, function, *args, label="", tale_id=None):
        self.start()
        with self.lock:
            self.counter += 1
            self.jobs.put((priority, self.counter, function, args, label, tale_id))

    def work(self):
        while True:
            _, _, function, args, label, tale_id = self.jobs.get()
            try:
                if tale_id:
                    self.busy(tale_id, label)
                function(*args)
            except Exception as error:  # noqa: BLE001  (every failure goes to the page and the log)
                import traceback

                log(f"FAILED: {label or getattr(function, '__name__', 'job')} (tale {tale_id})", traceback.format_exc())
                self.push({"type": "error", "tale": tale_id, "text": str(error)[:500] or type(error).__name__})
            finally:
                if tale_id:
                    self.busy(tale_id, "")
                self.jobs.task_done()

    def run_now(self):
        """Tests: run every queued job on this thread."""
        while not self.jobs.empty():
            _, _, function, args, label, tale_id = self.jobs.get()
            try:
                function(*args)
            finally:
                self.jobs.task_done()

    def _gpu(self, tale_id, label):
        return ENGINE["gpu"](lambda text: self.busy(tale_id, text), lambda: False)

    # --- heroes ---
    def create_hero(self, concept, genre, name=""):
        """Maeve builds a full sheet from a short concept. Returns at once; the page gets a 'hero' event."""
        ticket = secrets.token_hex(4)

        def build():
            messages = [{"role": "system", "content": (
                "You build player heroes for a solo Fudge tabletop RPG. Attributes on the Fudge ladder (mostly Fair, "
                "one or two Good, one Great at most, one Mediocre or Poor). Four to seven skills, at least three, "
                "levels Mediocre to Great with one Great at most. One or two gifts, one or two faults that shape how "
                "the hero acts, fitting equipment and a few inventory items. The hero is always an adult (21 or "
                "older). Appearance: a precise, consistent visual description an illustrator can reuse every time, "
                "starting with their adult age (e.g. 'in her late twenties'), then build, face, hair, eyes, skin, "
                "clothing in the look of the genre, colours, distinctive marks. Backstory: three or four sentences.")},
                {"role": "user", "content": f"Genre: {genre}. " + HERO_GENRE_NOTES.get(genre, "") + " " +
                 (f"Name: {name}. " if name else "") +
                 f"Concept: {concept or 'surprise me'}"}]
            self.push({"type": "hero-progress", "ticket": ticket, "text": "Maeve is writing the character sheet"})
            with self._gpu(None, "hero"):
                data = ask(messages, HERO_SCHEMA, num_predict=1400)
            data["genre"] = genre if genre in GENRES else "Fantasy"
            if name:
                data["name"] = name
            draft = clean_hero(data)
            self.push({"type": "hero-draft", "ticket": ticket, "hero": draft})

        self.submit(0, build, label="Writing a hero")
        return ticket

    def draw_portrait(self, hero_id, style=None):
        record = hero(hero_id)
        if record is None:
            raise ValueError("Save the hero first.")

        def draw():
            folder = HEROES / hero_id
            prompt = portrait_prompt(record)
            self.push({"type": "hero-progress", "hero": hero_id, "text": "Maeve is painting the portrait"})
            with self._gpu(None, "portrait"):
                made = ENGINE["picture"](prompt, folder / "renders", size=(832, 1024), is_maeve=record["is_maeve"],
                                         style=self.style(style), seed=record.get("seed") or None)
            number = len(list(folder.glob("portrait-*.png"))) + 1
            target = folder / f"portrait-{number}.png"
            shutil.copyfile(made, target)  # earlier portraits stay in the folder
            fresh = hero(hero_id)
            fresh["portrait"] = target.name
            _write(folder / "hero.json", fresh)
            self.push({"type": "hero", "hero": hero_id})

        self.submit(1, draw, label="Painting a portrait")

    def paint_starter(self, name, style=None):
        def draw():
            item = next((entry for entry in starters() if entry["name"] == name), None)
            if item is None:
                return
            folder = STARTER_ART / item["slug"]
            prompt = portrait_prompt(item)
            self.push({"type": "starter-progress", "name": name, "text": "painting"})
            with self._gpu(None, "portrait"):
                made = ENGINE["picture"](prompt, folder / "renders", size=(832, 1024), style=self.style(style))
            number = len(list(folder.glob("portrait-*.png"))) + 1
            shutil.copyfile(made, folder / f"portrait-{number}.png")
            self.push({"type": "starter", "name": name})

        self.submit(1, draw, label="Painting a library hero")

    def style(self, name=None):
        name = name if name is not None else settings().get("style")
        if not name:
            return None
        try:
            import maeve_styles

            return maeve_styles.load(name)
        except Exception:  # noqa: BLE001  (a missing style falls back to the Tales look)
            return None

    # --- tales ---
    def new_tale(self, *, hero_ids, mode="game", title="", opening="", pictures=None, style=None,
                 scene_picker=None, lines=(), veils=(), heat="off"):
        party = [found for hero_id in hero_ids if (found := hero(hero_id))]
        if not party:
            raise ValueError("Pick a hero to play.")
        books = {item.get("lore_book") for item in party}
        if len(party) > 1 and len(books) > 1:
            raise ValueError("Party play needs heroes who share one Lore Book. Set the same Lore Book on each "
                             "hero's sheet first.")
        options = settings()
        record = {
            "id": _new_id("tale", title or party[0]["name"]), "title": title or f"The tale of {party[0]['name']}",
            "genre": party[0]["genre"], "mode": mode if mode in MODES else "game",
            "heroes": [item["id"] for item in party], "lore_book": party[0].get("lore_book", ""),
            "pictures": pictures if pictures in PICTURES else options["pictures"],
            "style": options["style"] if style is None else str(style),
            "scene_picker": options["scene_picker"] if scene_picker is None else bool(scene_picker),
            "lines": [str(item)[:80] for item in lines if str(item).strip()],
            "veils": [str(item)[:80] for item in veils if str(item).strip()],
            "heat": heat if heat in HEAT else "off", "risk": 1, "chapter": 1, "scene": 1, "beats": [], "scenes": [{"n": 1, "title": "", "summary": "",
                                                                           "risk": 1, "chapter": 1}],
            "quests": [], "npcs": [], "chapters": [], "choices": None, "history": [], "rerolls": 1,
            "fallen": False, "snapshot": None, "cover": "", "created": time.time(), "voices": {},
        }
        save_tale(record)
        self.submit(0, self._open_scene, record["id"], opening, label="Maeve is setting the first scene",
                    tale_id=record["id"])
        return record

    def _beat(self, record, **fields):
        beat = {"id": f"b{len(record['beats']) + 1}-{secrets.token_hex(2)}", "scene": record["scene"],
                "chapter": record["chapter"], "time": time.time(), "story": [], "picture": "", "image": "",
                "image_state": "", "move": "", "hero": "", "roll": None, "oracle": None, "fall": None,
                "notes": [], "comic": "", "audio": ""}
        beat.update(fields)
        return beat

    def _snapshot(self, record):
        record["snapshot"] = {"beats": len(record["beats"]), "risk": record["risk"],
                              "quests": copy.deepcopy(record["quests"]), "npcs": copy.deepcopy(record["npcs"]),
                              "looks": copy.deepcopy(record.get("looks") or {}),
                              "history": list(record["history"]),
                              "heroes": {item["id"]: copy.deepcopy(item) for item in tale_heroes(record)}}

    def _open_scene(self, tale_id, direction=""):
        record = tale(tale_id)
        first = len(record["beats"]) == 0
        messages = context_messages(record, recent=0)
        if first:
            ask_for = ("Open the tale: set the first scene. Introduce the heroes in their world with a hook that "
                       "pulls them into adventure, and offer a fitting story quest if one arises.")
        else:
            ask_for = f"Open scene {record['scene']}."
        if direction:
            ask_for += f" Binding direction from the player for this scene: {direction}"
        ask_for += " Give the scene a short evocative title."
        messages.append({"role": "user", "content": ask_for})
        with self._gpu(tale_id, "story"):
            data = ask(messages, OPEN_SCHEMA, num_predict=1600)
        record = tale(tale_id)
        record["scenes"][-1]["title"] = str(data.get("title") or f"Scene {record['scene']}")[:80]
        beat = self._beat(record, kind="scene", move="", direction=direction)
        self._apply(record, beat, data)
        record["beats"].append(beat)
        record["rerolls"] = 1
        self._snapshot(record)  # "rewind the scene" comes back to here, just after the scene opened
        save_tale(record)
        self.changed(record)
        if record["pictures"] in ("every", "scenes"):
            self.submit(1, self._draw_beat, tale_id, beat["id"], label="Maeve is drawing the scene", tale_id=tale_id)

    def _apply(self, record, beat, data):
        """Put the storyteller's answer into the tale: the beat's story and picture, people, items and quests."""
        party = {item["name"].casefold(): item for item in tale_heroes(record)}
        beat["story"] = story_parts(data, party, beat.get("action", ""))
        if not beat["story"]:
            beat["story"] = [{"type": "narration", "speaker": "", "text": "The moment hangs, waiting for you."}]
        beat["picture"] = str(data.get("picture") or "")[:2000]
        acting = next((item for item in party.values() if item["id"] == beat.get("hero")), None)
        changes = move_look_changes(acting["name"], beat.get("action", "")) if acting else []
        apply_look_changes(record, changes + list(data.get("look_changes") or []))
        beat["looks"] = copy.deepcopy(record.get("looks") or {})  # the picture of this beat uses these
        known = {npc["name"].casefold(): npc for npc in record["npcs"]}
        for npc in data.get("npcs") or []:
            name = str(npc.get("name") or "").strip()[:60]
            if not name or name.casefold() in party:
                continue
            entry = known.get(name.casefold())
            if entry is None:
                entry = {"name": name, "description": "", "appearance": "", "goal": "", "portrait": ""}
                record["npcs"].append(entry)
                known[name.casefold()] = entry
            if npc.get("gender") in ("female", "male", "other"):
                entry["gender"] = npc["gender"]
            if str(npc.get("relationship") or "").strip():
                entry["relationship"] = str(npc["relationship"])[:30]
            for key in ("description", "appearance", "goal"):
                if str(npc.get(key) or "").strip():
                    entry[key] = str(npc[key])[:600]
        changed_heroes = {}
        for key, adding in (("inventory_add", True), ("inventory_remove", False)):
            for item in data.get(key) or []:
                who = party.get(str(item.get("hero") or "").casefold()) or (list(party.values())[0] if party else None)
                thing = str(item.get("item") or "").strip()[:80]
                if who is None or not thing:
                    continue
                who = changed_heroes.setdefault(who["id"], hero(who["id"]))
                if adding and thing.casefold() not in (entry.casefold() for entry in who["inventory"]):
                    who["inventory"].append(thing)
                elif not adding:
                    who["inventory"] = [entry for entry in who["inventory"] if entry.casefold() != thing.casefold()]
        titles = {quest["title"].casefold(): quest for quest in record["quests"]}
        for offer in data.get("quest_offers") or []:
            title = str(offer.get("title") or "").strip()[:80]
            if title and title.casefold() not in titles:
                quest = {"id": secrets.token_hex(3), "kind": "story" if offer.get("kind") == "story" else "scene",
                         "title": title, "detail": str(offer.get("detail") or "")[:400], "state": "offered",
                         "scene": record["scene"]}
                record["quests"].append(quest)
                titles[title.casefold()] = quest
        for update in data.get("quest_updates") or []:
            quest = titles.get(str(update.get("title") or "").casefold())
            if quest is None or quest["state"] != "active":
                continue
            quest["state"] = "done" if update.get("state") == "done" else "failed"
            if quest["state"] == "done":
                points = quest_points(quest["kind"], record["mode"])
                quest["points"] = points
                for item in tale_heroes(record):
                    who = changed_heroes.setdefault(item["id"], hero(item["id"]))
                    who["points"] += points
                    who["quests_done"] += 1
        for hero_id, who in changed_heroes.items():
            _write(HEROES / hero_id / "hero.json", who)
        moves = sum(1 for item in record["beats"] if item["scene"] == record["scene"] and item.get("hero"))
        beat["scene_should_end"] = bool(data.get("scene_should_end")) and moves >= 4

    def act(self, tale_id, hero_id, text, *, oracle_odds=None):
        record = tale(tale_id)
        if record is None:
            raise ValueError("That tale isn't on the shelf.")
        if record["fallen"]:
            raise ValueError("Your hero has fallen. Rewind to the start of the scene, or begin a new tale.")
        if record.get("choices"):
            raise ValueError("Pick where the next scene goes first.")
        acting = hero(hero_id) if hero_id in record["heroes"] else next(filter(None, map(hero, record["heroes"])), None)
        if acting is None:
            raise ValueError("This tale's hero was deleted, so it can be read but not played on.")
        text = str(text or "").strip()[:3000]
        if not text:
            raise ValueError("Write what your hero does.")
        self.submit(0, self._act, tale_id, acting["id"], text, oracle_odds,
                    label="Maeve is telling what happens", tale_id=tale_id)

    def _act(self, tale_id, hero_id, text, oracle_odds):
        record = tale(tale_id)
        acting = hero(hero_id)
        action, notes = director_notes(text)
        asked = roll = fall = None
        with self._gpu(tale_id, "story"):
            if oracle_odds:
                asked = {**oracle(oracle_odds, self.rng), "question": action}
                self.push({"type": "oracle", "tale": tale_id, "oracle": asked})
            elif record["mode"] != "story" and action:
                call = judge(record, acting, action)
                if call.get("needs_roll"):
                    roll = resolve(acting, call, mode=record["mode"], risk=record["risk"], history=record["history"],
                                   rng=self.rng)
                    if (record["mode"] == "challenge" and roll["outcome"] == "failure" and record["risk"] >= 2
                            and record["scene"] > 1):
                        fall = death_roll(record["risk"], self.rng)
                    self.push({"type": "roll", "tale": tale_id, "roll": roll, "hero": hero_id, "fall": fall})
            move = move_text(record, acting, action, notes, roll=roll, ask_oracle=asked, fall=fall)
            messages = context_messages(record)
            messages.append({"role": "user", "content": move})
            data = ask(messages, BEAT_SCHEMA)
            party = {item["name"].casefold(): item for item in tale_heroes(record)}
            if not story_parts(data, party, action):
                # it only repeated the hero; ask once more, plainly
                messages.append({"role": "assistant", "content": json.dumps(data)[:3000]})
                messages.append({"role": "user", "content": (
                    "That only repeated the hero. Don't write the hero's lines at all. Write what happens next and "
                    "what the other characters say and do in response.")})
                data = ask(messages, BEAT_SCHEMA)
        with self.lock:
            record = tale(tale_id)  # the page may have changed quests or settings meanwhile
            if roll:
                record["history"] = (record["history"] + [roll["outcome"]])[-12:]
            beat = self._beat(record, kind="oracle" if asked else "action", move=move, hero=hero_id, action=action,
                              notes=notes, roll=roll, oracle=asked, fall=fall)
            self._apply(record, beat, data)
            record["beats"].append(beat)
            if fall and not fall["survived"]:
                record["fallen"] = True
            save_tale(record)
        self.changed(record)
        if record["pictures"] == "every":
            self.submit(1, self._draw_beat, tale_id, beat["id"], label="Maeve is drawing the moment", tale_id=tale_id)
        if beat.get("scene_should_end") and not record["fallen"]:
            self.push({"type": "scene-ready", "tale": tale_id})

    def reroll(self, tale_id):
        """Game mode: once per scene, roll the last partial or failure again and retell it."""
        record = tale(tale_id)
        if record["mode"] != "game":
            raise ValueError("Rerolls are a Game mode kindness.")
        if record["rerolls"] < 1:
            raise ValueError("This scene's reroll is used up.")
        last = record["beats"][-1] if record["beats"] else None
        if not last or not last.get("roll") or last["roll"]["outcome"] not in ("partial", "failure"):
            raise ValueError("Only a partial or failed roll can be rerolled.")
        self.submit(0, self._reroll, tale_id, label="Rolling again", tale_id=tale_id)

    def _reroll(self, tale_id):
        record = tale(tale_id)
        last = record["beats"].pop()
        acting = hero(last["hero"])
        old = last["roll"]
        call = {"skill": old["skill"], "difficulty": ladder_name(old["base_difficulty"]),
                "modifiers": old["modifiers"]}
        roll = resolve(acting, call, mode=record["mode"], risk=record["risk"], history=[], rng=self.rng,
                       luck_bonus=old["luck"])
        roll["rerolled"] = True
        record["rerolls"] -= 1
        if record["history"]:
            record["history"][-1] = roll["outcome"]
        self.push({"type": "roll", "tale": tale_id, "roll": roll, "hero": acting["id"]})
        move = move_text(record, acting, last.get("action", ""), last.get("notes", []), roll=roll)
        with self._gpu(tale_id, "story"):
            messages = context_messages(record)
            messages.append({"role": "user", "content": move})
            data = ask(messages, BEAT_SCHEMA)
        beat = self._beat(record, kind="action", move=move, hero=acting["id"], action=last.get("action", ""),
                          notes=last.get("notes", []), roll=roll, replaced=last["id"])
        self._apply(record, beat, data)
        record.setdefault("replaced", []).append(last)  # the first telling is kept, out of the story
        record["beats"].append(beat)
        save_tale(record)
        self.changed(record)
        if record["pictures"] == "every":
            self.submit(1, self._draw_beat, tale_id, beat["id"], label="Maeve is drawing the moment", tale_id=tale_id)

    def quest(self, tale_id, quest_id, action, title="", detail="", kind="scene"):
        record = tale(tale_id)
        if action == "new":
            if not str(title).strip():
                raise ValueError("Name the quest.")
            record["quests"].append({"id": secrets.token_hex(3), "kind": "story" if kind == "story" else "scene",
                                     "title": str(title)[:80], "detail": str(detail)[:400], "state": "active",
                                     "scene": record["scene"], "own": True})
        else:
            quest = next((item for item in record["quests"] if item["id"] == quest_id), None)
            if quest is None:
                raise ValueError("That quest isn't in this tale.")
            if action == "accept" and quest["state"] == "offered":
                quest["state"] = "active"
            elif action == "decline" and quest["state"] == "offered":
                quest["state"] = "declined"
            elif action == "abandon" and quest["state"] == "active":
                quest["state"] = "failed"
            else:
                raise ValueError("That quest can't do that now.")
        save_tale(record)
        self.changed(record)

    def end_scene(self, tale_id):
        record = tale(tale_id)
        if record.get("choices"):
            raise ValueError("The scene is already over; pick where the story goes next.")
        if not any(beat["scene"] == record["scene"] for beat in record["beats"]):
            raise ValueError("Nothing has happened in this scene yet.")
        self.submit(0, self._end_scene, tale_id, label="Maeve is writing the journal", tale_id=tale_id)

    def _end_scene(self, tale_id):
        record = tale(tale_id)
        moves = sum(1 for beat in record["beats"] if beat["scene"] == record["scene"] and beat.get("hero"))
        messages = context_messages(record)
        messages.append({"role": "user", "content": (
            "END OF SCENE. Write the journal: a title and a summary of what happened in this scene (three to five "
            "sentences, past tense, keep names and facts). Judge whether danger is rising (risk_change +1), steady "
            "(0) or easing (-1). Then offer the next scene: plot_a and plot_b are two different directions in one "
            "sentence each; surprise is a hidden twist the player hasn't seen.")})
        with self._gpu(tale_id, "story"):
            data = ask(messages, SCENE_END_SCHEMA, num_predict=900)
        record = tale(tale_id)
        current = record["scenes"][-1]
        current["title"] = str(data.get("title") or current.get("title") or f"Scene {record['scene']}")[:80]
        current["summary"] = str(data.get("summary") or "")[:2000]
        current["moves"] = moves
        try:
            change = max(-1, min(1, int(data.get("risk_change") or 0)))
        except (TypeError, ValueError):
            change = 0
        if moves >= 8 and change < 1:
            change += 1  # long, eventful scenes raise the stakes
        record["risk"] = max(0, min(3, record["risk"] + change))
        current["risk_after"] = record["risk"]
        for quest in record["quests"]:
            if quest["kind"] == "scene" and quest["state"] == "offered":
                quest["state"] = "expired"
        drawn = [beat for beat in record["beats"] if beat["scene"] == record["scene"] and beat.get("image")]
        current["image"] = drawn[-1]["image"] if drawn else ""
        record["cover"] = record["cover"] or current["image"]
        record["choices"] = {"plot_a": str(data.get("plot_a") or "")[:400], "plot_b": str(data.get("plot_b") or "")[:400],
                             "surprise": str(data.get("surprise") or "")[:400]}
        save_tale(record)
        self.changed(record)

    def choose(self, tale_id, choice, power=""):
        record = tale(tale_id)
        if not record.get("choices"):
            raise ValueError("There's no scene choice waiting.")
        if choice == "power":
            if not str(power).strip():
                raise ValueError("Write where the next scene goes.")
            direction = str(power).strip()[:800]
        elif choice in ("plot_a", "plot_b", "surprise"):
            direction = record["choices"][choice]
            if str(power).strip():
                direction += " " + str(power).strip()[:800]
        else:
            raise ValueError("Pick Plot A, Plot B, Surprise or write your own.")
        record["choices"] = None
        record["looks"] = {}  # a new scene starts everyone back in their usual clothes
        record["scene"] += 1
        record["scenes"].append({"n": record["scene"], "title": "", "summary": "", "risk": record["risk"],
                                 "chapter": record["chapter"], "picked": choice})
        save_tale(record)
        self.changed(record)
        self.submit(0, self._open_scene, tale_id, direction, label="Maeve is setting the scene", tale_id=tale_id)

    def end_chapter(self, tale_id, title=""):
        self.submit(0, self._end_chapter, tale_id, title, label="Maeve is closing the chapter", tale_id=tale_id)

    def _end_chapter(self, tale_id, title):
        record = tale(tale_id)
        if not record.get("choices") and any(beat["scene"] == record["scene"] for beat in record["beats"]):
            self._end_scene(tale_id)  # a chapter ends with its last scene
            record = tale(tale_id)
        messages = context_messages(record, recent=4)
        messages.append({"role": "user", "content": (
            f"END OF CHAPTER {record['chapter']}. Give it a title" + (f" (the player calls it '{title}')" if title else "")
            + " and a summary of the whole chapter in one paragraph, past tense.")})
        with self._gpu(tale_id, "story"):
            data = ask(messages, CHAPTER_SCHEMA, num_predict=700)
        with self.lock:
            record = tale(tale_id)
            record["chapters"].append({"n": record["chapter"], "title": title or str(data.get("title") or "")[:80],
                                       "summary": str(data.get("summary") or "")[:3000],
                                       "scenes": [item["n"] for item in record["scenes"]
                                                  if item["chapter"] == record["chapter"]]})
            record["chapter"] += 1  # the next scene opens the new chapter
            save_tale(record)
        self.changed(record)

    def rewind(self, tale_id):
        """Back to the start of this scene (after a fall in Challenge mode, or whenever you want a do-over).
        The beats after it are kept in the tale's file, out of the story."""
        record = tale(tale_id)
        snap = record.get("snapshot")
        if not snap:
            raise ValueError("There's no scene start to go back to.")
        cut = record["beats"][snap["beats"]:]
        if not cut and not record["fallen"]:
            raise ValueError("You're already at the start of the scene.")
        record.setdefault("rewound", []).extend(cut)
        record["beats"] = record["beats"][:snap["beats"]]
        record["risk"] = snap["risk"]
        record["quests"] = snap["quests"]
        record["npcs"] = snap["npcs"]
        record["looks"] = snap.get("looks") or {}
        record["history"] = snap["history"]
        record["fallen"] = False
        record["choices"] = None
        record["rerolls"] = 1
        for hero_id, saved in snap["heroes"].items():
            if hero(hero_id) is not None:
                _write(HEROES / hero_id / "hero.json", saved)
        save_tale(record)
        self.changed(record)

    def update_tale(self, tale_id, changes):
        record = tale(tale_id)
        if "title" in changes and str(changes["title"]).strip():
            record["title"] = str(changes["title"]).strip()[:80]
        if changes.get("mode") in MODES:
            record["mode"] = changes["mode"]
        if changes.get("heat") in HEAT:
            record["heat"] = changes["heat"]
        if changes.get("pictures") in PICTURES:
            record["pictures"] = changes["pictures"]
        if "style" in changes:
            record["style"] = str(changes["style"] or "")
        if "scene_picker" in changes:
            record["scene_picker"] = bool(changes["scene_picker"])
        for key in ("lines", "veils"):
            if key in changes:
                record[key] = [str(item).strip()[:80] for item in changes[key] or [] if str(item).strip()][:30]
        if str(changes.get("x_card") or "").strip():
            record["lines"].append(str(changes["x_card"]).strip()[:80])  # from the next beat on
        if "heroes" in changes:
            party = [item for item in changes["heroes"] if hero(item)]
            if party:
                record["heroes"] = party
        if "voices" in changes and isinstance(changes["voices"], dict):
            record["voices"] = {str(key)[:60]: str(value)[:20] for key, value in changes["voices"].items()}
        save_tale(record)
        self.changed(record)
        return record

    # --- pictures ---
    def draw(self, tale_id, beat_id):
        record = tale(tale_id)
        if not any(beat["id"] == beat_id for beat in record["beats"]):
            raise ValueError("That moment isn't in the tale.")
        self.submit(1, self._draw_beat, tale_id, beat_id, label="Maeve is drawing the moment", tale_id=tale_id)

    def _scene_prompt(self, record, picture, looks=None):
        """The hero's exact looks come first and are the same words every time; then the moment.

        looks: the clothing/prop changes at that moment (shirt off stays off until the scene ends)."""
        party = tale_heroes(record)
        present = [item for item in party if item["name"].casefold() in picture.casefold()] or party[:1]
        state = {"looks": record.get("looks") if looks is None else looks}
        removed = []
        lines = []
        for item in present:
            text, kept = dressed_now(state, item["name"], item.get("appearance", ""), item.get("equipment", [])[:4])
            text = f"{item['name']}: {text}"
            if kept:
                text += " Has: " + "; ".join(kept) + "."
            lines.append(text)
            removed += (state["looks"] or {}).get(item["name"].casefold(), {}).get("off", [])
        npcs = []
        for npc in record["npcs"]:
            if npc.get("appearance") and npc["name"].casefold() in picture.casefold():
                text, _ = dressed_now(state, npc["name"], npc["appearance"])
                npcs.append(f"{npc['name']}: {text}")
                removed += (state["looks"] or {}).get(npc["name"].casefold(), {}).get("off", [])
        scene = _without(picture, removed) if removed else picture
        prompt = ("Main character" + ("s" if len(lines) > 1 else "") + " (keep exactly this look; adults): "
                  + " ".join(lines))
        prompt += f" Scene: {scene}" + (f" Other characters: {' '.join(npcs)}" if npcs else "")
        seed = present[0].get("seed") if present else None
        return prompt, any(item["is_maeve"] for item in present), seed

    def _draw_beat(self, tale_id, beat_id):
        record = tale(tale_id)
        beat = next((item for item in record["beats"] if item["id"] == beat_id), None)
        if beat is None:
            return
        picture = beat.get("picture") or beat_text(beat)[:600]
        prompt, is_maeve, seed = self._scene_prompt(record, picture, beat.get("looks"))
        redraw = bool(beat.get("image"))  # a redraw asks for a fresh take, so it gets a new seed
        self._set_beat(tale_id, beat_id, image_state="drawing")
        with self._gpu(tale_id, "picture"):
            made = ENGINE["picture"](prompt, TALES / tale_id / "renders", size=(1216, 832), is_maeve=is_maeve,
                                     style=self.style(record.get("style", "")), seed=None if redraw else seed)
        images = TALES / tale_id / "images"
        images.mkdir(parents=True, exist_ok=True)
        number = len(list(images.glob(f"{beat_id}-*.png"))) + 1
        target = images / f"{beat_id}-{number}.png"
        shutil.copyfile(made, target)  # redraws keep the earlier pictures beside it
        self._set_beat(tale_id, beat_id, image=target.name, image_state="")

    def _set_beat(self, tale_id, beat_id, **fields):
        with self.lock:
            record = tale(tale_id)
            for beat in record["beats"]:
                if beat["id"] == beat_id:
                    beat.update(fields)
            if fields.get("image") and not record.get("cover"):
                record["cover"] = fields["image"]
            save_tale(record)
        self.changed(record)

    def npc_portrait(self, tale_id, name):
        def draw():
            record = tale(tale_id)
            npc = next((item for item in record["npcs"] if item["name"] == name), None)
            if npc is None:
                return
            prompt = (f"Character portrait of {npc['name']}, {npc['description']} {npc['appearance']} "
                      f"Head and shoulders. If this is a grown person, show them clearly as an adult.")
            with self._gpu(tale_id, "picture"):
                made = ENGINE["picture"](prompt, TALES / tale_id / "renders", size=(832, 1024),
                                         style=self.style(record.get("style", "")))
            folder = TALES / tale_id / "people"
            folder.mkdir(parents=True, exist_ok=True)
            target = folder / f"{_slug(name)}-{secrets.token_hex(2)}.png"
            shutil.copyfile(made, target)
            with self.lock:
                record = tale(tale_id)
                for item in record["npcs"]:
                    if item["name"] == name:
                        item["portrait"] = target.name
                save_tale(record)
            self.changed(record)

        self.submit(1, draw, label=f"Maeve is painting {name}", tale_id=tale_id)

    # --- comics ---
    def comic_page(self, tale_id, beat_id):
        self.submit(2, self._comic_for_beats, tale_id, [beat_id], f"comic-{beat_id}",
                    label="Maeve is drawing a comic page", tale_id=tale_id)

    def comic_book(self, tale_id, first_scene, last_scene):
        self.submit(2, self._comic_book, tale_id, int(first_scene), int(last_scene),
                    label="Maeve is making a comic book", tale_id=tale_id)

    def _comic_panels(self, record, beats, panels=(3, 4)):
        messages = context_messages(record, recent=0)
        text = "\n\n".join(beat_text(beat) for beat in beats)
        messages.append({"role": "user", "content": (
            f"COMIC PAGE. Turn this into {panels[0]} to {panels[1]} comic panels in reading order. Use the same "
            f"dialogue (shortened to fit a speech bubble if needed, at most 2 bubbles a panel). Each panel's "
            f"picture is a full visual description for the illustrator with every character's looks; caption is an "
            f"optional short narration box.\n\n{text}")})
        return ask(messages, COMIC_SCHEMA, num_predict=1800).get("panels") or []

    def _render_page(self, record, panels, target, status, looks=None):
        from maeve_tales_comic import compose

        art = []
        with self._gpu(record["id"], "picture"):
            for index, panel in enumerate(panels[:5]):
                status(f"Drawing panel {index + 1} of {len(panels[:5])}")
                prompt, is_maeve, seed = self._scene_prompt(record, panel.get("picture", ""), looks)
                wide = len(panels) <= 3 or index == 0
                art.append(ENGINE["picture"](prompt, TALES / record["id"] / "renders",
                                             size=(1216, 640) if wide else (832, 832), is_maeve=is_maeve,
                                             style=self.style(record.get("style", "")),
                                             seed=(seed + index) % 2**32 if seed else None))
        speakers = {item["name"]: item.get("portrait") for item in tale_heroes(record)}
        compose(panels[:5], art, target, title=record["title"], speakers=speakers)
        return target

    def _comic_for_beats(self, tale_id, beat_ids, name):
        record = tale(tale_id)
        beats = [beat for beat in record["beats"] if beat["id"] in beat_ids]
        status = lambda text: self.busy(tale_id, text)
        with self._gpu(tale_id, "story"):
            panels = self._comic_panels(record, beats)
        comics = TALES / tale_id / "comics"
        comics.mkdir(parents=True, exist_ok=True)
        target = comics / f"{name}-{time.strftime('%Y%m%d-%H%M%S')}.png"
        self._render_page(record, panels, target, status, beats[-1].get("looks", {}) if beats else None)
        if len(beat_ids) == 1:
            self._set_beat(tale_id, beat_ids[0], comic=target.name)
        self.push({"type": "comic", "tale": tale_id, "file": target.name})
        return target

    def _comic_book(self, tale_id, first, last):
        record = tale(tale_id)
        pages = []
        for scene in record["scenes"]:
            if not first <= scene["n"] <= last:
                continue
            beats = [beat for beat in record["beats"] if beat["scene"] == scene["n"]]
            if not beats:
                continue
            self.busy(tale_id, f"Comic book: scene {scene['n']}")
            with self._gpu(tale_id, "story"):
                panels = self._comic_panels(record, beats, panels=(4, 5))
            comics = TALES / tale_id / "comics"
            comics.mkdir(parents=True, exist_ok=True)
            target = comics / f"book-scene-{scene['n']}-{time.strftime('%Y%m%d-%H%M%S')}.png"
            pages.append(self._render_page(record, panels, target, lambda text: self.busy(tale_id, text),
                                           beats[-1].get("looks", {})))
        if not pages:
            raise ValueError("Those scenes have nothing in them yet.")
        from maeve_tales_comic import book

        target = TALES / tale_id / "comics" / f"{_slug(record['title'])}-scenes-{first}-{last}.pdf"
        book(pages, target, title=record["title"])
        record = tale(tale_id)
        record.setdefault("books", []).append({"file": target.name, "first": first, "last": last,
                                               "pages": [page.name for page in pages], "time": time.time()})
        save_tale(record)
        self.changed(record)
        self.push({"type": "comic", "tale": tale_id, "file": target.name})

    # --- voices ---
    def speak(self, tale_id, beat_id):
        self.submit(1, self._speak, tale_id, beat_id, label="Maeve is reading it aloud", tale_id=tale_id)

    def voice_for(self, record, speaker):
        """Narration: the storyteller. Heroes: their sheet's voice, else one matching their pronouns. Other people:
        the tale's voice cast, else one matching the gender Maeve gave them."""
        options = settings()
        if not speaker:
            return options["narrator_voice"]
        chosen = record.get("voices", {}).get(speaker)
        if chosen:
            return chosen
        key = sum(map(ord, speaker))
        hero_match = next((item for item in tale_heroes(record) if item["name"].casefold() == speaker.casefold()), None)
        if hero_match is not None:
            if hero_match.get("voice"):
                return hero_match["voice"]
            pronouns = hero_match.get("pronouns", "").casefold()
            gender = "male" if re.search(r"\bhe\b|\bhim\b", pronouns) else "female" if re.search(r"\bshe\b|\bher\b", pronouns) else ""
        else:
            npc = next((item for item in record["npcs"] if item["name"].casefold() == speaker.casefold()), {})
            gender = npc.get("gender", "")
        if gender == "male":
            return MALE_VOICES[key % len(MALE_VOICES)]
        if gender == "female":
            return FEMALE_VOICES[key % len(FEMALE_VOICES)]
        return options["narrator_voice"]

    def _speak(self, tale_id, beat_id):
        record = tale(tale_id)
        beat = next((item for item in record["beats"] if item["id"] == beat_id), None)
        if beat is None:
            return
        folder = TALES / tale_id / "voice"
        folder.mkdir(parents=True, exist_ok=True)
        clips = []
        voices = settings()["voices"]
        parts = list(beat["story"])
        acting = hero(beat.get("hero")) if beat.get("hero") else None
        if acting and beat.get("action") and voices:
            parts.insert(0, {"type": "speech", "speaker": acting["name"], "text": beat["action"]})
        for index, part in enumerate(parts):
            speaker = part.get("speaker") if part.get("type") == "speech" and voices else ""
            voice = self.voice_for(record, speaker)
            output = folder / f"{beat_id}-{index}.wav"
            try:
                ENGINE["voice"](part["text"], voice, output)
            except Exception:  # noqa: BLE001  (a voice that isn't on this PC falls back to the narrator)
                ENGINE["voice"](part["text"], settings()["narrator_voice"], output)
            clips.append(output.name)
        self.push({"type": "voice", "tale": tale_id, "beat": beat_id, "clips": clips})


SERVICE_TALES = Tales()


# ----- the window and its server -----

class _Service:
    def __init__(self):
        self.lock = threading.Lock()
        self.server = None
        self.window = None
        self.secret = secrets.token_urlsafe(18)

    def start(self):
        with self.lock:
            if self.server is None:
                handler = partial(_Handler, directory=str(PAGE), service=self)
                self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
                self.server.daemon_threads = True
                threading.Thread(target=self.server.serve_forever, daemon=True, name="maeve-tales-web").start()
        SERVICE_TALES.start()
        return f"http://127.0.0.1:{self.server.server_port}/?key={self.secret}"

    def open_window(self):
        url = self.start()
        if self.window is not None and self.window.poll() is None:
            return url
        edge = next((Path(base) / "Microsoft/Edge/Application/msedge.exe"
                     for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"))
                     if base and (Path(base) / "Microsoft/Edge/Application/msedge.exe").is_file()), None)
        if edge is None:
            import webbrowser

            webbrowser.open(url)
            return url
        BROWSER_PROFILE.mkdir(parents=True, exist_ok=True)
        self.window = subprocess.Popen(
            [str(edge), f"--app={url}", "--window-size=1500,940", f"--user-data-dir={BROWSER_PROFILE}",
             "--no-first-run", "--no-default-browser-check", "--disable-sync",
             "--autoplay-policy=no-user-gesture-required"], creationflags=NO_WINDOW)
        return url

    def close(self):
        if self.window is not None and self.window.poll() is None:
            self.window.terminate()


SERVICE = _Service()


def _styles():
    try:
        import maeve_styles

        return [style["name"] for style in maeve_styles.all_styles() if style.get("name")]
    except Exception:  # noqa: BLE001
        return []


def overview():
    return {"heroes": heroes(), "lore": lore_books(), "tales": tales(), "starters": starters(),
            "settings": settings(), "styles": _styles(), "genres": GENRES, "attributes": ATTRIBUTES,
            "ladder": list(LADDER), "odds": list(ODDS), "risks": RISKS, "advance_cost": ADVANCE_COST,
            "status": dict(SERVICE_TALES.status)}


FILE = re.compile(r"[\w][\w .()+-]*\.(png|wav|pdf)", re.I)
KINDS = {".png": "image/png", ".wav": "audio/wav", ".pdf": "application/pdf"}


class _Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, service, **kwargs):
        self.service = service
        super().__init__(*args, **kwargs)

    def log_message(self, *args):
        pass

    def list_directory(self, path):
        self.send_error(404)

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def _allowed(self):
        query = parse_qs(urlparse(self.path).query)
        return secrets.compare_digest(query.get("key", [""])[0] or self.headers.get("X-Tales-Key", ""),
                                      self.service.secret)

    def _json(self, data, status=200):
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path, download=None):
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", KINDS.get(path.suffix.lower(), "application/octet-stream"))
        self.send_header("Content-Length", str(len(data)))
        if download:
            self.send_header("Content-Disposition", f'attachment; filename="{download}"')
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        route = urlparse(self.path).path
        query = parse_qs(urlparse(self.path).query)
        if route.startswith(("/api/", "/files/")) and not self._allowed():
            return self.send_error(403)
        if route == "/api/overview":
            return self._json(overview())
        if route == "/api/tale":
            record = tale(query.get("id", [""])[0])
            if record is None:
                return self._json({"error": "That tale isn't on the shelf."}, 404)
            record = {key: value for key, value in record.items() if key not in ("snapshot", "rewound", "replaced")}
            record["party"] = tale_heroes(record)
            record["book"] = lore_book(record.get("lore_book"))
            record["busy"] = SERVICE_TALES.status.get(record["id"], "")
            return self._json(record)
        if route == "/api/events":
            return self.events()
        if route.startswith("/files/"):
            # /files/hero/<id>/<file>  or  /files/tale/<id>/<images|comics|voice|people>/<file>
            parts = [unquote(part) for part in route.split("/")]
            path = None
            if len(parts) == 5 and parts[2] == "hero" and hero(parts[3]) is not None and FILE.fullmatch(parts[4]):
                path = HEROES / parts[3] / parts[4]
            elif len(parts) == 5 and parts[2] == "starter" and re.fullmatch(r"[a-z0-9-]{1,40}", parts[3]) \
                    and FILE.fullmatch(parts[4]):
                path = STARTER_ART / parts[3] / parts[4]
            elif (len(parts) == 6 and parts[2] == "tale" and tale(parts[3]) is not None
                  and parts[4] in ("images", "comics", "voice", "people") and FILE.fullmatch(parts[5])):
                path = TALES / parts[3] / parts[4] / parts[5]
            if path is not None and path.is_file():
                return self._file(path, download=parts[-1] if query.get("download") else None)
            return self.send_error(404)
        return super().do_GET()

    def events(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        listener = SERVICE_TALES.listen()
        try:
            self.wfile.write(b": hello\n\n")
            self.wfile.flush()
            while True:
                try:
                    message = listener.get(timeout=15)
                    self.wfile.write(f"data: {message}\n\n".encode("utf-8"))
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                self.wfile.flush()
        except OSError:
            pass
        finally:
            SERVICE_TALES.forget(listener)

    def do_POST(self):
        route = urlparse(self.path).path
        if not self._allowed():
            return self.send_error(403)
        length = min(int(self.headers.get("Content-Length") or 0), 30_000_000)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            return self._json({"error": "Bad request."}, 400)
        try:
            return self._json(handle(route, body) or {"ok": True})
        except Exception as error:  # noqa: BLE001  (always answer the page)
            if not isinstance(error, ValueError):  # ValueErrors are plain "you can't do that" answers
                import traceback

                log(f"FAILED: {route}", traceback.format_exc())
            return self._json({"error": str(error)[:400] or type(error).__name__}, 400)


def handle(route, body):
    """Every action the page can take. Story and picture work is queued; the page hears back over /api/events."""
    work = SERVICE_TALES
    tale_id = body.get("tale")
    if route == "/api/hero/generate":
        return {"ticket": work.create_hero(str(body.get("concept") or "")[:1200], str(body.get("genre") or "Fantasy"),
                                           str(body.get("name") or "")[:60])}
    if route == "/api/hero/save":
        return {"hero": save_hero(body.get("hero") or {})}
    if route == "/api/hero/portrait":
        work.draw_portrait(body.get("hero"), None if body.get("style") is None else str(body.get("style")))
        return None
    if route == "/api/hero/archive":
        archive_hero(body.get("hero"))
        return None
    if route == "/api/hero/delete":
        return {"lore_deleted": delete_hero(body.get("hero"), bool(body.get("lore")))}
    if route == "/api/lore/delete":
        delete_lore(body.get("book"))
        return None
    if route == "/api/hero/recruit":
        source = body.get("data")
        if source is None:
            source = next((item for item in starters() if item.get("name") == body.get("name")), None)
            if source and source.get("portrait"):
                art = STARTER_ART / source["slug"] / source["portrait"]
                source = {**source, "portrait_data": "data:image/png;base64," + base64.b64encode(art.read_bytes()).decode()}
            if source is None and (found := hero(body.get("hero"))):
                source = export_hero(found["id"])
        if not isinstance(source, dict):
            raise ValueError("That isn't a Maeve Tales hero.")
        return {"hero": recruit(source)}
    if route == "/api/starter/portrait":
        names = [item["name"] for item in starters()
                 if body.get("repaint_all") or (body.get("all") and not item["portrait"]) or item["name"] == body.get("name")]
        style = body.get("style")  # "" is the Tales look; missing means the saved default
        for name in names:
            work.paint_starter(name, None if style is None else str(style))
        return {"queued": len(names)}
    if route == "/api/hero/export":
        return {"data": export_hero(body.get("hero"))}
    if route == "/api/hero/advance":
        return {"hero": advance(body.get("hero"), body.get("skill"))}
    if route == "/api/lore/save":
        book = save_lore(body.get("book") or {})
        if attach := body.get("hero"):
            record = hero(attach)
            if record:
                record["lore_book"] = book["id"]
                _write(HEROES / record["id"] / "hero.json", record)
        return {"book": book}
    if route == "/api/settings":
        return {"settings": save_settings(body.get("settings") or {})}
    if route == "/api/tale/new":
        record = work.new_tale(hero_ids=body.get("heroes") or [], mode=body.get("mode", "game"),
                               title=str(body.get("title") or "")[:80], opening=str(body.get("opening") or "")[:1200],
                               pictures=body.get("pictures"), style=body.get("style"),
                               scene_picker=body.get("scene_picker"), lines=body.get("lines") or [],
                               veils=body.get("veils") or [], heat=body.get("heat", "off"))
        return {"tale": record["id"]}
    if tale(tale_id) is None:
        raise ValueError("That tale isn't on the shelf.")
    if route == "/api/tale/act":
        work.act(tale_id, body.get("hero"), body.get("text"), oracle_odds=body.get("odds") if body.get("oracle") else None)
    elif route == "/api/tale/reroll":
        work.reroll(tale_id)
    elif route == "/api/tale/quest":
        work.quest(tale_id, body.get("quest"), body.get("action"), body.get("title", ""), body.get("detail", ""),
                   body.get("kind", "scene"))
    elif route == "/api/tale/end-scene":
        work.end_scene(tale_id)
    elif route == "/api/tale/choose":
        work.choose(tale_id, body.get("choice"), body.get("power", ""))
    elif route == "/api/tale/end-chapter":
        work.end_chapter(tale_id, str(body.get("title") or "")[:80])
    elif route == "/api/tale/rewind":
        work.rewind(tale_id)
    elif route == "/api/tale/update":
        work.update_tale(tale_id, body.get("changes") or {})
    elif route == "/api/tale/draw":
        work.draw(tale_id, body.get("beat"))
    elif route == "/api/tale/npc-portrait":
        work.npc_portrait(tale_id, str(body.get("name") or ""))
    elif route == "/api/tale/comic":
        work.comic_page(tale_id, body.get("beat"))
    elif route == "/api/tale/comic-book":
        work.comic_book(tale_id, body.get("first") or 1, body.get("last") or 1)
    elif route == "/api/tale/speak":
        work.speak(tale_id, body.get("beat"))
    elif route == "/api/tale/archive":
        archive_tale(tale_id)
    else:
        raise ValueError("Unknown action.")
    return None


def check():
    """Health check for Maeve's troubleshooting: python maeve_tales.py --check. Prints problems and what to do."""
    problems, notes = [], []
    for folder in (HEROES, LORE, TALES):
        for path in folder.rglob("*.json"):
            if "renders" in path.parts:
                continue
            try:
                json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as error:
                problems.append(f"Broken data file {path}: {error}. Fix the JSON by hand "
                                f"(a backup copy may be in data/tales/archive).")
    for record in [tale(item["id"]) for item in tales()]:
        if record is None:
            continue
        missing = [hero_id for hero_id in record["heroes"] if hero(hero_id) is None]
        if missing:
            problems.append(f"Tale {record['id']} lists heroes that aren't in data/tales/heroes: {missing}.")
        for beat in record["beats"]:
            if beat.get("image") and not (TALES / record["id"] / "images" / beat["image"]).is_file():
                problems.append(f"Tale {record['id']} beat {beat['id']} points at a missing picture {beat['image']}.")
            if beat.get("image_state") == "drawing" and not SERVICE_TALES.status:
                notes.append(f"Tale {record['id']} beat {beat['id']} was left 'drawing' (Maeve closed mid-picture); "
                             "press Draw this on it.")
    try:
        starters_found = starters()
        notes.append(f"{len(starters_found)} library heroes, {sum(1 for item in starters_found if item['portrait'])} "
                     f"painted.")
    except Exception as error:  # noqa: BLE001
        problems.append(f"assets/tales/starter-heroes.json can't be read: {error}")
    for name in ("index.html", "tales.js", "tales.css"):
        if not (PAGE / name).is_file():
            problems.append(f"The page file assets/tales/{name} is missing.")
    try:
        import maeve

        models = maeve.request("/api/tags", timeout=3).get("models", [])
        notes.append("Ollama is running" + (" with Maeve's model." if any(m.get("name") == maeve.MODEL for m in models)
                                            else ", but Maeve's chat model isn't listed."))
    except Exception as error:  # noqa: BLE001
        notes.append(f"Ollama isn't answering right now ({type(error).__name__}); Tales starts it when it needs it.")
    try:
        from tools import pocket_speech

        notes.append("Pocket TTS found." if pocket_speech.executable() else "Pocket TTS is missing: Read aloud won't work.")
    except Exception as error:  # noqa: BLE001
        notes.append(f"Voice check failed: {error}")
    if LOG.is_file():
        tail = LOG.read_text(encoding="utf-8", errors="replace")[-3000:]
        notes.append("Last lines of data/tales/tales.log:\n" + tail)
    print("PROBLEMS:\n" + ("\n".join(f"- {item}" for item in problems) or "- none"))
    print("NOTES:\n" + "\n".join(f"- {item}" for item in notes))
    return not problems


def main():
    """Open Maeve Tales on its own (without Maeve's chat window). Runs while the page is open or Maeve is working."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    url = SERVICE.open_window()
    print(f"Maeve Tales is open at {url}")
    quiet_since = None
    try:
        while True:
            time.sleep(2)
            open_page = bool(SERVICE_TALES.listeners) or (SERVICE.window is not None and SERVICE.window.poll() is None)
            if open_page or SERVICE_TALES.status or not SERVICE_TALES.jobs.empty():
                quiet_since = None
            elif quiet_since is None:
                quiet_since = time.monotonic()
            elif time.monotonic() - quiet_since > 20:
                break
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    if "--check" in sys.argv:
        sys.path.insert(0, str(ROOT))
        sys.exit(0 if check() else 1)
    main()
