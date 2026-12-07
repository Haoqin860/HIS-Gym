"""Same held-out requests at a prospectively fixed 1024 by 768 native window."""
from dataclasses import dataclass

from .marley_gallery import CASES as STANDARD
from .marley_site import ContactRequest, SiteAdapter
from .runner import dimensions


PROVENANCE_FILES = ("marley.py", "marley_site.py", "marley_gallery.py")


@dataclass(frozen=True)
class CompactRequest(ContactRequest):
    @property
    def case_id(self):
        return super().case_id + "-window-1024x768"

    def __call__(self, root, work):
        return CompactAdapter(self, root, work)


class CompactAdapter(SiteAdapter):
    def _call(self, operation, timeout=50, **data):
        if operation == "restore":
            data["compact_window"] = True
            self.viewport = None
        return super()._call(operation, timeout=timeout, **data)

    def observe(self):
        screen = super().observe()
        size = dimensions(screen)
        if size[0] != 1024 or not 500 <= size[1] <= 768 or self.viewport not in (None, size):
            raise RuntimeError("Marley compact screenshot dimensions differ")
        self.viewport = size
        return screen

    def score(self, answers):
        result = super().score(answers)
        result["provenance"].update(native_outer_window=[1024, 768], screenshot_size=self.viewport)
        return result


CASES = tuple(CompactRequest(c.name, c.source_key, c.mobile, c.split) for c in STANDARD)
VARIANTS = {c.name: c for c in CASES}
