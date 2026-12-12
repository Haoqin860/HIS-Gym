"""Closed Bahmni outpatient cohort. Preserve native Fahrenheit measurements."""

if __package__:
    from . import mrs_vital_p01_worker as shared
else:
    import mrs_vital_p01_worker as shared

VERSION = "mrs-vital-bahmni-outpatient-v1"
SITES = tuple(f"H30-BAHMNI-P0{n}" for n in (1, 2, 4, 5, 6))
ROLE = shared.ROLE
PRIVILEGES = tuple(sorted((*shared.PRIVILEGES, "Get Providers")))
TECHNICAL, EXPECTED, STAGES = shared.TECHNICAL, shared.EXPECTED, shared.STAGES
# Check all concept IDs and units against the active local dictionary before setup
# and after role provisioning. Do not borrow the Ozone concept for temperature.
CODES = {
    "9bb0795c-4ff0-0305-1990-000000000020": ("temperature", "F"),
    "5242" + "A" * 32: ("respiratory_rate", "breaths/min"),
    "f7801ea0-eabc-45f4-82ae-94f7df55dd82": ("systolic_bp", "mmHg"),
    "89949003-29e8-44fe-bc10-07a8c3070465": ("diastolic_bp", "mmHg"),
}


def profile(site):
    shared.require(site in SITES)
    return shared.Profile(site, VERSION, CODES, "F", "Consultation", PRIVILEGES)


def run(cfg, http, sql, db, kind):
    active = profile(cfg["hospital_id"])
    shared.require(cfg["family"] == "bahmni")
    return shared.run_profile(cfg, http, sql, db, kind, active)
