"""Landing pages and task starters for the Maeve desktop workspaces."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from pathlib import Path
import tkinter as tk
from tkinter import font, ttk

from maeve_appearance import portrait_for, room_backdrop_for


PERSONAL_HERO = Path(__file__).resolve().parent / "assets/maeve-personal-hero.png"
WORKSPACE_ART = PERSONAL_HERO.parent / "workspace-art"

WORKSPACES = (
    ("home", "Home"),
    ("conversation", "Conversation"),
    ("coding", "Coding"),
    ("media", "Photos & Video"),
    ("bible", "Bible Study"),
)

PALETTES = {
    "professional": {
        "surface": "#1b1922", "hero": "#25212e", "card": "#221f2a", "border": "#494052",
        "ink": "#f3edf8", "muted": "#c9bfd2", "accent": "#d2b5ec", "button": "#332b41",
        "input": "#17141e", "disabled": "#9a8fa7",
    },
    "personal": {
        "surface": "#1c1118", "hero": "#32202b", "card": "#2a1a25", "border": "#684454",
        "ink": "#fff0ea", "muted": "#e0bebd", "accent": "#efbd88", "button": "#482a3b",
        "input": "#1a1017", "disabled": "#b49a9b",
    },
}

PAGE_PALETTES = {
    "coding": {
        "surface": "#121e22", "hero": "#17292c", "card": "#1a272d", "border": "#376065",
        "ink": "#edfafa", "muted": "#bbd4d4", "accent": "#91dec9", "button": "#233e42", "input": "#111c21",
    },
    "media": {
        "surface": "#211827", "hero": "#302033", "card": "#2a1e2f", "border": "#624468",
        "ink": "#fcf0f9", "muted": "#d5bdcf", "accent": "#f2baf0", "button": "#49304f", "input": "#1b1321",
    },
    "bible": {
        "surface": "#272119", "hero": "#352a1d", "card": "#30271d", "border": "#695437",
        "ink": "#fff3dc", "muted": "#dfcdb0", "accent": "#efc684", "button": "#4b3927", "input": "#221a12",
    },
}

PERSONAL_PAGE_COLORS = {
    "coding": {"surface": "#121c1e", "hero": "#18302e", "card": "#1a2828", "accent": "#9bd5b4"},
    "media": {"surface": "#21131f", "hero": "#3b2036", "card": "#311b2f", "accent": "#efa8d6"},
    "bible": {"surface": "#261d17", "hero": "#422d20", "card": "#36271e", "accent": "#f2c295"},
}

HOME_CARDS = (
    ("conversation", "Conversation", "Pick up a thread or start a new one with Maeve."),
    ("coding", "Coding", "Work through a bug, review a change, or plan a feature."),
    ("media", "Photos & Video", "Create a photo or animate an image in chat."),
    ("bible", "Bible Study", "Read an ESV passage and explore it with Maeve."),
)

CODING_CARDS = (
    ("Debug an issue", "Start from the symptoms and narrow down the cause.",
     "Help me debug an issue. I’ll share the expected behavior, what happened, and the relevant error or code."),
    ("Review a change", "Check a patch for regressions and edge cases.",
     "Review the code change I’m about to share. Start with likely regressions and explain how to verify each finding."),
    ("Plan a feature", "Turn a feature idea into an implementation plan.",
     "Help me plan a feature. I’ll share the goal and current stack. Break it into small, testable implementation steps."),
    ("Explain code", "Walk through a snippet or trace an unfamiliar flow.",
     "Walk me through the code I’m about to share. Explain how data moves through it and which details matter."),
)


class WorkspacePages:
    def __init__(self, parent, *, family, display_family, navigate, prefill, send, choose_video, lookup,
                 setup_esv, choose_reference=None, profile="professional"):
        self.family = family
        self.display_family = display_family
        self.mono_family = "Cascadia Mono" if "Cascadia Mono" in font.families(parent) else "Consolas"
        self.navigate = navigate
        self.prefill = prefill
        self.send = send
        self.choose_video = choose_video
        self.choose_reference = choose_reference
        self.lookup = lookup
        self.setup_esv = setup_esv
        self.profile = profile
        self.colors = PALETTES[profile]
        self.busy = False
        self.page = None
        self.controls = []
        self.wrapping = []
        self.card_grid = None
        self.cards = []
        self.card_art = []
        self.home_previews = {}
        self.home_title_font = font.Font(root=parent, family=family, size=12, weight="bold")
        self.home_detail_font = font.Font(root=parent, family=family, size=10)
        self.workspace_images = {}
        self.art = None
        self.backdrop = None
        self.art_holder = None
        self.beach_art = None
        self.hero_art = None
        self.hero_art_compact = None
        self.reference = tk.StringVar(master=parent)
        self.lookup_feedback = tk.StringVar(master=parent)
        self.pending_scroll = None
        self.pending_layout = None
        self.pending_focus = None
        c = self.colors
        self.frame = tk.Frame(parent, bg=c["surface"])
        self.style = ttk.Style(self.frame)
        self.scrollbar = ttk.Scrollbar(self.frame, orient="vertical")
        self.canvas = tk.Canvas(self.frame, bg=c["surface"], highlightthickness=0, borderwidth=0, takefocus=False)
        self.canvas.pack(fill="both", expand=True, side="left")
        self.canvas.configure(yscrollcommand=self.update_scrollbar)
        self.scrollbar.configure(command=self.canvas.yview)
        self.content = tk.Frame(self.canvas, bg=c["surface"])
        self.inner = self.canvas.create_window(0, 0, anchor="nw", window=self.content)
        self.canvas.bind("<Configure>", self.resize)
        self.content.bind("<Configure>", self.queue_scroll_region)
        self.canvas.bind("<MouseWheel>", self.scroll)
        self.frame.bind("<Destroy>", self.destroyed)
        self.show("home")

    def show(self, page):
        sections = {
            "home": self.build_home, "conversation": self.build_conversation, "coding": self.build_coding,
            "media": self.build_media, "bible": self.build_bible,
        }
        if page == self.page:
            return
        section = sections[page]
        self.page = page
        self.colors = PALETTES[self.profile] | PAGE_PALETTES.get(page, {})
        if self.profile == "personal":
            self.colors.update(PERSONAL_PAGE_COLORS.get(page, {}))
        for widget in (self.frame, self.canvas, self.content):
            widget.configure(bg=self.colors["surface"])
        c = self.colors
        scrollbar_style = f"Maeve.{self.profile}.{page}.Vertical.TScrollbar"
        self.style.configure(scrollbar_style, background=c["border"], troughcolor=c["surface"],
                             bordercolor=c["surface"], lightcolor=c["border"], darkcolor=c["border"], width=10)
        self.style.map(scrollbar_style, background=[("active", c["accent"])])
        self.scrollbar.configure(style=scrollbar_style)
        for child in self.content.winfo_children():
            child.destroy()
        self.controls.clear()
        self.wrapping.clear()
        self.card_grid = None
        self.cards.clear()
        self.card_art.clear()
        self.art_holder = None
        self.beach_art = None
        self.lookup_feedback.set("")
        section()
        self.bind_page(self.content)
        self.set_busy(self.busy)
        width = self.canvas.winfo_width()
        self.arrange(width if width > 1 else 410, self.canvas.winfo_height())
        self.queue_scroll_region()
        self.canvas.yview_moveto(0)

    def set_busy(self, busy):
        self.busy = bool(busy)
        for control in self.controls:
            control.configure(state="disabled" if self.busy else "normal")
            if isinstance(control, tk.Button):
                control.event_generate("<<WorkspaceButtonState>>")

    def destroyed(self, event):
        if event.widget == self.frame:
            for pending in (self.pending_scroll, self.pending_layout, self.pending_focus):
                if pending:
                    self.frame.after_cancel(pending)
            self.pending_scroll = self.pending_layout = self.pending_focus = None

    def bind_page(self, widget):
        widget.bind("<MouseWheel>", self.scroll)
        if isinstance(widget, (tk.Button, tk.Entry)):
            widget.bind("<FocusIn>", lambda event: self.scroll_to_focus(event.widget), add=True)
        for child in widget.winfo_children():
            self.bind_page(child)

    def scroll(self, event):
        if self.canvas.yview() != (0, 1):
            self.canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
        return "break"

    def scroll_to_focus(self, widget):
        if self.pending_focus:
            self.canvas.after_cancel(self.pending_focus)
        self.pending_focus = self.canvas.after_idle(self.ensure_visible, widget)

    def ensure_visible(self, widget):
        self.pending_focus = None
        if not widget.winfo_exists() or not self.canvas.winfo_ismapped():
            return
        height = self.content.winfo_height()
        viewport = self.canvas.winfo_height()
        top = self.canvas.canvasy(0)
        target = widget.winfo_rooty() - self.content.winfo_rooty()
        bottom = target + widget.winfo_height()
        if target < top:
            self.canvas.yview_moveto(max(0, target - 12) / height)
        elif bottom > top + viewport:
            self.canvas.yview_moveto((bottom - viewport + 12) / height)

    def update_scrollbar(self, low, high):
        self.scrollbar.set(low, high)
        if float(low) <= 0 and float(high) >= 1:
            self.scrollbar.pack_forget()
        elif not self.scrollbar.winfo_manager():
            self.scrollbar.pack(fill="y", side="right", before=self.canvas)

    def queue_scroll_region(self, _event=None):
        if self.pending_scroll:
            self.canvas.after_cancel(self.pending_scroll)
        self.pending_scroll = self.canvas.after_idle(self.update_scroll_region)

    def update_scroll_region(self):
        self.pending_scroll = None
        # Keep a scrollable natural height at small sizes and fill the viewport at large sizes.
        height = max(self.content.winfo_reqheight(), self.canvas.winfo_height()) if self.page == "home" else 0
        if int(self.canvas.itemcget(self.inner, "height")) != height:
            self.canvas.itemconfigure(self.inner, height=height)
        if height:
            self.canvas.configure(scrollregion=(0, 0, self.canvas.winfo_width(), height))
        else:
            self.canvas.configure(scrollregion=self.canvas.bbox(self.inner))

    def resize(self, event):
        if self.pending_layout:
            self.canvas.after_cancel(self.pending_layout)
        self.pending_layout = self.canvas.after_idle(self.arrange, event.width, event.height)

    def arrange(self, width, height):
        self.pending_layout = None
        self.canvas.itemconfigure(self.inner, width=width)
        layout_width = max(width, self.frame.winfo_width())
        show_art = layout_width >= 475
        if self.beach_art is not None:
            show_art = width >= 530
            self.beach_art.configure(image=self.workspace_image("beach", 2 if show_art else 3))
            if show_art:
                self.beach_art.grid(row=0, column=1, padx=(0, 16), pady=12)
            else:
                self.beach_art.grid(row=1, column=0, padx=16, pady=(0, 12))
        elif self.art_holder is not None:
            if show_art:
                self.art_holder.grid()
            else:
                self.art_holder.grid_remove()
        home = self.page == "home"
        two_column_width = 690 if home else 555
        card_columns = 2 if layout_width >= two_column_width else 1
        card_art_size = 0
        if home:
            card_art_size = self.resize_home_art(width, height, card_columns)
        if self.card_grid:
            for index, card in enumerate(self.cards):
                card.grid(row=index // card_columns, column=index % card_columns, sticky="nsew",
                          padx=(0, 6) if index % 2 == 0 and card_columns == 2 else
                               ((6, 0) if card_columns == 2 else 0), pady=(0, 12))
            for column in (0, 1):
                self.card_grid.columnconfigure(column, weight=int(column < card_columns),
                                               uniform="cards" if column < card_columns else "")
            if home:
                for row in range(len(self.cards)):
                    active = row * card_columns < len(self.cards)
                    self.card_grid.rowconfigure(row, weight=int(active), uniform="home" if active else "")
        for label, region in self.wrapping:
            available = max(150, width - 64)
            if region == "hero":
                available -= self.art_holder.winfo_reqwidth() + 22 if self.art_holder is not None and show_art else 0
            elif region in ("card", "card_art"):
                available = (width - 96) // 2 if card_columns == 2 else width - 76
                if region == "card_art":
                    available -= card_art_size
            elif region == "form":
                available = width - 76
            label.configure(wraplength=max(100 if region == "card_art" else 150, available))
        self.queue_scroll_region()

    def resize_home_art(self, width, height, columns):
        card_width = (width - 52) // 2 if columns == 2 else width - 40
        photo_width = min(card_width * 0.60, card_width - 172)
        if columns == 2:
            header = (328 if width >= 690 else 238) if self.profile == "personal" else 228
            photo_width = min(photo_width, max(144, (height - header - 4 - 2 * 38) * 2 / 3))
        else:
            photo_width = min(photo_width, max(112, (height - 120) * 2 / 3))
        # Group nearby widths during window drags and retain just the current image for each card.
        photo_width = max(96, min(960, int(photo_width) // 16 * 16))
        for preview, artwork in self.card_art:
            cached_width, photo = self.home_previews.get(artwork, (0, None))
            if cached_width != photo_width:
                source = self.workspace_image(artwork, 1)
                photo = self.scale_photo(source, photo_width)
                self.home_previews[artwork] = photo_width, photo
            if preview.cget("image") != str(photo):
                preview.configure(image=photo)
        size = max(0, min(6, (width - 690) // 175))
        self.home_title_font.configure(size=12 + size)
        self.home_detail_font.configure(size=10 + size // 2)
        return photo_width + 14

    def scale_photo(self, source, width):
        if width == source.width():
            return source
        height = round(source.height() * width / source.width())
        # Tk's PPM format exposes RGB bytes for sampling without adding a runtime dependency.
        pixels = source.tk.call(source, "data", "-format", "ppm").split(b"\n", 3)[3]
        stride = source.width() * 3
        columns = [int((x + 0.5) * source.width() / width) * 3 for x in range(width)]
        rows = [int((y + 0.5) * source.height() / height) * stride for y in range(height)]
        data = bytearray(f"P6\n{width} {height}\n255\n".encode("ascii"))
        for row in rows:
            data.extend(b"".join(pixels[row + x:row + x + 3] for x in columns))
        return tk.PhotoImage(master=self.frame, data=bytes(data), format="ppm")

    def text(self, parent, text, *, bg, size=11, display=False, mono=False, bold=False, color="ink", region=None):
        style = (self.mono_family if mono else (self.display_family if display else self.family), size)
        if bold:
            style += ("bold",)
        label = tk.Label(parent, text=text, bg=bg, fg=self.colors[color], font=style, anchor="w", justify="left",
                         borderwidth=0)
        if region:
            self.wrapping.append((label, region))
        return label

    def button(self, parent, text, command, *, primary=False, task=True):
        c = self.colors
        background, ink = (c["accent"], c["input"]) if primary else (c["button"], c["ink"])
        button = tk.Button(parent, text=text, command=command, relief="flat", borderwidth=0,
                           bg=background, fg=ink,
                           activebackground=c["ink"], activeforeground=c["input"], disabledforeground=c["disabled"],
                           highlightthickness=1, highlightcolor=c["accent"], highlightbackground=c["border"],
                           font=(self.family, 10, "bold"), padx=12, pady=7, takefocus=True)

        def update_button(hover=False):
            enabled = button.cget("state") != "disabled"
            button.configure(bg=c["ink"] if hover and enabled else (background if enabled else c["button"]),
                             fg=c["input"] if hover and enabled else ink,
                             cursor="hand2" if enabled else "")

        def keyboard_activate(_event):
            button.invoke()
            return "break"

        button.bind("<Enter>", lambda _: update_button(True), add=True)
        button.bind("<Leave>", lambda _: update_button(), add=True)
        button.bind("<<WorkspaceButtonState>>", lambda _: update_button())
        button.bind("<Return>", keyboard_activate)
        update_button()
        if task:
            self.controls.append(button)
        return button

    def hero(self, title, detail, *, portrait=False, artwork=None):
        c = self.colors
        if portrait and self.profile == "personal" and self.cinematic_hero(title, detail):
            return
        hero = tk.Frame(self.content, bg=c["hero"], highlightbackground=c["border"], highlightthickness=1)
        hero.pack(fill="x", padx=20, pady=(16, 13))
        hero.columnconfigure(0, weight=1)
        words = tk.Frame(hero, bg=c["hero"])
        words.grid(row=0, column=0, sticky="ew", padx=18, pady=16)
        accent = tk.Frame(words, bg=c["accent"], width=32, height=2)
        accent.pack(anchor="w", pady=(0, 9))
        coding = self.page == "coding"
        self.text(words, title, bg=c["hero"], size=28, display=not coding, mono=coding,
                  bold=coding, region="hero").pack(fill="x")
        self.text(words, detail, bg=c["hero"], color="muted", region="hero").pack(fill="x", pady=(5, 0))
        if portrait or artwork:
            self.place_art(hero, artwork)
        return words

    def cinematic_hero(self, title, detail):
        if self.hero_art is None:
            try:
                self.hero_art = tk.PhotoImage(master=self.frame, file=str(PERSONAL_HERO))
                self.hero_art_compact = self.hero_art.subsample(2)
            except (OSError, tk.TclError):
                return False
        c = self.colors
        hero = tk.Canvas(self.content, bg="#191018", height=166, borderwidth=0,
                         highlightthickness=1, highlightbackground=c["border"], takefocus=False)
        hero.pack(fill="x", padx=20, pady=(15, 15))
        image = hero.create_image(0, 0, anchor="ne", image=self.hero_art)
        rule = hero.create_line(0, 0, 0, 0, fill=c["accent"], width=2)
        heading = hero.create_text(0, 0, anchor="nw", text=title, fill=c["ink"], font=(self.display_family, 38))
        message = hero.create_text(0, 0, anchor="nw", text=detail, fill=c["muted"], font=(self.family, 11))

        def fit(event):
            width = event.width
            narrow = width < 370
            compact = width < 690
            height = 220 if narrow else (166 if compact else 256)
            art = self.hero_art_compact if compact else self.hero_art
            pad = 18 if compact else 28
            top = 18 if narrow else (28 if compact else 70)
            text_width = width - 2 * pad if narrow else max(125, width - (150 if compact else 464) - pad)
            if int(hero.cget("height")) != height:
                hero.configure(height=height)
            hero.itemconfigure(image, image=art)
            hero.coords(image, width - 1, height - art.height() if narrow else (height - art.height()) // 2)
            hero.coords(rule, pad, top, pad + (22 if compact else 32), top)
            hero.itemconfigure(heading, width=text_width, font=(self.display_family, 24 if compact else 38))
            hero.coords(heading, pad, top + 11)
            hero.itemconfigure(message, width=text_width, font=(self.family, 10 if compact else 11))
            bounds = hero.bbox(heading)
            hero.coords(message, pad, bounds[3] + (6 if compact else 9))

        hero.bind("<Configure>", fit)
        return True

    def load_portrait(self):
        if self.art is None:
            try:
                image = tk.PhotoImage(master=self.frame, file=str(portrait_for(self.profile)))
                self.art = image.subsample(2, 2)
            except (OSError, tk.TclError):
                pass

    def workspace_image(self, artwork, subsample):
        images = self.workspace_images.setdefault(artwork, {})
        if 1 not in images:
            path = WORKSPACE_ART / f"{self.profile}-{artwork}.png"
            try:
                images[1] = tk.PhotoImage(master=self.frame, file=str(path))
            except (OSError, tk.TclError):
                return None
        if subsample not in images:
            images[subsample] = images[1].subsample(subsample)
        return images[subsample]

    def place_art(self, hero, artwork):
        c = self.colors
        if artwork == "beach":
            photo = self.workspace_image("beach", 2)
            if photo is not None:
                self.art_holder = self.beach_art = tk.Label(
                    hero, image=photo, bg=c["hero"], borderwidth=0,
                    highlightthickness=1, highlightbackground=c["border"],
                )
                return
            artwork = "studio"
        if artwork == "terminal" or artwork == "book":
            self.art_holder = tk.Canvas(hero, width=138, height=105, bg=c["hero"], highlightthickness=0,
                                        borderwidth=0, takefocus=False)
            self.draw_motif(artwork)
            self.art_holder.grid(row=0, column=1, padx=(0, 16), pady=12)
            return
        self.load_portrait()
        if self.art is None:
            return
        backdrop_path = room_backdrop_for(self.profile)
        if backdrop_path is not None and self.backdrop is None and artwork != "studio":
            try:
                self.backdrop = tk.PhotoImage(master=self.frame, file=str(backdrop_path))
            except (OSError, tk.TclError):
                pass
        if artwork == "studio":
            self.art_holder = tk.Canvas(hero, width=136, height=152, bg=c["hero"], highlightthickness=0,
                                        borderwidth=0, takefocus=False)
            self.art_holder.create_rectangle(2, 2, 122, 148, fill=c["card"], outline=c["accent"])
            self.art_holder.create_image(8, 7, anchor="nw", image=self.art)
            self.art_holder.create_oval(98, 111, 134, 147, fill=c["button"], outline=c["accent"])
            self.art_holder.create_polygon(112, 121, 112, 137, 124, 129, fill=c["ink"], outline="")
            self.art_holder.grid(row=0, column=1, padx=(0, 14), pady=10)
            return
        width, height = (174 if self.backdrop else self.art.width()) + 2, self.art.height() + 2
        self.art_holder = tk.Canvas(hero, width=width, height=height, bg=c["hero"],
                                    highlightthickness=0, borderwidth=0, takefocus=False)
        if self.backdrop:
            self.art_holder.create_image(0, height // 2, image=self.backdrop, anchor="w")
        self.art_holder.create_image(width - 1, 1, anchor="ne", image=self.art)
        self.art_holder.create_rectangle(width - self.art.width() - 2, 0, width - 1, height - 1,
                                         outline=c["border"])
        self.art_holder.grid(row=0, column=1, padx=(0, 12), pady=9)

    def draw_motif(self, artwork):
        canvas = self.art_holder
        c = self.colors
        if artwork == "terminal":
            canvas.create_rectangle(6, 9, 130, 93, outline=c["border"], fill=c["input"], width=2)
            canvas.create_line(7, 25, 129, 25, fill=c["border"])
            canvas.create_line(22, 45, 34, 55, 22, 65, fill=c["accent"], width=2)
            canvas.create_line(43, 65, 60, 65, fill=c["accent"], width=2)
            canvas.create_line(75, 45, 112, 45, fill=c["border"], width=2)
            canvas.create_line(75, 56, 102, 56, fill=c["border"], width=2)
        else:
            canvas.create_polygon(12, 27, 46, 23, 69, 30, 92, 23, 126, 27, 126, 81, 94, 77, 69, 85,
                                  44, 77, 12, 81, outline=c["accent"], fill=c["card"], width=2)
            canvas.create_line(69, 30, 69, 85, fill=c["accent"], width=2)
            for y in (42, 52, 62):
                canvas.create_line(22, y, 45, y - 3, 61, y + 1, fill=c["border"], width=2)
                canvas.create_line(77, y + 1, 93, y - 3, 116, y, fill=c["border"], width=2)

    def section(self, title):
        c = self.colors
        self.text(self.content, title, bg=c["surface"], bold=True, size=12).pack(fill="x", padx=20, pady=(2, 8))
        self.card_grid = tk.Frame(self.content, bg=c["surface"])
        home = self.page == "home"
        self.card_grid.pack(fill="both" if home else "x", expand=home, padx=20, pady=(0, 4))
        if home:
            self.card_grid.bind("<Configure>", self.queue_scroll_region)

    def card(self, title, detail, action, command, *, task=True, accent=None, artwork=None):
        c = self.colors
        home = self.page == "home"
        tile = tk.Frame(self.card_grid, bg=c["card"], highlightbackground=c["border"], highlightthickness=1,
                        padx=13, pady=11)
        self.cards.append(tile)
        words = tile
        region = "card"
        photo = self.workspace_image(artwork, 1) if artwork else None
        targets = [tile]
        if home:
            words = tk.Frame(tile, bg=c["card"])
            tile.columnconfigure(0, weight=1)
            tile.rowconfigure(0, weight=1)
            words.grid(row=0, column=0, sticky="ew")
            targets.append(words)
        if photo is not None:
            preview = tk.Label(tile, bg=c["card"], borderwidth=0,
                               highlightthickness=1, highlightbackground=c["border"])
            preview.grid(row=0, column=1, padx=(12, 0))
            self.card_art.append((preview, artwork))
            targets.append(preview)
            region = "card_art"
        heading = self.text(words, title, bg=c["card"], display=self.page == "bible", mono=self.page == "coding",
                            bold=True, size=12, region=region)
        if accent:
            heading.configure(fg=accent)
        heading.pack(fill="x")
        description = self.text(words, detail, bg=c["card"], color="muted", size=10, region=region)
        description.pack(fill="x", pady=(4, 8))
        button = self.button(words, action, command, task=task)
        button.pack(anchor="w", side="bottom")
        if home:
            heading.configure(font=self.home_title_font)
            description.configure(font=self.home_detail_font)
            self.bind_home_card(tile, button, (*targets, heading, description))

    def bind_home_card(self, tile, button, targets):
        def contains(event):
            x = event.x_root - tile.winfo_rootx()
            y = event.y_root - tile.winfo_rooty()
            return 0 <= x < tile.winfo_width() and 0 <= y < tile.winfo_height()

        def activate(event):
            if contains(event):
                button.focus_set()
                button.invoke()
            return "break"

        def highlight(active):
            tile.configure(highlightbackground=self.colors["accent" if active else "border"])

        for widget in (*targets, button):
            widget.bind("<Enter>", lambda event: highlight(True), add=True)
            widget.bind("<Leave>", lambda event: highlight(contains(event)), add=True)
        for widget in targets:
            widget.configure(cursor="hand2")
            widget.bind("<ButtonRelease-1>", activate)

    def build_home(self):
        personal = self.profile == "personal"
        self.hero("Welcome back, love." if personal else "Maeve",
                  "What would you like to do together?" if personal else
                  "Your local assistant for conversation, coding, media, and Bible study.", portrait=True)
        self.section("Workspaces")
        for page, title, description in HOME_CARDS:
            accent = PAGE_PALETTES.get(page, self.colors)["accent"]
            self.card(title, description, f"Open {title.lower()}", lambda p=page: self.navigate(p),
                      task=False, accent=accent, artwork=page)

    def build_conversation(self):
        personal = self.profile == "personal"
        self.hero("Hey, love." if personal else "Conversation",
                  "Tell me what’s on your mind. I’m here." if personal else
                  "Talk through an idea, reflect on your day, or continue a previous conversation.", portrait=True)
        self.section("Start a conversation")
        self.card("The Archives", "Ask Maeve about indexed files in the folders you add in Maeve Hub.",
                  "Ask The Archives", lambda: self.prefill("/archives "))
        self.card("Check in", "Take a minute to talk through your day.", "Draft a check-in",
                  lambda: self.prefill("Hey Maeve, can we talk about how my day went?"))
        self.card("Think it through", "Get another perspective on a choice or idea.", "Draft a question",
                  lambda: self.prefill("I’d like to think through an idea with you. Can you help me explore it?"))
        self.card("Organize a folder", "Preview how Maeve would sort files by type before moving them.",
                  "Choose a folder", lambda: self.send("/organize"))
        self.card("Windows drivers", "Review and install driver updates from Windows Update.",
                  "Check for updates", lambda: self.send("/drivers updates"))

    def build_coding(self):
        self.hero("Coding", "Draft a request and add the relevant code, logs, or constraints in chat.", artwork="terminal")
        self.section("Start with")
        for title, detail, prompt in CODING_CARDS:
            self.card(title, detail, f"Draft {title.lower().split()[0]} prompt", lambda text=prompt: self.prefill(text))

    def build_media(self):
        self.hero("Photos & Video", "Generate photos and clips locally. Finished media appears in this chat.",
                  artwork="beach" if self.profile == "personal" else "studio")
        self.section("Create media")
        self.card("Generate a photo", "Describe the scene, lighting, and framing.", "Draft a photo prompt",
                  lambda: self.prefill("/image Maeve by a window at golden hour, candid portrait, natural light"))
        if self.profile == "personal" and self.choose_reference is not None:
            self.card("Recreate a reference", "Use a local photo of one or two people as a guide for Maeve.",
                      "Choose reference…", self.choose_reference)
            self.card("Recreate and animate", "Create a Maeve still from your reference, then animate it.",
                      "Choose video reference…", lambda: self.choose_reference(video=True))
        self.card("Animate the latest photo", "Give Maeve a motion direction for a short clip.", "Draft a motion prompt",
                  lambda: self.prefill("/video She turns slightly toward the camera and gives a small wave."))
        self.card("Animate a still now", "Use the most recent photo with the default motion.", "Animate latest photo",
                  lambda: self.send("/video"))
        self.card("Animate a local image", "Choose a PNG, JPEG, or WebP from your computer.", "Choose image…",
                  self.choose_video)

    def build_bible(self):
        c = self.colors
        self.hero("Bible Study", "Open the ESV reader for a passage, then bring the text into chat to study with Maeve.",
                  artwork="book")
        passage = tk.Frame(self.content, bg=c["card"], highlightbackground=c["border"], highlightthickness=1,
                           padx=14, pady=12)
        passage.pack(fill="x", padx=20, pady=(0, 13))
        passage.columnconfigure(0, weight=1)
        self.text(passage, "ESV passage", bg=c["card"], size=15, display=True, bold=True,
                  color="accent").grid(row=0, column=0, sticky="w")
        self.button(passage, "ESV setup", self.setup_esv).grid(row=0, column=1, sticky="e")
        self.text(passage, "Enter a book, chapter, or verse range. For example, Psalm 23 or John 1:1–5.",
                  bg=c["card"], color="muted", size=10, region="form").grid(row=1, column=0, columnspan=2,
                                                                           sticky="ew", pady=(4, 8))
        entry = tk.Entry(passage, textvariable=self.reference, bg=c["input"], fg=c["ink"],
                         insertbackground=c["ink"], disabledbackground=c["input"], disabledforeground=c["disabled"],
                         font=(self.family, 11), width=12, relief="flat", highlightthickness=1,
                         highlightcolor=c["accent"], highlightbackground=c["border"])
        entry.grid(row=2, column=0, sticky="ew", ipady=7, padx=(0, 8))
        entry.bind("<Return>", self.submit_lookup)
        self.controls.append(entry)
        self.button(passage, "Read passage", self.submit_lookup, primary=True).grid(row=2, column=1, sticky="ew")
        feedback = self.text(passage, "", bg=c["card"], color="accent", size=10, region="form")
        feedback.configure(textvariable=self.lookup_feedback)
        feedback.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        self.section("Study starters")
        self.card("Read in context", "Explore how the verses fit into their chapter.", "Draft a context question",
                  lambda: self.prefill("Help me read an ESV passage in context. I’ll share the passage I’m studying."))
        self.card("Reflect together", "Work through a passage with one question at a time.", "Draft a reflection",
                  lambda: self.prefill("Help me reflect on an ESV passage one question at a time. I’ll share the passage."))

    def submit_lookup(self, _event=None):
        if self.busy:
            return "break"
        reference = self.reference.get().strip()
        if not reference:
            self.lookup_feedback.set("Enter a passage to look up.")
        else:
            self.lookup_feedback.set(self.lookup(reference) or "")
        return "break"
