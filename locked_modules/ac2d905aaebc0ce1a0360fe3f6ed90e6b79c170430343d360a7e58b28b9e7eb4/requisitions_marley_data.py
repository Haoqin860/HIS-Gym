"""Read-only Service Request review on a disposable clone."""

from functools import partial

if __package__:
    from . import lineage_marley_data as base
    from . import requisitions_events as events
    from . import requisitions_marley_seed as seed
else:
    import lineage_marley_data as base
    import requisitions_events as events
    import requisitions_marley_seed as seed

actor = events.actor
install = partial(base.install, events=events, seed=seed)
Oracle = partial(base.Oracle, events=events, seed=seed)
