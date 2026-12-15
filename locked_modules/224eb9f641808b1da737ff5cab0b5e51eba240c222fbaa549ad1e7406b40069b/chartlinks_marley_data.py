"""Read-only admission lineage review on a disposable clone."""

from functools import partial

if __package__:
    from . import chartlinks_events as events
    from . import chartlinks_marley_seed as seed
    from . import lineage_marley_data as base
else:
    import chartlinks_events as events
    import chartlinks_marley_seed as seed
    import lineage_marley_data as base

actor = events.actor
install = partial(base.install, events=events, seed=seed)
Oracle = partial(base.Oracle, events=events, seed=seed)
