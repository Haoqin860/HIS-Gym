"""N02 input and independent observer for the isolated read-only runner."""

from functools import partial

if __package__:
    from . import lineage_marley_data as base
    from . import pending_events as events
    from . import pending_marley_seed as seed
else:
    import lineage_marley_data as base
    import pending_events as events
    import pending_marley_seed as seed

actor = events.actor
install = partial(base.install, events=events, seed=seed)
Oracle = partial(base.Oracle, events=events, seed=seed)
