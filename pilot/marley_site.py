"""New synthetic contact requests on the original, unmodified Marley cold restores."""

from dataclasses import dataclass
import hashlib
import json

from . import marley

PROVENANCE_FILES = ("marley.py",)
PROTOCOL = "native-contact-site-transfer-v2-cjk"


@dataclass(frozen=True)
class ContactRequest:
    name: str
    source_key: str
    mobile: str
    split: str

    roles = marley.Adapter.roles

    @property
    def case_id(self):
        return f"gui/{PROTOCOL}/{self.name}"

    @property
    def request_sha256(self):
        order = [PROTOCOL, self.name, self.source_key, self.split, self.mobile]
        return hashlib.sha256(json.dumps(order, separators=(",", ":")).encode()).hexdigest()

    def __call__(self, root, work):
        return SiteAdapter(self, root, work)


class SiteAdapter(marley.Adapter):
    def __init__(self, request, root, work):
        self.request = request
        self.case_key = request.source_key
        self.case_id = request.case_id
        super().__init__(root, work)

    def _call(self, operation, timeout=50, **data):
        if operation == "restore":
            # The parent has already checked the entire original card, including
            # the target and original requested value, against its sealed hash.
            if (data["case_key"] != self.case_key or data["target"] != self.target
                    or data["expected"] != self.expected
                    or self.request.mobile in (self.expected, marley.WRONG_MOBILE)):
                raise ValueError("Synthetic request conflicts with its sealed source")
            self.expected = self.request.mobile
            data["expected"] = self.expected
        return super()._call(operation, timeout=timeout, **data)

    def score(self, answers):
        result = super().score(answers)
        result["provenance"].update(
            task_protocol=PROTOCOL, request_sha256=self.request.request_sha256,
            native_cold_sha256=self.case.baseline_sha256, request_split=self.request.split,
        )
        return result


def request(name, area, suffix, split):
    # The generated orders use distinct fictional 555-01xx subscriber numbers.
    source = name.split("-", 1)[0] + "-contact"
    mobile = f"1{area}55501{suffix:02d}"
    return ContactRequest(name, source, mobile, split)


CASES = (
    request("p01-a", 202, 16, "support"),
    request("p01-b", 303, 28, "support"),
    request("p01-c", 415, 47, "support"),
    request("p01-d", 617, 83, "support"),
    request("p02-e", 212, 35, "test"),
    request("p03-f", 312, 69, "test"),
    request("p04-g", 646, 12, "test"),
    request("p05-h", 720, 74, "test"),
    request("p06-i", 929, 51, "test"),
)
VARIANTS = {case.name: case for case in CASES}
