"""Prospectively registered new GUI orders for the demonstration comparison."""
from .marley_site import request

PROVENANCE_FILES = ("marley.py", "marley_site.py")
CASES = (
    request("p02-j", 213, 62, "test"),
    request("p03-k", 310, 17, "test"),
    request("p04-l", 412, 89, "test"),
    request("p05-m", 512, 43, "test"),
    request("p06-n", 702, 26, "test"),
)
VARIANTS = {case.name: case for case in CASES}
