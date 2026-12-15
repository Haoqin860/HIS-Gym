"""Read-only admission lineage review on a disposable clone."""

if __package__:
    from . import chartlinks_marley_data as data
    from . import chartlinks_marley_ui as ui
    from .lineage_marley_worker import launch
else:
    import chartlinks_marley_data as data
    import chartlinks_marley_ui as ui
    from lineage_marley_worker import launch


if __name__ == "__main__":
    launch(data, ui, trace_frames=False)
