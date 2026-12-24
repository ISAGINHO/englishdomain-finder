"""UI settings, read from EDF_UI_* environment variables (same pattern as config.py)."""
from __future__ import annotations

import os
from dataclasses import dataclass, fields


@dataclass
class UiSettings:
    poll_seconds: float = 1.0       # how often the live dashboard refreshes while a hunt runs
    feed_max: int = 80              # newest "What the Brain is doing" lines kept
    queue_max: int = 5000           # thread-safe event queue size (oldest dropped when full)
    llm_timeout: float = 20.0       # seconds for the AI "Test connection" and AI calls made by the UI
    fake_delay: float = 0.02        # FakeEngine pause per step (seconds)
    default_mode: str = "auto"      # smart | classic | auto (auto = Smart once the Smart modules are installed)

    def smart_by_default(self, modules_present: bool) -> bool:
        return self.default_mode.lower() == "smart" or (self.default_mode.lower() == "auto" and modules_present)

    @classmethod
    def from_env(cls) -> "UiSettings":
        s = cls()
        for f in fields(cls):
            raw = os.environ.get("EDF_UI_" + f.name.upper())
            if raw is None:
                continue
            try:
                setattr(s, f.name, type(getattr(s, f.name))(raw))
            except ValueError:
                pass                                   # bad value: keep the default
        return s
