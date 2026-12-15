"""Read-only Service Request review on a disposable clone."""

if __package__:
    from . import requisitions_marley_data as data
    from . import requisitions_marley_ui as ui
    from .lineage_marley_worker import launch
else:
    import requisitions_marley_data as data
    import requisitions_marley_ui as ui
    from lineage_marley_worker import launch


if __name__ == "__main__":
    launch(data, ui, trace_frames=False)
