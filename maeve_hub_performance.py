"""Live Home meters and the standalone Hub's Performance page."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Event, Thread
import tkinter as tk
from tkinter import ttk

from maeve_hub_gpu_metrics import GpuMetrics, read_gpu_metrics
from maeve_hub_gpu_processes import GpuProcessSampler
from maeve_hub_portraits import fit_portrait as resize_portrait, portrait_budget
from maeve_hub_system_metrics import SystemMetrics, SystemSampler


REFRESH_SECONDS = 2
GIB = 2**30
MIB = 2**20
METERS = (
    ("cpu", "CPU", "#c7a8fb"), ("gpu", "GPU", "#eca8d1"),
    ("ram", "RAM", "#9b8cf4"), ("disk", "Disk activity", "#bfa2e5"),
)
PERFORMANCE_ART = Path(__file__).resolve().parent / "assets/hub-art"
PERFORMANCE_PORTRAITS = {
    profile: PERFORMANCE_ART / f"{profile}-performance.png" for profile in ("professional", "personal")
}


def percent(value):
    return "—" if value is None else f"{value:.0f}%"


def process_percent(value):
    return "—" if value is None else f"{value:.1f}%"


def temperature(value):
    return "Unavailable" if value is None else f"{value:.0f} °C"


def capacity(used, total):
    return "Unavailable" if used is None or not total else f"{used / GIB:.1f} / {total / GIB:.1f} GiB"


def memory(value):
    if value is None:
        return "—"
    return f"{value / GIB:.1f} GiB" if value >= GIB else f"{value / MIB:.0f} MiB"


def transfer(value):
    if value is None:
        return "—"
    return f"{value / MIB:.1f} MiB/s" if value >= MIB else f"{value / 1024:.1f} KiB/s"


@dataclass(frozen=True)
class Sample:
    system: SystemMetrics | None
    gpus: tuple[GpuMetrics, ...]
    has_processes: bool
    captured_at: datetime
    process_gpu: dict[int, float] | None = None


class Monitor:
    def __init__(self):
        self.pending = Queue(maxsize=1)
        self.stop = Event()
        self.show_processes = Event()
        self.wake = Event()
        self.worker = Thread(target=self.run, name="Maeve Hub performance", daemon=True)
        self.worker.start()

    def set_processes(self, enabled):
        if enabled != self.show_processes.is_set():
            if enabled:
                self.show_processes.set()
            else:
                self.show_processes.clear()
            self.wake.set()

    def close(self):
        self.stop.set()
        self.wake.set()

    def run(self):
        sampler = None
        gpu_processes = None
        try:
            sampler = SystemSampler()
        except (OSError, RuntimeError):
            pass
        try:
            while not self.stop.is_set():
                show_processes = self.show_processes.is_set()
                try:
                    system = sampler.sample(include_processes=show_processes) if sampler else None
                except (OSError, RuntimeError, ValueError):
                    system = None
                try:
                    gpus = read_gpu_metrics()
                except (OSError, RuntimeError, ValueError):
                    gpus = ()
                process_gpu = None
                if show_processes:
                    try:
                        if gpu_processes is None:
                            gpu_processes = GpuProcessSampler()
                        process_gpu = gpu_processes.sample()
                    except (OSError, RuntimeError, ValueError):
                        pass
                elif gpu_processes:
                    gpu_processes.close()
                    gpu_processes = None
                item = Sample(system, gpus, show_processes, datetime.now(), process_gpu)
                try:
                    self.pending.put_nowait(item)
                except Full:
                    try:
                        self.pending.get_nowait()
                    except Empty:
                        pass
                    self.pending.put_nowait(item)
                self.wake.wait(REFRESH_SECONDS)
                self.wake.clear()
        finally:
            if sampler:
                sampler.close()
            if gpu_processes:
                gpu_processes.close()


class HomeMeters:
    def __init__(self, parent, *, palette, family):
        self.frame = tk.Frame(parent, bg=palette["background"])
        self.meters = {}
        self.values = {}
        for column, (key, label, color) in enumerate(METERS):
            self.frame.columnconfigure(column, weight=1, uniform="meters")
            tile = tk.Frame(self.frame, bg=palette["surface"], highlightbackground=palette["border"],
                            highlightthickness=1, padx=10, pady=5)
            tile.grid(row=0, column=column, sticky="nsew", padx=(0, 8 if column < 3 else 0))
            name = tk.Label(tile, text=label, bg=palette["surface"], fg=palette["muted"], font=(family, 9))
            name.pack(anchor="w")
            value = tk.Label(tile, text="—", bg=palette["surface"], fg=palette["ink"], font=(family, 14, "bold"))
            value.pack(anchor="w")
            bar = tk.Canvas(tile, height=3, bg=palette["border"], highlightthickness=0, borderwidth=0,
                            takefocus=False)
            bar.pack(fill="x", pady=(3, 1))
            fill = bar.create_rectangle(0, 0, 0, 3, fill=color, width=0)
            self.meters[key] = value, bar, fill
            self.values[key] = None
            bar.bind("<Configure>", lambda _event, key=key: self.draw(key))

    def draw(self, key):
        _, bar, fill = self.meters[key]
        value = self.values[key]
        bar.coords(fill, 0, 0, bar.winfo_width() * min(100, max(0, value or 0)) / 100, 3)

    def render(self, sample):
        system = sample.system
        gpu = sample.gpus[0] if sample.gpus else None
        ram = None
        if system and system.ram_bytes_used is not None and system.ram_bytes_total:
            ram = 100 * system.ram_bytes_used / system.ram_bytes_total
        self.values.update(cpu=system.cpu_percent if system else None, ram=ram,
                           gpu=gpu.usage_percent if gpu else None, disk=system.disk_percent if system else None)
        for key, value in self.values.items():
            self.meters[key][0].configure(text=percent(value))
            self.draw(key)


class PerformancePage:
    def __init__(self, parent, *, palette, family, display):
        self.colors = palette
        self.family = family
        self.display = display
        self.frame = tk.Frame(parent, bg=palette["background"])
        self.cpu_temp = tk.StringVar(master=self.frame, value="Unavailable")
        self.gpu_temp = tk.StringVar(master=self.frame, value="—")
        self.vram = tk.StringVar(master=self.frame, value="—")
        self.ram = tk.StringVar(master=self.frame, value="—")
        self.gpu_name = tk.StringVar(master=self.frame, value="GPU")
        self.drive = tk.StringVar(master=self.frame)
        self.disk_io = tk.StringVar(master=self.frame)
        self.status = tk.StringVar(master=self.frame, value="Collecting readings…")
        self.latest = None
        self.sort_by = "cpu"
        self.profile = "professional"
        self.portraits = {}
        self.illustrated = False
        self.build()

    def build(self):
        c = self.colors
        self.frame.columnconfigure(0, weight=1)
        self.frame.rowconfigure(1, weight=1)
        masthead = tk.Frame(self.frame, bg=c["background"])
        masthead.grid(row=0, column=0, sticky="nsew")
        header = tk.Frame(masthead, bg=c["background"])
        header.pack(fill="x", pady=(0, 5))
        tk.Label(header, text="Performance", bg=c["background"], fg=c["ink"],
                 font=(self.display, 26)).pack(side="left")
        tk.Label(header, textvariable=self.status, bg=c["background"], fg=c["muted"],
                 font=(self.family, 9)).pack(side="right")
        device_line = tk.Frame(masthead, bg=c["background"])
        device_line.pack(fill="x")
        tk.Label(device_line, textvariable=self.gpu_name, bg=c["background"], fg=c["muted"],
                 font=(self.family, 9)).pack(side="left")
        tk.Label(device_line, textvariable=self.drive, bg=c["background"], fg=c["muted"],
                 font=(self.family, 9)).pack(side="right")
        self.disk_rates = tk.Label(masthead, textvariable=self.disk_io, bg=c["background"], fg=c["muted"],
                                   font=(self.family, 9))
        self.disk_rates.pack(anchor="w", pady=(2, 8))

        self.portrait = tk.Label(self.frame, bg=c["surface"], borderwidth=0, padx=0, pady=0,
                                 highlightthickness=1, highlightbackground=c["border"])
        self.readings = tk.Frame(self.frame, bg=c["background"])
        self.readings.grid(row=1, column=0, columnspan=2, sticky="nsew")
        tiles = tk.Frame(self.readings, bg=c["background"])
        tiles.pack(fill="x", pady=(0, 9))
        for column, (title, content) in enumerate((("CPU temperature", self.cpu_temp),
                                                  ("GPU temperature", self.gpu_temp),
                                                  ("Dedicated VRAM", self.vram),
                                                  ("Memory in use", self.ram))):
            tiles.columnconfigure(column, weight=1, uniform="sensors")
            tile = tk.Frame(tiles, bg=c["surface"], highlightbackground=c["border"],
                            highlightthickness=1, padx=9, pady=6)
            tile.grid(row=0, column=column, sticky="nsew", padx=(0, 6 if column < 3 else 0))
            tk.Label(tile, text=title, bg=c["surface"], fg=c["muted"], font=(self.family, 9)).pack(anchor="w")
            tk.Label(tile, textvariable=content, bg=c["surface"], fg=c["ink"],
                     font=(self.family, 12, "bold")).pack(anchor="w")
        tk.Label(self.readings, text="Top processes", bg=c["background"], fg=c["ink"],
                 font=(self.family, 11, "bold")).pack(anchor="w", pady=(1, 5))
        table = tk.Frame(self.readings, bg=c["surface"], highlightbackground=c["border"], highlightthickness=1)
        table.pack(fill="both", expand=True)
        style = ttk.Style(table)
        style.configure("HubPerformance.Treeview", background=c["surface"], fieldbackground=c["surface"],
                        foreground=c["ink"], rowheight=25, font=(self.family, 10))
        style.map("HubPerformance.Treeview", background=[("selected", c["accent"])],
                  foreground=[("selected", c["button_ink"])])
        style.configure("HubPerformance.Treeview.Heading", background=c["background"], foreground=c["muted"],
                        font=(self.family, 9, "bold"))
        self.table = ttk.Treeview(table, columns=("process", "pid", "cpu", "gpu", "ram", "io"),
                                  show="headings", style="HubPerformance.Treeview", height=4)
        for column, label, width in (("process", "Process", 170), ("pid", "PID", 59), ("cpu", "CPU", 67),
                                      ("gpu", "GPU", 67), ("ram", "RAM", 84), ("io", "I/O", 88)):
            command = (lambda key=column: self.change_sort(key)) if column not in ("process", "pid") else ""
            self.table.heading(column, text=label, anchor="w", command=command)
            self.table.column(column, width=width, minwidth=48, stretch=column == "process")
        scrollbar = ttk.Scrollbar(table, orient="vertical", command=self.table.yview)
        self.table.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.table.pack(side="left", fill="both", expand=True)
        self.footnote = tk.Label(self.readings, text="Click a resource column to sort.",
                                bg=c["background"], fg=c["muted"], font=(self.family, 9),
                                justify="left", wraplength=575)
        self.footnote.pack(anchor="w", pady=(6, 0))
        self.frame.bind("<Configure>", lambda event: self.fit_portrait(event.width, event.height))

    def set_profile(self, profile):
        if profile not in PERFORMANCE_PORTRAITS:
            raise ValueError(f"Unknown Performance profile: {profile}")
        if profile != self.profile:
            self.profile = profile
            self.fit_portrait(self.frame.winfo_width(), self.frame.winfo_height())

    def fit_portrait(self, width, height):
        if self.illustrated or width < 400:
            return
        profile = self.profile
        image = self.portraits.get((profile, 1))
        if image is None:
            try:
                image = tk.PhotoImage(master=self.frame, file=PERFORMANCE_PORTRAITS[profile])
            except (OSError, tk.TclError):
                self.portrait.grid_remove()
                self.readings.grid_configure(columnspan=2)
                return
            self.portraits[(profile, 1)] = image
        wide = width >= 900
        target = portrait_budget(width, 570, 120) if wide else 120
        photo = resize_portrait(self.frame, self.portraits, (profile,), image, target, height - 18 if wide else 92)
        self.portrait.configure(image=photo,
                                highlightbackground="#80536c" if profile == "personal" else self.colors["border"])
        self.portrait.grid(row=0, column=1, rowspan=2 if wide else 1, sticky="ne",
                           padx=(14, 0), pady=(0, 8))
        self.readings.grid_configure(columnspan=1 if wide else 2)

    def change_sort(self, key):
        self.sort_by = key
        self.render_processes()

    def render(self, sample):
        self.latest = sample
        system = sample.system
        gpu = sample.gpus[0] if sample.gpus else None
        self.cpu_temp.set(temperature(getattr(system, "cpu_temperature_c", None)))
        self.gpu_temp.set(temperature(gpu.temperature_c if gpu else None))
        self.gpu_name.set(gpu.name if gpu else "GPU sensor unavailable")
        self.vram.set(capacity(gpu.vram_used_bytes, gpu.vram_total_bytes) if gpu else "Unavailable")
        self.ram.set(capacity(system.ram_bytes_used, system.ram_bytes_total) if system else "Unavailable")
        total = getattr(system, "disk_bytes_total", None)
        if total:
            self.drive.set("System drive " + capacity(system.disk_bytes_used, total))
        else:
            self.drive.set("")
        read = system.disk_read_bytes_per_sec if system else None
        write = system.disk_write_bytes_per_sec if system else None
        self.disk_io.set(f"Disk read {transfer(read)}  ·  Write {transfer(write)}")
        self.status.set("Sampled " + sample.captured_at.strftime("%I:%M:%S %p").lstrip("0"))
        self.render_processes()

    def render_processes(self):
        for column, title in (("cpu", "CPU"), ("gpu", "GPU"), ("ram", "RAM"), ("io", "I/O")):
            self.table.heading(column, text=title + (" ↓" if column == self.sort_by else ""))
        sample = self.latest
        gpu_usage = sample.process_gpu if sample else None
        rows = ()
        note = "GPU shows the busiest engine. I/O includes process reads and writes."

        field = {"cpu": "cpu_percent", "ram": "ram_bytes", "io": "io_bytes_per_sec"}.get(self.sort_by)

        def measure(process):
            if self.sort_by == "gpu":
                return gpu_usage.get(process.pid, 0) if gpu_usage is not None else None
            return getattr(process, field)

        if not sample or not sample.has_processes:
            note = "Collecting process readings…"
        elif not sample.system or not sample.system.processes_available:
            note = "Windows process readings are unavailable."
        else:
            rows = sorted((item for item in sample.system.processes if measure(item) is not None),
                          key=measure, reverse=True)[:20]
            if gpu_usage is None:
                note = "Per-process GPU readings are unavailable. I/O includes process reads and writes."
        self.footnote.configure(text=note)
        previous = set(self.table.get_children())
        order = []
        for row in rows:
            key = str(row.pid)
            gpu = gpu_usage.get(row.pid, 0) if gpu_usage is not None else None
            values = (row.name, row.pid, process_percent(row.cpu_percent), process_percent(gpu), memory(row.ram_bytes),
                      transfer(row.io_bytes_per_sec))
            if key in previous:
                self.table.item(key, values=values)
            else:
                self.table.insert("", "end", iid=key, values=values)
            order.append(key)
        self.table.delete(*(previous - set(order)))
        self.table.set_children("", *order)
