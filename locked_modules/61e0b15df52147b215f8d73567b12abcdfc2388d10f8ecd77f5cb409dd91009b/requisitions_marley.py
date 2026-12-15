"""Original two-model request reviewer, scoped to its sealed synthetic order set."""

from . import requisitions_events as events
from .lineage_marley import Reader as Base

VERSION, BASIS, TASKS, ROLE, START = events.VERSION, events.BASIS, events.TASKS, events.ROLE, events.START


class Reader(Base):
    events = events
    family = "requisitions"
