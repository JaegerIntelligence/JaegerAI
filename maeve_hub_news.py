"""A personalized headline briefing and source feed for Maeve Hub."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Thread
from time import monotonic
import tkinter as tk
from tkinter import ttk

from maeve_hub_news_data import FeedSource, load_news, refresh_news, valid_article_url
from maeve_hub_portraits import fit_portrait as resize_portrait, portrait_budget


TOPICS = {
    "gaming": "Gaming",
    "pc": "PC & Windows",
    "ai": "Local AI",
    "photo": "Photography",
    "faith": "Christian news",
    "music": "Rock & metal",
}
SOURCES = (
    FeedSource("destiny", "Bungie on Steam", "gaming",
               "https://store.steampowered.com/feeds/news/app/1085660/?cc=US&l=english",
               article_hosts=("store.steampowered.com",)),
    FeedSource("xbox", "Xbox Wire", "gaming", "https://news.xbox.com/en-us/feed/"),
    FeedSource("windows", "Windows Experience Blog", "pc", "https://blogs.windows.com/windowsexperience/feed/"),
    FeedSource("windows-it", "Windows IT Pro Blog", "pc",
               "https://techcommunity.microsoft.com/t5/s/gxcuf89792/rss/board?board.id=Windows-ITPro-blog"),
    FeedSource("geforce", "NVIDIA GeForce", "pc", "https://www.nvidia.com/content/rss/geforce/news/index.php"),
    FeedSource("gpuopen", "AMD GPUOpen", "pc", "https://gpuopen.com/feed.xml"),
    FeedSource("ollama", "Ollama Blog", "ai", "https://ollama.com/blog/rss.xml"),
    FeedSource("ollama-releases", "Ollama Releases", "ai", "https://github.com/ollama/ollama/releases.atom",
               title_prefix="Ollama "),
    FeedSource("comfyui", "ComfyUI", "ai", "https://github.com/Comfy-Org/ComfyUI/releases.atom",
               title_prefix="ComfyUI "),
    FeedSource("llama", "llama.cpp", "ai", "https://github.com/ggml-org/llama.cpp/releases.atom",
               title_prefix="llama.cpp "),
    FeedSource("nikon", "Nikon Imaging", "photo", "https://www.nikon.com/company/rss/feeds/imaging.rss"),
    FeedSource("dpreview", "DPReview", "photo", "https://www.dpreview.com/feeds/news.xml", official=False),
    FeedSource("christian-today", "Christian Today", "faith", "https://www.christiantoday.com/rss.xml", official=False),
    FeedSource("christian-post", "The Christian Post", "faith",
               "https://www.christianpost.com/category/church-ministries/rss", official=False),
    FeedSource("season-of-mist", "Season of Mist", "music", "https://www.season-of-mist.com/news/feed/"),
    FeedSource("blabbermouth", "Blabbermouth", "music", "https://blabbermouth.net/feed", official=False),
)
REFRESH_SECONDS = 30 * 60
HOME_TOPICS = ("gaming", "pc", "ai")
TOPIC_COLORS = dict(zip(TOPICS, ("#f5a9db", "#c7a8fb", "#9bdccf", "#f3bb90", "#d9b7f7", "#e7a7a7")))
NEWS_ART = Path(__file__).resolve().parent / "assets" / "hub-art"
NEWS_PORTRAITS = {profile: NEWS_ART / f"{profile}-news.png" for profile in ("professional", "personal")}


def date_label(date):
    if date is None:
        return "Date unavailable"
    local = date if not (date.hour or date.minute or date.second) else date.astimezone()
    return f"{local:%b} {local.day}" if local.year == datetime.now().year else f"{local:%b} {local.day}, {local.year}"


def story_age(published):
    if published and (published.hour or published.minute or published.second):
        age = datetime.now(timezone.utc) - published
        if timedelta(0) <= age < timedelta(hours=1):
            minutes = age.seconds // 60
            return f"{minutes}m ago" if minutes else "Just now"
        if timedelta(hours=1) <= age < timedelta(days=1):
            return f"{age.seconds // 3600}h ago"
    return date_label(published)


def briefing(items):
    first_by_topic = {}
    for item in items:
        if item.source_key in ("ollama-releases", "comfyui", "llama") and any(
            marker in item.title.casefold() for marker in ("-rc", "-alpha", "-beta", "nightly")
        ):
            continue
        previous = first_by_topic.setdefault(item.category, item)
        if not previous.official and item.official and item.published == previous.published:
            first_by_topic[item.category] = item
    return tuple(first_by_topic[topic] for topic in HOME_TOPICS if topic in first_by_topic)


class NewsPage:
    def __init__(self, parent, *, palette, family, display, button, go_to_news):
        self.colors = palette
        self.family = family
        self.display = display
        self.button = button
        self.go_to_news = go_to_news
        self.snapshot = None
        self.busy = False
        self.last_attempt = None
        self.last_error = None
        self.events = SimpleQueue()
        self.new_urls = set()
        self.story_cards = {}
        self.story_buttons = {}
        self.story_text = []
        self.story_metadata = []
        self.feature_columns = 1
        self.active_columns = 1
        self.feed_dirty = True
        self.pending_scroll = None
        self.last_age_update = monotonic()
        self.briefing_links = []
        self.profile = "professional"
        self.portraits = {}
        self.illustrated = False
        self.frame = tk.Frame(parent, bg=palette["background"])
        self.status = tk.StringVar(master=self.frame, value="Checking publisher feeds…")
        self.feed_state = tk.StringVar(master=self.frame, value="Updating feeds")
        self.home_status = tk.StringVar(master=self.frame, value="Checking publisher feeds…")
        self.filter = tk.StringVar(master=self.frame, value="All topics")
        self.build()

    def build(self):
        c = self.colors
        self.frame.columnconfigure(0, weight=1)
        self.frame.rowconfigure(1, weight=1)
        masthead = tk.Frame(self.frame, bg=c["background"])
        masthead.grid(row=0, column=0, columnspan=2, sticky="nsew")
        header = tk.Frame(masthead, bg=c["background"])
        header.pack(fill="x", pady=(0, 5))
        tk.Label(header, text="News", bg=c["background"], fg=c["ink"],
                 font=(self.display, 26)).pack(side="left")
        self.refresh_button = self.button(header, "Refresh news", self.refresh)
        self.refresh_button.pack(side="right")
        indicator = tk.Canvas(header, width=12, height=15, bg=c["background"], highlightthickness=0)
        indicator.pack(side="left", padx=(15, 3))
        self.state_light = indicator
        self.state_dot = indicator.create_oval(3, 5, 9, 11, fill=c["accent"], width=0)
        tk.Label(header, textvariable=self.feed_state, bg=c["background"], fg=c["muted"],
                 font=(self.family, 9, "bold")).pack(side="left")

        filters = tk.Frame(masthead, bg=c["background"])
        filters.pack(fill="x", pady=(0, 9))
        tk.Label(filters, text="Topic", bg=c["background"], fg=c["muted"],
                 font=(self.family, 10)).pack(side="left", padx=(0, 8))
        self.topic_select = ttk.Combobox(filters, state="readonly", textvariable=self.filter, width=16,
                                        values=("All topics", "Destiny 2", *TOPICS.values()))
        self.topic_select.pack(side="left")
        self.topic_select.bind("<<ComboboxSelected>>", lambda _event: self.render_feed(reset=True))
        self.status_label = tk.Label(filters, textvariable=self.status, fg=c["muted"], bg=c["background"],
                                     font=(self.family, 9), justify="right", anchor="e")
        self.status_label.pack(side="right", padx=(10, 0), fill="x", expand=True)

        self.portrait = tk.Label(self.frame, bg=c["surface"], borderwidth=0, padx=0, pady=0,
                                 highlightthickness=1, highlightbackground=c["border"])
        box = tk.Frame(self.frame, bg=c["background"])
        box.grid(row=1, column=0, columnspan=2, sticky="nsew")
        self.feed_box = box
        self.feed = tk.Canvas(box, bg=c["background"], width=1, height=1, highlightthickness=0,
                              borderwidth=0, yscrollincrement=24, takefocus=True)
        scrollbar = ttk.Scrollbar(box, orient="vertical", command=self.feed.yview, takefocus=False)
        scrollbar.pack(side="right", fill="y", padx=(8, 0))
        self.feed.configure(yscrollcommand=scrollbar.set)
        self.feed.pack(side="left", fill="both", expand=True)
        self.feed_content = tk.Frame(self.feed, bg=c["background"])
        self.feed_window = self.feed.create_window(0, 0, window=self.feed_content, anchor="nw")
        self.feed_content.bind("<Configure>", lambda _event: self.update_scrollregion())
        self.feed.bind("<Configure>", self.resize_feed)
        self.scroll_tag = f"HubNewsScroll:{self.feed}"
        self.feed.bind_class(self.scroll_tag, "<MouseWheel>", self.scroll_wheel)
        self.feed.bindtags((self.scroll_tag, *self.feed.bindtags()))
        scrollbar.bindtags((self.scroll_tag, *scrollbar.bindtags()))
        for key, direction, amount in (("Prior", -1, "pages"), ("Next", 1, "pages"),
                                        ("Up", -1, "units"), ("Down", 1, "units")):
            self.feed.bind_class(self.scroll_tag, f"<{key}>",
                                 lambda _event, direction=direction, amount=amount: self.key_scroll(direction, amount))
        self.feed.bind_class(self.scroll_tag, "<Home>", lambda _event: self.feed.yview_moveto(0) or "break")
        self.feed.bind_class(self.scroll_tag, "<End>", lambda _event: self.feed.yview_moveto(1) or "break")
        self.feed_content.bindtags((self.scroll_tag, *self.feed_content.bindtags()))
        self.frame.bind("<Configure>", lambda event: self.fit_portrait(event.width, event.height))
        self.frame.bind("<Map>", lambda _event: self.frame.after_idle(self.show_feed))

    def show_feed(self):
        if self.frame.winfo_ismapped() and self.feed_dirty:
            self.render_feed()

    def update_scrollregion(self):
        self.feed.configure(scrollregion=self.feed.bbox(self.feed_window) or (0, 0, 0, 0))

    def resize_feed(self, event):
        self.feed.itemconfigure(self.feed_window, width=event.width)
        columns = 3 if event.width >= 635 else 2 if event.width >= 495 else 1
        if columns != self.feature_columns:
            self.feature_columns = columns
            self.render_feed()
        self.fit_story_text(event.width)

    def scroll_wheel(self, event):
        steps = int(event.delta / 120)
        return self.key_scroll(-(steps or (1 if event.delta > 0 else -1)) * 3, "units")

    def key_scroll(self, direction, amount):
        self.feed.yview_scroll(direction, amount)
        return "break"

    def set_profile(self, profile):
        if profile not in NEWS_PORTRAITS:
            raise ValueError(f"Unknown News profile: {profile}")
        if profile != self.profile:
            self.profile = profile
            self.fit_portrait(self.frame.winfo_width(), self.frame.winfo_height())

    def fit_portrait(self, width, height):
        if width < 400:
            return
        wrap = max(170, width - self.topic_select.winfo_reqwidth() - 64)
        if int(self.status_label.cget("wraplength")) != wrap:
            self.status_label.configure(wraplength=wrap)
        if self.illustrated:
            return
        profile = self.profile
        image = self.portraits.get((profile, 1))
        if image is None:
            try:
                image = tk.PhotoImage(master=self.frame, file=NEWS_PORTRAITS[profile])
            except (OSError, tk.TclError):
                self.portrait.grid_remove()
                self.feed_box.grid_configure(columnspan=2)
                return
            self.portraits[(profile, 1)] = image
        target = portrait_budget(width, 530, min(width * 29 // 100, 172))
        photo = resize_portrait(self.frame, self.portraits, (profile,), image, target, height - 128)
        self.portrait.configure(image=photo,
                                highlightbackground="#80536c" if profile == "personal" else self.colors["border"])
        self.portrait.grid(row=1, column=1, sticky="ne", padx=(14, 0))
        self.feed_box.grid_configure(columnspan=1)

    def home_briefing(self, parent):
        c = self.colors
        tile = tk.Frame(parent, bg=c["surface"], padx=12, pady=6, highlightthickness=1,
                        highlightbackground=c["border"])
        head = tk.Frame(tile, bg=c["surface"])
        head.pack(fill="x")
        tk.Label(head, text="News briefing", bg=c["surface"], fg=c["ink"],
                 font=(self.family, 10, "bold")).pack(side="left")
        link = self.all_news = tk.Button(head, text="All news ›", command=self.go_to_news, bg=c["surface"], fg=c["accent"],
                         activebackground=c["surface"], activeforeground=c["ink"], borderwidth=0, padx=4, pady=0,
                         highlightthickness=1, highlightbackground=c["surface"], highlightcolor=c["accent"],
                         font=(self.family, 9, "bold"), cursor="hand2", takefocus=True)
        link.pack(side="right")
        link.bind("<Return>", lambda _event: link.invoke())
        self.briefing_body = tk.Frame(tile, bg=c["surface"])
        self.briefing_body.pack(fill="x", pady=(3, 0))
        self.briefing_message = tk.Label(self.briefing_body, textvariable=self.home_status, bg=c["surface"],
                                         fg=c["muted"], font=(self.family, 9), anchor="w")
        self.briefing_message.pack(fill="x")
        return tile

    def start(self):
        def work():
            try:
                self.events.put(("cache", load_news(SOURCES)))
            except (OSError, RuntimeError, ValueError):
                pass

        Thread(target=work, name="Hub saved headlines", daemon=True).start()
        self.open()

    def refresh(self):
        if self.busy:
            return
        self.busy = True
        self.last_error = None
        self.last_attempt = monotonic()
        self.refresh_button.configure(state="disabled")
        self.update_status()

        def work():
            try:
                result = refresh_news(SOURCES)
            except Exception as error:
                self.events.put(("error", str(error)))
            else:
                self.events.put(("live", result))

        Thread(target=work, name="Hub publisher feeds", daemon=True).start()

    def open(self):
        now = monotonic()
        if not self.busy and (self.last_attempt is None or now - self.last_attempt >= REFRESH_SECONDS):
            self.refresh()
        if self.frame.winfo_ismapped() and now - self.last_age_update >= 60:
            self.last_age_update = now
            for widget, item in self.story_metadata:
                widget.configure(text=self.story_byline(item))

    def poll(self):
        while True:
            try:
                kind, value = self.events.get_nowait()
            except Empty:
                return
            if kind == "cache" and self.snapshot is not None:
                continue
            if kind in ("live", "error"):
                self.busy = False
                self.refresh_button.configure(state="normal")
            if kind == "error":
                self.last_error = "The news refresh could not finish."
            else:
                self.accept_snapshot(kind, value)
            self.update_status()

    def accept_snapshot(self, kind, snapshot):
        previous = self.snapshot
        if kind == "live" and previous and previous.items:
            existing = {item.url for item in previous.items}
            live = {item.url for item in snapshot.items if item.source not in snapshot.cached_sources}
            self.new_urls = (self.new_urls | (live - existing)) & live
        self.snapshot = snapshot
        if previous is None or previous.items != snapshot.items or previous.cached_sources != snapshot.cached_sources:
            self.feed_dirty = True
            self.show_feed()
        elif self.feed_dirty and self.frame.winfo_ismapped():
            self.show_feed()
        if previous is None or briefing(previous.items) != briefing(snapshot.items):
            self.render_briefing()

    def update_status(self):
        active = self.snapshot
        has_items = bool(active and active.items)
        label = "Feeds updated"
        color = "#9bdccf"
        if self.busy:
            label, color = "Updating feeds", self.colors["accent"]
        elif not has_items:
            label, color = "Feeds unavailable", self.colors["muted"]
        elif self.last_error or (active.cached_sources and all(item.source in active.cached_sources
                                                              for item in active.items)):
            label, color = "Saved edition", self.colors["accent"]
        elif active.failed_sources:
            label, color = "Partially updated", self.colors["accent"]
        self.feed_state.set(label)
        self.state_light.itemconfigure(self.state_dot, fill=color)

        pieces = []
        if self.last_error:
            pieces.append(self.last_error)
        if active and active.refreshed_at:
            local = active.refreshed_at.astimezone()
            pieces.append(f"Last synced {local:%b} {local.day}, {local:%I:%M %p}")
        if active and active.failed_sources:
            pieces.append(f"{len(active.failed_sources)} feed{'s' if len(active.failed_sources) != 1 else ''} unavailable")
        if self.new_urls and not self.busy:
            pieces.append(f"{len(self.new_urls)} new")
        self.status.set(" · ".join(pieces))
        self.home_status.set("" if has_items else "Checking publisher feeds…" if self.busy else
                             "News unavailable. Open All news to retry.")

    def filtered_items(self):
        if self.snapshot is None:
            return ()
        topic = self.filter.get()
        if topic == "Destiny 2":
            return tuple(item for item in self.snapshot.items if item.source_key == "destiny")
        if topic == "All topics":
            return self.snapshot.items
        return tuple(item for item in self.snapshot.items
                     if TOPICS.get(item.category) == topic)

    def render_feed(self, *, reset=False):
        if not self.frame.winfo_ismapped():
            self.feed_dirty = True
            return
        self.feed_dirty = False
        focus = self.frame.focus_get()
        focused_url = next((url for url, button in self.story_buttons.items() if button == focus), None)
        offset = self.feed.canvasy(0)
        anchor_url, anchor_top = None, 0
        if offset > 2 and not reset:
            viewport_top = self.feed.winfo_rooty()
            for url, card in self.story_cards.items():
                top = card.winfo_rooty() - viewport_top
                bottom = top + card.winfo_height()
                if bottom > 0 and (anchor_url is None or top < anchor_top):
                    anchor_url, anchor_top = url, top
        if self.pending_scroll is not None:
            self.frame.after_cancel(self.pending_scroll)
        for child in self.feed_content.winfo_children():
            child.destroy()
        self.story_cards.clear()
        self.story_buttons.clear()
        self.story_text.clear()
        self.story_metadata.clear()

        items = self.filtered_items()
        if not items:
            if self.snapshot and self.snapshot.items:
                text = "No headlines for this topic yet."
            elif self.busy:
                text = "Waiting for publisher feeds…"
            else:
                text = "No headlines available. Try Refresh news."
            self.feed_heading(self.feed_content, text)
        else:
            featured = briefing(items) if self.filter.get() == "All topics" else items[:1]
            featured = featured or items[:1]
            featured_urls = {item.url for item in featured}
            self.feed_heading(self.feed_content, "Top stories")
            lead = tk.Frame(self.feed_content, bg=self.colors["background"])
            lead.pack(fill="x", pady=(0, 10))
            lead.bindtags((self.scroll_tag, *lead.bindtags()))
            columns = min(self.feature_columns, len(featured))
            self.active_columns = columns
            for column in range(columns):
                lead.columnconfigure(column, uniform="top-stories", weight=1, minsize=1)
            for index, item in enumerate(featured):
                row, column = divmod(index, columns)
                card = self.make_story(lead, item, featured=True)
                card.grid(row=row, column=column, sticky="nsew", pady=(0, 6),
                          padx=(0, 7 if column < columns - 1 else 0))
            latest = [item for item in items if item.url not in featured_urls]
            if latest:
                self.feed_heading(self.feed_content, "Latest headlines")
                for index, item in enumerate(latest):
                    self.make_story(self.feed_content, item, alternate=index % 2).pack(fill="x", pady=(0, 5))

        self.fit_story_text(self.feed.winfo_width())

        def restore():
            self.pending_scroll = None
            self.update_scrollregion()
            _, _, _, height = self.feed.bbox(self.feed_window) or (0, 0, 0, 1)
            if reset or offset <= 2:
                self.feed.yview_moveto(0)
            elif card := self.story_cards.get(anchor_url):
                pixels = card.winfo_rooty() - self.feed_content.winfo_rooty() - anchor_top
                self.feed.yview_moveto(pixels / max(1, height))
            else:
                self.feed.yview_moveto(offset / max(1, height))
            if button := self.story_buttons.get(focused_url):
                button.focus_set()

        self.pending_scroll = self.frame.after_idle(restore)

    def feed_heading(self, parent, text):
        title = tk.Label(parent, text=text, bg=self.colors["background"], fg=self.colors["ink"],
                         font=(self.display, 13, "bold"), anchor="w")
        title.pack(fill="x", pady=(1, 7))
        title.bindtags((self.scroll_tag, *title.bindtags()))

    def make_story(self, parent, item, *, featured=False, alternate=False):
        c = self.colors
        bg = ("#21172d" if featured else "#1b1525" if alternate else c["surface"])
        accent = TOPIC_COLORS.get(item.category, c["accent"])
        card = tk.Frame(parent, bg=bg, padx=10, pady=7, highlightthickness=1,
                        highlightbackground="#604578" if featured else c["border"])
        bar = tk.Frame(card, bg=accent, height=2)
        if featured:
            bar.pack(fill="x", pady=(0, 7))
        category = "Destiny 2" if item.source_key == "destiny" else TOPICS.get(item.category, item.category)
        label = category + ("  ·  New" if item.url in self.new_urls else "")
        topic = tk.Label(card, text=label, bg=bg, fg=accent, font=(self.family, 9, "bold"), anchor="w")
        topic.pack(fill="x")
        title = tk.Button(card, text=item.title, command=lambda: self.open_article(item), bg=bg, fg=c["ink"],
                          activebackground=c["hover"], activeforeground=c["ink"], relief="flat", borderwidth=0,
                          highlightbackground=bg, highlightcolor=accent, highlightthickness=1, padx=1, pady=1,
                          font=(self.family, 12 if featured else 11, "bold"), anchor="w", justify="left",
                          cursor="hand2", takefocus=True)
        title.pack(fill="x", pady=(2, 1))
        title.bind("<Return>", lambda _event: title.invoke() or "break")
        title.bind("<FocusIn>", lambda _event: self.reveal_story(card))
        title.bind("<Enter>", lambda _event: title.configure(fg=accent))
        title.bind("<Leave>", lambda _event: title.configure(fg=c["ink"]))
        meta = tk.Label(card, text=self.story_byline(item), bg=bg, fg=c["muted"], font=(self.family, 9),
                        anchor="w", justify="left")
        meta.pack(fill="x")
        text_widgets = [title, meta]
        if item.summary and item.summary.casefold() != item.title.casefold():
            summary = tk.Label(card, text=item.summary, bg=bg, fg=c["muted"], font=(self.family, 9),
                               anchor="w", justify="left")
            summary.pack(fill="x", pady=(4, 0))
            text_widgets.append(summary)
        for widget in (card, bar, topic, *text_widgets):
            widget.bindtags((self.scroll_tag, *widget.bindtags()))
        self.story_cards[item.url] = card
        self.story_buttons[item.url] = title
        self.story_text.append((tuple(text_widgets), featured))
        self.story_metadata.append((meta, item))
        return card

    def story_byline(self, item):
        saved = self.snapshot and item.source in self.snapshot.cached_sources
        return f"{item.source}  ·  {story_age(item.published)}" + ("  ·  Saved" if saved else "")

    def fit_story_text(self, width):
        columns = self.active_columns
        feature_width = (width - (columns - 1) * 7) // columns - 25
        for widgets, featured in self.story_text:
            for widget in widgets:
                widget.configure(wraplength=max(115, feature_width if featured else width - 25))

    def reveal_story(self, card):
        region = self.feed.bbox(self.feed_window)
        if not region:
            return
        top = card.winfo_rooty() - self.feed_content.winfo_rooty()
        current = self.feed.canvasy(0)
        height = self.feed.winfo_height()
        if top < current:
            self.feed.yview_moveto(max(0, top - 24) / max(1, region[3]))
        elif top + min(card.winfo_height(), height) > current + height:
            self.feed.yview_moveto(max(0, top + min(card.winfo_height(), height) - height + 24) / max(1, region[3]))

    def render_briefing(self):
        c = self.colors
        for child in self.briefing_links:
            child.destroy()
        self.briefing_links.clear()
        items = briefing(self.snapshot.items)
        if not items:
            if not self.briefing_message.winfo_manager():
                self.briefing_message.pack(fill="x")
            return
        self.briefing_message.pack_forget()
        for item in items:
            short_title = item.title if len(item.title) <= 61 else item.title[:60].rstrip() + "…"
            title = f"{TOPICS[item.category]} · {short_title}"
            link = tk.Button(self.briefing_body, text=title, command=lambda item=item: self.open_article(item),
                             bg=c["surface"], fg=c["ink"], activebackground=c["background"],
                             activeforeground=c["accent"], relief="flat", anchor="w", borderwidth=0,
                             highlightbackground=c["surface"], highlightcolor=c["accent"], highlightthickness=1,
                             padx=4, pady=0, font=(self.family, 9), cursor="hand2", takefocus=True)
            link.pack(fill="x")
            link.bind("<Return>", lambda _event, link=link: link.invoke())
            self.briefing_links.append(link)

    def open_article(self, item):
        if not valid_article_url(item.url):
            self.status.set("The publisher did not provide a usable article link.")
            return
        try:
            os.startfile(item.url)
        except OSError:
            self.status.set("Could not open the article in your browser.")
