"""Read-only Medication Request review on a disposable clone."""

if __package__:
    from . import prescriptions_marley_data as data
    from . import prescriptions_marley_ui as ui
    from .lineage_marley_worker import launch
else:
    import prescriptions_marley_data as data
    import prescriptions_marley_ui as ui
    from lineage_marley_worker import launch


if __name__ == "__main__":
    launch(data, ui, trace_frames=False)
