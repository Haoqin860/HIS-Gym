"""Isolated report link laboratory profile."""

from . import reports_events as events
from .lineage_marley import Reader as Base

VERSION, BASIS, TASKS = events.VERSION, events.BASIS, events.TASKS
ROLE, START = events.ROLE, events.START


class Reader(Base):
    events = events
    family = "reports"

    def reset(self):
        if self.case.fixture_sha256 != events.COLD or self.case.hospital != events.site(self.profile):
            raise ValueError("report_cold")
        super().reset()
