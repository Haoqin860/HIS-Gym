"""Lab order worker, including the delivered frames for N02."""

if __package__:
    from . import pending_marley_data as data
    from . import pending_marley_ui as ui
    from .lineage_marley_worker import launch
else:
    import pending_marley_data as data
    import pending_marley_ui as ui
    from lineage_marley_worker import launch


if __name__ == "__main__":
    launch(data, ui, trace_frames=True)
