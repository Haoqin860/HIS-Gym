"""Run the historical report reader in a scoped Desk session."""

if __package__:
    from . import reports_marley_data as data
    from . import reports_marley_ui as ui
    from .lineage_marley_worker import launch
else:
    import reports_marley_data as data
    import reports_marley_ui as ui
    from lineage_marley_worker import launch


if __name__ == "__main__":
    launch(data, ui, trace_frames=False)
