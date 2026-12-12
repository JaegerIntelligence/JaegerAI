"""Process-local feature defaults and explicit experiment overrides."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from enum import Enum
import json
import os
from pathlib import Path
from time import perf_counter


class Experiment(Enum):
    STARTUP_TIMING = "startup-timing"
    LIVING_ROOM = "living-room"
    ARCHIVES_LIBRARY = "archives-library"
    HUB_SCENES = "hub-scenes"
    DEVELOPMENT_STUDIO = "development-studio"
    MODEL_MANAGER = "model-manager"
    MINI_MAEVE = "mini-maeve"


DEFAULT_FEATURES = frozenset({
    Experiment.MINI_MAEVE, Experiment.LIVING_ROOM, Experiment.HUB_SCENES, Experiment.ARCHIVES_LIBRARY,
})


def enabled(experiment: Experiment) -> bool:
    requested = os.environ.get("MAEVE_EXPERIMENTS")
    if requested is None:
        return experiment in DEFAULT_FEATURES
    return any(value.strip() == experiment.value for value in requested.split(","))


def record_startup_when_idle(window, app_root: Path, surface: str, started_at: float) -> None:
    """Record the elapsed time from UI entry to Tk's first idle callback."""
    if not enabled(Experiment.STARTUP_TIMING):
        return

    def record():
        elapsed_ms = round((perf_counter() - started_at) * 1000, 2)
        directory = app_root / "data"
        report = directory / f"startup-timing-{surface}-{os.getpid()}.json"
        try:
            directory.mkdir(parents=True, exist_ok=True)
            report.write_text(
                json.dumps({"surface": surface, "first_idle_ms": elapsed_ms}) + "\n",
                encoding="utf-8",
            )
        except OSError:
            # Optional diagnostics must not interrupt an otherwise usable launch.
            return

    window.after_idle(record)
