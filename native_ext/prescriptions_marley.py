"""Original single-model prescription reviewer, scoped to its sealed synthetic order set."""

from . import prescriptions_events as events
from .lineage_marley import Reader as Base

VERSION, BASIS, TASKS, ROLE, START = events.VERSION, events.BASIS, events.TASKS, events.ROLE, events.START


class Reader(Base):
    events = events
    family = "prescriptions"
