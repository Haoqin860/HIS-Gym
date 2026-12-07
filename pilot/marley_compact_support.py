"""Four P01 demonstrations at the compact native window."""
from .marley_compact import CompactRequest
from .marley_site import CASES as SOURCE


PROVENANCE_FILES = ("marley.py", "marley_site.py", "marley_gallery.py", "marley_compact.py")
CASES = tuple(CompactRequest(c.name, c.source_key, c.mobile, c.split) for c in SOURCE if c.split == "support")
VARIANTS = {c.name: c for c in CASES}
