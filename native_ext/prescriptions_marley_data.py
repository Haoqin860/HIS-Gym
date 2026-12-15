"""Read-only Medication Request review on a disposable clone."""

from functools import partial

if __package__:
    from . import lineage_marley_data as base
    from . import prescriptions_events as events
    from . import prescriptions_marley_seed as seed
else:
    import lineage_marley_data as base
    import prescriptions_events as events
    import prescriptions_marley_seed as seed

actor = events.actor
install = partial(base.install, events=events, seed=seed)
Oracle = partial(base.Oracle, events=events, seed=seed)
