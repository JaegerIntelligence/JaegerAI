"""Generate a local Maeve photo or enlarge a featured portrait."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from contextlib import closing
from math import ceil
import os
from pathlib import Path
from queue import Empty, SimpleQueue
from random import choice
from tempfile import NamedTemporaryFile
from threading import Thread
import tkinter as tk
from tkinter import filedialog

from maeve_hub_console import dark_window_frame
from maeve_hub_stockcake import configured_query, random_stockcake_reference
from maeve_folder_actions import known_folder
from maeve_photo_files import MAX_PHOTO_BYTES, PNG_HEADER


ASSETS = Path(__file__).resolve().parent / "assets"
FEATURES = {
    "archives": ("archives", "The Archives"),
    "code": ("code-review", "Code Review"),
    "games": ("games", "Games"),
    "news": ("news", "News"),
    "offline_bible": ("offline-bible", "Offline Bible"),
    "offline_readiness": ("offline-readiness", "Local Readiness"),
    "performance": ("performance", "Performance"),
    "settings": ("settings", "Settings"),
    "updates": ("updates", "Updates"),
}
FEATURE_PORTRAITS = {
    profile: {
        "home": ASSETS / home,
        **{feature: ASSETS / f"hub-art/{profile}-{basename}.png" for feature, (basename, _) in FEATURES.items()},
    }
    for profile, home in (
        ("professional", "workspace-art/professional-conversation.png"),
        ("personal", "hub-art/personal-home.png"),
    )
}
SCENES = {
    "professional": (
        ("Coffee and code", "Oak desk in a quiet coffee shop; Maeve reaches for her mug by the laptop",
         "an oversized charcoal sweatshirt and dark blue jeans"),
        ("At the bookstore", "Small used bookstore with tall shelves; Maeve examines a used book",
         "a black sweater over a white collared shirt and dark trousers"),
        ("Morning at the desk", "Tidy programming desk with a frosted window; Maeve looks up from her keyboard",
         "a cozy high-neck burgundy cable-knit sweater and black jeans"),
        ("On the riverwalk", "Riverside path under overcast skies; Maeve holds a compact camera and smiles",
         "a black zip hoodie over a plain gray shirt and jeans"),
        ("A rainy afternoon", "Window seat on a rainy day; Maeve sets down a notebook and smiles",
         "a dark long-sleeved crewneck sweatshirt and loose neutral trousers"),
        ("At the workshop", "Clean electronics workbench; Maeve examines a compact circuit board",
         "a fully buttoned slate overshirt, crewneck tee, and dark jeans"),
        ("Record shop", "Independent record shop with warm ambient lights; Maeve flips through vinyl",
         "a muted plum sweater and black trousers"),
        ("Greenhouse light", "Botanical greenhouse among tall ferns; Maeve pauses on the gravel path",
         "a black wool cardigan over a cream long-sleeved shirt and dark slacks"),
    ),
    "personal": (
        ("Late-night gaming", "Her cozy room lit by a monitor; Maeve turns from the keyboard and grins",
         "a black evening dress"),
        ("Moonlit garden", "Quiet garden under lantern light; Maeve rests a hand on a low stone railing",
         "a fitted black velvet evening gown with long sleeves and silver jewelry"),
        ("Candlelit library", "elegant library with warm candles; Maeve holds an open book near the shelves",
         "a long black lace-trimmed dress with opaque lining and silver jewelry"),
        ("At the shoreline", "Wide ocean shoreline at sunset; Maeve looks back over her shoulder during a walk",
         "a black bikini"),
        ("Rooftop evening", "City rooftop with soft colorful lights; Maeve leans against the edge of a table",
         "a fitted midnight-purple satin evening dress and black lace sleeves"),
        ("After the show", "Small rock venue after a show; Maeve smiles beside the venue’s vintage posters",
         "a black fitted leather jacket over an opaque black blouse and charcoal skirt"),
        ("By the window", "Candlelit room with rain streaking the windows; Maeve cradles a ceramic mug",
         "a black evening dress"),
        ("Neon at night", "Neon-lit side street after rain; Maeve stops beneath violet shop-window light",
         "a fitted black elegant jacket over a lace-trimmed dress with opaque lining"),
    ),
}
COMPOSITIONS = (
    "vertical-friendly medium portrait at eye level, natural depth of field",
    "three-quarter portrait with the surrounding setting readable, candid snapshot",
    "relaxed waist-up portrait from a slight side angle, face visible and naturally lit",
)


def choose_scene(profile, previous=None):
    title, setting, outfit = choice([scene for scene in SCENES[profile] if scene[0] != previous])
    room = setting.replace("; ", ". ", 1)
    prompt = (
        f"{room}. She is wearing {outfit}. Camera: {choice(COMPOSITIONS)}. "
        "Maeve is an adult. Keep facial proportions and restrained realistic lighting. "
        "Natural pose, head and face unobscured."
    )
    return title, prompt


def generate_random_photo(profile, prompt):
    from maeve import inference_slot

    with inference_slot():
        return render_photo(profile, prompt)


def reference_candidates(seen, *, archive=False, stockcake=False):
    from maeve_hub_photo_reference import random_reference, saved_archive_reference, saved_random_reference

    if archive:
        try:
            frame, size, guidance = saved_archive_reference(seen)
        except (OSError, ValueError, RuntimeError):
            return
        yield frame, size, "Reading an Archive reference locally…", guidance
        return
    if stockcake:
        sources = ((random_stockcake_reference, "Reading a StockCake reference locally…"),)
    else:
        sources = ((random_reference, "Reading the reference locally…"),
                   (saved_random_reference, "Reading a saved gallery reference locally…"))
    for choose, message in sources:
        for _ in range(2):
            try:
                frame, size = choose(seen)
            except (OSError, ValueError, RuntimeError):
                break
            yield frame, size, message, None


def generate_secret_random_photo(prompt, seen_references, progress, *, archive=False, stockcake=False):
    from maeve import inference_slot, render_reference_photo
    from maeve_appearance import image_root_for
    from maeve_hub_photo_reference import describe_reference, encode_thumbnail

    for frame, size, message, guidance in reference_candidates(seen_references, archive=archive, stockcake=stockcake):
        with closing(frame), inference_slot():
            progress(message)
            if guidance is None:
                try:
                    guidance = describe_reference(encode_thumbnail(frame))
                except (OSError, ValueError, RuntimeError, KeyError, TypeError):
                    break
                if guidance is None:
                    continue

            progress("Rendering a new photo with local Krea…")
            output = image_root_for("personal") / "hub-random"
            _, image = render_reference_photo(guidance, frame, size, "", output_root=output, status=progress)
            return validate_rendered_photo(image, output), True

    if archive:
        raise ValueError("No usable reference was available in the 1080p Archive cache.")
    progress("Reference unavailable. Rendering a local scene…")
    return generate_random_photo("personal", prompt), False


def render_photo(profile, prompt):
    from maeve import generate_image
    from maeve_appearance import image_root_for

    output = image_root_for(profile) / "hub-random"
    options = {}
    if profile == "professional":
        options["profile"] = profile
    image = generate_image(prompt, output_root=output, **options)
    return validate_rendered_photo(image, output)


def validate_rendered_photo(image, output):
    image = image.resolve(strict=True)
    if image.suffix.casefold() != ".png" or not image.is_file() or not image.is_relative_to(output.resolve()):
        raise RuntimeError("The local renderer returned an unexpected image path.")
    return image


def available_photo_name(source, folder):
    """Keep the original name unless the starting folder already contains it."""
    name = source.name
    number = 2
    while os.path.lexists(folder / name):
        name = f"{source.stem} ({number}){source.suffix}"
        number += 1
    return name


def export_photo(source, destination):
    """Save the original PNG bytes by replacing the destination after a complete write."""
    source = Path(source).resolve(strict=True)
    destination = Path(destination).absolute()
    if destination.suffix.casefold() != ".png":
        raise ValueError("Choose a filename ending in .png.")
    with source.open("rb") as file:
        data = file.read(MAX_PHOTO_BYTES + 1)
    if len(data) > MAX_PHOTO_BYTES or not data.startswith(PNG_HEADER):
        raise ValueError("The original PNG is unavailable or exceeds the supported size.")
    if destination.resolve() == source:
        return False
    if destination.exists() and destination.samefile(source):
        return False

    temporary = None
    try:
        with NamedTemporaryFile(dir=destination.parent, prefix=".maeve-photo-", suffix=".tmp", delete=False) as file:
            temporary = Path(file.name)
            file.write(data)
        temporary.replace(destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return True


class RandomPhoto:
    def __init__(self, root, *, palette, family, button):
        self.root = root
        self.palette = palette
        self.family = family
        self.button = button
        self.window = None
        self.profile = None
        self.current = None
        self.previous = {}
        self.save_folders = {}
        self.seen_references = set()
        self.seen_archive = set()
        self.seen_stockcake = set()
        self.events = SimpleQueue()
        self.running = None
        self.generation = 0
        self.original = None
        self.preview = None
        self.divisor = None

    @property
    def busy(self):
        return self.running is not None

    def open(self, profile):
        self._open(profile, initial=None)

    def show(self, profile, path):
        page = next((key for key, approved in FEATURE_PORTRAITS.get(profile, {}).items()
                     if approved == Path(path)), None)
        if page is None:
            raise ValueError("That portrait is unavailable in the active profile.")
        caption = "Maeve" if page == "home" else FEATURES[page][1]
        self._open(profile, initial=(Path(path), caption))

    def _open(self, profile, *, initial):
        if profile not in FEATURE_PORTRAITS:
            raise ValueError("Choose a valid Maeve profile.")
        self.close()
        self.profile = profile
        self.source = "gallery"
        self.source_buttons = ()
        c = self.palette
        window = self.window = tk.Toplevel(self.root)
        window.withdraw()
        window.title("Random Maeve")
        window.configure(bg=c["background"])
        window.transient(self.root)
        window.protocol("WM_DELETE_WINDOW", self.close)
        window.bind("<Escape>", lambda _event: self.close())
        window.bind("<Destroy>", self.destroyed, add=True)
        window.minsize(330, 300)
        width = min(720, self.root.winfo_screenwidth() - 50)
        height = min(740, self.root.winfo_screenheight() - 110)
        left = max(0, min(self.root.winfo_rootx() + (self.root.winfo_width() - width) // 2,
                          self.root.winfo_screenwidth() - width))
        top = max(0, min(self.root.winfo_rooty() + (self.root.winfo_height() - height) // 2,
                         self.root.winfo_screenheight() - height - 60))
        window.geometry(f"{width}x{height}+{left}+{top}")
        contents = tk.Frame(window, bg=c["background"], padx=14, pady=12)
        contents.pack(fill="both", expand=True)
        accent = c["pink"] if profile == "personal" else c["accent"]
        self.caption = tk.StringVar(master=window)
        self.save_status = tk.StringVar(master=window)
        footer = tk.Frame(contents, bg=c["background"])
        footer.pack(side="bottom", fill="x", pady=(10, 0))
        self.close_button = self.button(footer, "Close", self.close)
        self.close_button.pack(side="right")
        self.another_button = self.button(footer, "Another" if initial is None else "Random photo",
                                          self.another, primary=True)
        self.another_button.pack(side="right", padx=(0, 8))
        self.save_button = self.button(footer, "Save As…", self.save_as)
        self.save_button.configure(state="disabled")
        self.save_button.pack(side="right", padx=(0, 8))
        if initial is None and profile == "personal":
            self.source = None
            sources = tk.Frame(contents, bg=c["background"])
            sources.pack(side="top", fill="x", pady=(0, 8))
            gallery = self.button(sources, "Gallery", lambda: self.select_source("gallery"), primary=True)
            archive = self.button(sources, "1080p Archive", lambda: self.select_source("archive"))
            self.source_buttons = (gallery, archive)
            if configured_query():
                self.source_buttons += (self.button(sources, "StockCake", lambda: self.select_source("stockcake")),)
            for button in self.source_buttons:
                button.pack(side="left", padx=(0, 8))
        details = tk.Frame(contents, bg=c["background"])
        details.pack(side="bottom", fill="x", pady=(8, 0))
        for value, color, size in ((self.caption, accent, 11), (self.save_status, c["muted"], 9)):
            label = tk.Label(details, textvariable=value, bg=c["background"], fg=color,
                             font=(self.family, size), justify="left", anchor="w")
            label.pack(fill="x")
            label.bind("<Configure>", lambda event, label=label: label.configure(wraplength=event.width))

        self.canvas = tk.Canvas(contents, bg=c["surface"], highlightthickness=1, highlightbackground=c["border"])
        self.canvas.pack(fill="both", expand=True)
        self.image = self.canvas.create_image(0, 0)
        self.message = self.canvas.create_text(0, 0, fill=c["muted"], font=(self.family, 12),
                                               justify="center", width=260)
        self.canvas.bind("<Configure>", lambda event: self.draw(event.width, event.height))
        if self.source_buttons:
            self.set_message("Choose a reference source.")
            self.set_source_state("normal")
        elif initial is None:
            self.another()
        elif not self.load(*initial):
            self.set_message("This portrait is unavailable.")
        if self.busy:
            self.set_source_state("disabled")
        window.deiconify()
        dark_window_frame(window)
        window.grab_set()
        (self.source_buttons[0] if self.source_buttons else self.another_button).focus_set()

    def select_source(self, source):
        if not self.busy and self.source_buttons:
            self.source = source
            self.another()

    def set_source_state(self, state):
        for button in self.source_buttons:
            button.configure(state=state)
        self.another_button.configure(state=state if self.source is not None else "disabled")

    def another(self):
        if self.window is None or self.source is None:
            return
        if self.busy:
            self.set_message("A local photo is still rendering. Try again when it finishes.")
            self.set_source_state("disabled")
            return
        profile = self.profile
        archive = self.source == "archive"
        stockcake = self.source == "stockcake"
        token = self.generation
        title, prompt = choose_scene(profile, self.previous.get(profile))
        self.previous[profile] = title
        self.running = token
        self.another_button.configure(text="Another")
        self.set_source_state("disabled")
        secret = profile == "personal"
        self.set_message("Finding an Archive reference…" if archive else
                         "Finding a new reference…" if secret else "Rendering a new photo with local Krea…")

        def progress(message):
            self.events.put((token, message, None, None))

        def work():
            try:
                if archive:
                    path, guided = generate_secret_random_photo(prompt, self.seen_archive, progress, archive=True)
                    caption = "1080p Archive reference"
                elif stockcake:
                    path, guided = generate_secret_random_photo(prompt, self.seen_stockcake, progress, stockcake=True)
                    caption = "StockCake reference" if guided else f"{title} · Local scene"
                elif secret:
                    path, guided = generate_secret_random_photo(prompt, self.seen_references, progress)
                    caption = "Gallery reference" if guided else f"{title} · Local scene"
                else:
                    path = generate_random_photo(profile, prompt)
                    caption = title
                    guided = False
                if guided:
                    from maeve import partner_replacement_skipped

                    if partner_replacement_skipped(path):
                        caption += " · the user face unclear"
            except Exception as error:
                self.events.put((token, title, None, str(error).strip() or "The renderer returned an error."))
            else:
                self.events.put((token, caption, path, None))

        Thread(target=work, name="Maeve Hub photo").start()
        self.root.after(60, self.poll)

    def poll(self):
        try:
            token, title, path, error = self.events.get_nowait()
        except Empty:
            self.root.after(100, self.poll)
            return
        if path is None and error is None:
            if self.window is not None and token == self.generation:
                self.set_message(title)
            self.root.after(0, self.poll)
            return
        self.running = None
        if self.window is None:
            return
        self.set_source_state("normal")
        if token != self.generation:
            if self.original is None:
                self.set_message("Choose a reference source." if self.source is None else
                                 "The renderer is ready. Choose Another for a new photo.")
            return
        if error:
            detail = error if len(error) <= 360 else error[:357] + "…"
            self.set_message(f"I couldn’t finish this photo. {detail}")
        elif not self.load(path, title):
            self.set_message("The photo was saved but could not be displayed.")

    def set_message(self, message):
        self.original = self.preview = self.current = self.divisor = None
        self.save_button.configure(state="disabled")
        self.save_status.set("")
        self.caption.set("")
        self.canvas.itemconfigure(self.image, image="")
        self.canvas.itemconfigure(self.message, text=message)
        self.draw(self.canvas.winfo_width(), self.canvas.winfo_height())

    def load(self, path, caption):
        try:
            photo = tk.PhotoImage(master=self.window, file=path)
        except tk.TclError:
            return False
        self.current = path
        self.save_button.configure(state="normal")
        self.save_status.set("")
        self.original = photo
        self.divisor = None
        self.caption.set(caption)
        self.canvas.itemconfigure(self.message, text="")
        self.draw(self.canvas.winfo_width(), self.canvas.winfo_height())
        return True

    def save_as(self):
        if self.window is None or self.current is None or self.original is None:
            return
        window, source, profile = self.window, Path(self.current), self.profile
        try:
            folder = self.save_folders.get(profile)
            if folder is None or not folder.is_dir():
                try:
                    folder = known_folder("pictures")
                except (OSError, ValueError):
                    folder = Path.home()
                if not folder.is_dir():
                    folder = Path.home()
            location = filedialog.asksaveasfilename(
                parent=window, title="Save Maeve photo", initialdir=str(folder),
                initialfile=available_photo_name(source, folder), defaultextension=".png",
                filetypes=(("PNG image", "*.png"),), confirmoverwrite=True,
            )
            if not location or self.window is not window or self.current is None or Path(self.current) != source:
                return
            copied = export_photo(source, location)
        except (OSError, RuntimeError, ValueError, tk.TclError) as error:
            if self.window is window:
                self.save_status.set(f"Couldn’t save the photo. {error}")
            return
        if copied:
            self.save_folders[profile] = Path(location).absolute().parent
        self.save_status.set(f"Saved {Path(location).name}." if copied else "The photo is already saved there.")

    def draw(self, width, height):
        self.canvas.coords(self.message, width // 2, height // 2)
        self.canvas.itemconfigure(self.message, width=min(440, max(110, width - 32)))
        if self.original is None:
            return
        scale = max(1, ceil(max(self.original.width() / max(width - 14, 1),
                                self.original.height() / max(height - 14, 1))))
        if scale != self.divisor:
            self.preview = self.original if scale == 1 else self.original.subsample(scale)
            self.canvas.itemconfigure(self.image, image=self.preview)
            self.divisor = scale
        self.canvas.coords(self.image, width // 2, height // 2)

    def close(self):
        if self.window is not None:
            self.window.destroy()

    def destroyed(self, event):
        if event.widget is self.window:
            self.generation += 1
            self.window = self.profile = self.current = None
            self.original = self.preview = None
            self.divisor = None
