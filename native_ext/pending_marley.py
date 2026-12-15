"""Isolated N02 laboratory profile."""

from . import pending_events as events
from .lineage_marley import Reader as Base

VERSION, BASIS, TASKS = events.VERSION, events.BASIS, events.TASKS
ROLE, START = events.ROLE, events.START


class Reader(Base):
    events = events
    family = "pending"
