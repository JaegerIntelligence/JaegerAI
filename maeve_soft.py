"""Neon line-art widgets for Maeve's window: angled-corner panels and buttons with a soft pink glow."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import tkinter as tk
from tkinter import font as tkfont

FRAME_MS = 16
FADE_STEPS = 7


def _rgb(widget, color):
    r, g, b = widget.winfo_rgb(color)
    return r // 257, g // 257, b // 257


def mix(widget, color, other, amount):
    """Blend two Tk colors; amount 0 gives color, 1 gives other."""
    a, b = _rgb(widget, color), _rgb(widget, other)
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * amount) for x, y in zip(a, b))


def frame_points(x1, y1, x2, y2, cut):
    """An octagon with angled (chamfered) corners, like a sci-fi panel."""
    c = max(0, min(cut, (x2 - x1) / 3, (y2 - y1) / 3))
    return (x1 + c, y1, x2 - c, y1, x2, y1 + c, x2, y2 - c, x2 - c, y2, x1 + c, y2, x1, y2 - c, x1, y1 + c)


def glow_line(canvas, points, color, background, *, width=1, strength=1.0, closed=False, tags=()):
    """Draw a line with a soft glow: wide dim strokes under a thin bright one."""
    if closed:
        points = (*points, points[0], points[1])
    for stroke, amount in ((7, 0.10), (4, 0.22), (2, 0.5)):
        canvas.create_line(points, fill=mix(canvas, background, color, amount * strength), width=stroke + width - 1,
                           capstyle="round", joinstyle="round", tags=("glow", *tags))
    canvas.create_line(points, fill=color, width=width, capstyle="round", joinstyle="round", tags=("line", *tags))


def bat_heart(canvas, cx, cy, size, color, background):
    """Maeve's emblem: a heart with bat wings, in glowing line art."""
    s = size

    def at(*pairs):
        return tuple(v for x, y in zip(pairs[::2], pairs[1::2]) for v in (cx + x * s, cy + y * s))

    heart = at(0, 0.62, -0.42, 0.12, -0.5, -0.18, -0.34, -0.42, -0.1, -0.4, 0, -0.2,
               0.1, -0.4, 0.34, -0.42, 0.5, -0.18, 0.42, 0.12, 0, 0.62)
    inner = at(0, 0.36, -0.2, 0.06, -0.24, -0.12, -0.12, -0.2, 0, -0.04, 0.12, -0.2, 0.24, -0.12, 0.2, 0.06, 0, 0.36)
    left = at(-0.46, -0.16, -0.8, -0.44, -1.32, -0.3, -1.14, -0.06, -1.0, 0.08, -0.86, -0.02,
              -0.74, 0.16, -0.6, 0.06, -0.42, 0.14)
    right = tuple(v if i % 2 else 2 * cx - v for i, v in enumerate(left))
    for points in (left, right):
        glow_line(canvas, points, color, background, width=2)
    canvas.create_polygon(heart, fill=mix(canvas, background, color, 0.12), outline="", smooth=True)
    glow_line(canvas, heart, color, background, width=2)
    glow_line(canvas, inner, color, background, width=1, strength=0.8)


class Fader:
    """Animate a set of colors from where they are to a target, a few frames at a time."""

    def __init__(self, widget, apply):
        self.widget = widget
        self.apply = apply
        self.job = None
        self.current = None

    def to(self, target, *, instant=False):
        if self.job is not None:
            self.widget.after_cancel(self.job)
            self.job = None
        start = self.current or target
        if instant or start == target or len(start) != len(target):
            self.current = target
            self.apply(*target)
            return
        step = 0

        def frame():
            nonlocal step
            step += 1
            amount = step / FADE_STEPS
            amount = 1 - (1 - amount) ** 2  # ease out
            try:
                colors = tuple(mix(self.widget, a, b, amount) for a, b in zip(start, target))
            except tk.TclError:
                return
            self.current = colors if step < FADE_STEPS else target
            self.apply(*self.current)
            self.job = self.widget.after(FRAME_MS, frame) if step < FADE_STEPS else None

        frame()


class SoftButton(tk.Canvas):
    """An angled-corner button with a pink glow on hover. Behaves like tk.Button (configure, cget, invoke)."""

    def __init__(self, parent, *, text="", command=None, bg, fg, accent, disabled_fg, font, padx=16, pady=7,
                 radius=10, primary=False, width=None, anchor="center", image=None):
        self.parent_bg = parent.cget("bg")
        super().__init__(parent, bg=self.parent_bg, highlightthickness=0, borderwidth=0, takefocus=True,
                         cursor="hand2")
        self.font = tkfont.Font(root=parent, font=font)
        self.text_value, self.command, self.state = text, command, "normal"
        self.image = image  # optional small tk.PhotoImage drawn left of the text (feature icons)
        self.menu = None
        self.fg, self.disabled_fg, self.accent, self.primary = fg, disabled_fg, accent, primary
        self.padx, self.pady, self.cut, self.fixed_width, self.anchor = padx + 3, pady + 2, max(5, radius // 2), width, anchor
        self.hovered = self.pressed = self.focused = False
        self.set_base(bg)
        self.items = None
        self.fader = Fader(self, self.paint)
        self.size_to_text()
        self.bind("<Configure>", lambda _e: self.draw())
        self.bind("<Enter>", lambda _e: self.hover(True))
        self.bind("<Leave>", lambda _e: self.hover(False))
        self.bind("<ButtonPress-1>", self.press)
        self.bind("<ButtonRelease-1>", self.release)
        self.bind("<FocusIn>", lambda _e: self.set_focus(True))
        self.bind("<FocusOut>", lambda _e: self.set_focus(False))
        self.bind("<Return>", lambda _e: self.invoke())
        self.bind("<space>", lambda _e: self.invoke())

    # ----- colors -----
    def set_base(self, bg):
        self.base = bg
        outer = self.parent_bg
        if self.primary:
            self.hover_fill = mix(self, bg, "#ffffff", 0.18)
            self.edge = mix(self, bg, "#ffffff", 0.35)
            self.glow_on, self.glow_off = mix(self, outer, bg, 0.55), mix(self, outer, bg, 0.18)
        else:
            self.hover_fill = mix(self, bg, self.accent, 0.16)
            self.edge = mix(self, bg, self.accent, 0.45)
            self.glow_on, self.glow_off = mix(self, outer, self.accent, 0.4), outer
        self.press_fill = mix(self, bg, "#000000", 0.15)
        self.line_on = mix(self, bg, self.accent, 0.95) if not self.primary else mix(self, bg, "#ffffff", 0.6)

    def target(self):
        """(fill, outline, glow)."""
        if self.state == "disabled":
            dim = mix(self, self.base, self.parent_bg, 0.5)
            return dim, mix(self, self.edge, self.parent_bg, 0.6), self.parent_bg
        if self.pressed:
            return self.press_fill, self.line_on, self.glow_on
        if self.hovered:
            return self.hover_fill, self.line_on, self.glow_on
        if self.focused:
            return self.base, self.line_on, self.glow_off
        return self.base, self.edge, self.glow_off

    def paint(self, fill, outline, glow):
        if self.items:
            shape, line, halo = self.items
            self.itemconfigure(shape, fill=fill)
            self.itemconfigure(line, fill=outline)
            self.itemconfigure(halo, fill=glow)

    def refresh(self, instant=False):
        self.fader.to(self.target(), instant=instant)
        if self.label is not None:
            self.itemconfigure(self.label, fill=self.disabled_fg if self.state == "disabled" else self.fg)

    label = None

    # ----- geometry -----
    def size_to_text(self):
        width = self.font.measure(self.text_value) + 2 * self.padx + self.image_room()
        if self.fixed_width:
            width = max(width, self.font.measure("0") * self.fixed_width + 2 * self.padx)
        height = max(self.font.metrics("linespace"), self.image.height() if self.image else 0) + 2 * self.pady
        super().configure(width=width, height=height)

    def draw(self):
        self.delete("all")
        width, height = max(self.winfo_width(), 6), max(self.winfo_height(), 6)
        fill, outline, glow = self.fader.current or self.target()
        points = frame_points(2, 2, width - 2, height - 2, self.cut)
        closed = (*points, points[0], points[1])
        halo = self.create_line(closed, fill=glow, width=4, joinstyle="miter")
        shape = self.create_polygon(points, fill=fill, outline="")
        line = self.create_line(closed, fill=outline, width=1, joinstyle="miter")
        self.items = (shape, line, halo)
        x = width / 2 if self.anchor == "center" else self.padx
        if self.image is not None:
            room = self.image_room()
            left = (width - self.font.measure(self.text_value) - room) / 2 if self.anchor == "center" else self.padx
            self.create_image(left, height / 2, image=self.image, anchor="w")
            x = x + room / 2 if self.anchor == "center" else self.padx + room
        self.label = self.create_text(x, height / 2, text=self.text_value, font=self.font,
                                      anchor="center" if self.anchor == "center" else "w",
                                      fill=self.disabled_fg if self.state == "disabled" else self.fg)

    def image_room(self):
        if self.image is None:
            return 0
        return self.image.width() + (6 if self.text_value else 0)

    # ----- behavior -----
    def hover(self, inside):
        self.hovered = inside
        if not inside:
            self.pressed = False
        self.refresh()

    def set_focus(self, focused):
        self.focused = focused
        self.refresh()

    def press(self, _event):
        if self.state != "disabled":
            self.pressed = True
            self.refresh(instant=True)
            self.focus_set()

    def release(self, event):
        was_pressed, self.pressed = self.pressed, False
        inside = 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height()
        self.refresh()
        if was_pressed and inside:
            self.invoke()

    def invoke(self):
        if self.state == "disabled":
            return None
        if self.command is not None:
            return self.command()
        if self.menu is not None:
            self.menu.tk_popup(self.winfo_rootx(), self.winfo_rooty() + self.winfo_height() + 2)
            self.menu.grab_release()
        return None

    def configure(self, cnf=None, **options):
        if cnf:
            options.update(cnf)
        redraw = False
        if "text" in options:
            self.text_value = options.pop("text")
            self.size_to_text()
            redraw = True
        if "command" in options:
            self.command = options.pop("command")
        if "image" in options:
            self.image = options.pop("image") or None
            self.size_to_text()
            redraw = True
        if "menu" in options:
            self.menu = options.pop("menu")
        if "state" in options:
            self.state = str(options.pop("state"))
            super().configure(cursor="arrow" if self.state == "disabled" else "hand2")
        if "bg" in options or "background" in options:
            self.set_base(options.pop("bg", None) or options.pop("background"))
        if "fg" in options or "foreground" in options:
            self.fg = options.pop("fg", None) or options.pop("foreground")
        if "highlightcolor" in options:
            self.accent = options.pop("highlightcolor")
            self.set_base(self.base)
        for ignored in ("highlightbackground", "activebackground", "activeforeground", "disabledforeground",
                        "relief", "padx", "pady", "font"):
            options.pop(ignored, None)
        if options:
            super().configure(**options)
        if redraw:
            self.draw()
        self.refresh(instant=True)

    config = configure

    def cget(self, key):
        if key == "state":
            return self.state
        if key == "text":
            return self.text_value
        if key in ("bg", "background"):
            return self.base
        return super().cget(key)

    def __setitem__(self, key, value):
        self.configure(**{key: value})

    def __getitem__(self, key):
        return self.cget(key)


class RoundedBox(tk.Canvas):
    """A neon line-art panel with angled corners. Put children in .inner, which sits inside the frame."""

    def __init__(self, parent, *, fill, border, radius=16, inset=6, fit_height=False, accent=None,
                 brackets=True, double=False, **options):
        super().__init__(parent, bg=parent.cget("bg"), highlightthickness=0, borderwidth=0, **options)
        self.fill, self.border_color, self.cut, self.inset = fill, border, max(6, radius // 2 + 2), inset
        self.accent = accent or border
        self.brackets, self.double = brackets, double
        self.inner = tk.Frame(self, bg=fill, borderwidth=0, highlightthickness=0)
        self.inner.place(x=inset, y=inset, relwidth=1, relheight=1, width=-2 * inset, height=-2 * inset)
        self.fader = Fader(self, lambda *_colors: self.draw())
        self.fader.current = (fill, border)
        self.bind("<Configure>", lambda _e: self.draw())
        if fit_height:
            self.inner.bind("<Configure>", self.fit, add=True)
            self.after_idle(self.fit)

    def fit(self, _event=None):
        wanted = max(1, sum(child.winfo_reqheight() + self._pady(child) for child in self.inner.pack_slaves()))
        if int(self.cget("height")) != wanted + 2 * self.inset:
            super().configure(height=wanted + 2 * self.inset)

    @staticmethod
    def _pady(child):
        pady = child.pack_info().get("pady", 0)
        if isinstance(pady, (tuple, list)):
            return sum(int(value) for value in pady)
        return 2 * int(pady)

    def draw(self):
        self.delete("all")
        width, height = self.winfo_width(), self.winfo_height()
        if width < 12 or height < 12:
            return
        fill, border = self.fader.current
        outer = self.cget("bg")
        points = frame_points(3, 3, width - 3, height - 3, self.cut)
        self.create_polygon(points, fill=fill, outline="")
        glow_line(self, points, border, outer, closed=True, strength=0.7)
        if self.double and self.inset >= 9:
            inner = frame_points(7, 7, width - 7, height - 7, max(3, self.cut - 4))
            self.create_line((*inner, inner[0], inner[1]), fill=mix(self, fill, border, 0.35), width=1)
        if self.brackets:
            arm, c = min(46, width // 4, height // 4), self.cut
            bright = mix(self, border, "#ffffff", 0.25) if border != self.border_color else self.accent
            for (x, y, dx, dy) in ((3, 3, 1, 1), (width - 3, 3, -1, 1), (3, height - 3, 1, -1),
                                   (width - 3, height - 3, -1, -1)):
                glow_line(self, (x, y + dy * (c + arm), x, y + dy * c, x + dx * c, y, x + dx * (c + arm), y),
                          bright, outer, width=2)

    def set_colors(self, fill=None, border=None, *, outer=None, animate=False, accent=None):
        if outer is not None:
            super().configure(bg=outer)
        self.fill = fill or self.fill
        self.border_color = border or self.border_color
        self.accent = accent or self.accent
        self.inner.configure(bg=self.fill)
        self.fader.to((self.fill, self.border_color), instant=not animate)

    def glow(self, color):
        """Fade the frame to color (or back to the normal border with None)."""
        self.fader.to((self.fill, color or self.border_color))


class Emblem(tk.Canvas):
    """The glowing bat-heart emblem with circuit lines running out to each side."""

    def __init__(self, parent, *, color, height=56):
        super().__init__(parent, bg=parent.cget("bg"), height=height, highlightthickness=0, borderwidth=0)
        self.color = color
        self.bind("<Configure>", lambda _e: self.draw())

    def draw(self):
        self.delete("all")
        width, height = self.winfo_width(), self.winfo_height()
        size = min(height * 0.5, max(0, width - 8) / 2.4)
        if size < 12:
            return
        bg, cx, cy = self.cget("bg"), width / 2, height / 2
        reach = min(width / 2 - 8, size * 6.5)
        for side in (-1, 1) if reach > size * 2.2 else ():  # narrow header: the heart alone
            start = cx + side * size * 1.5
            glow_line(self, (start, cy - 2, cx + side * reach * 0.55, cy - 2, cx + side * reach * 0.62, cy + 5,
                             cx + side * reach, cy + 5), self.color, bg, strength=0.7)
            glow_line(self, (start, cy + 4, cx + side * reach * 0.4, cy + 4), self.color, bg, strength=0.45)
        bat_heart(self, cx, cy + 1, size, self.color, bg)

    def set_color(self, color, background=None):
        self.color = color
        if background:
            super().configure(bg=background)
        self.draw()
