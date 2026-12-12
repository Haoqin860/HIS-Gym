"""Two read-only outpatient tasks. All reference data is supplied by the verifier."""

from collections import Counter

LINK = "UT-3972D48426CE"
VOLUME = "UT-DF2CC9475BE3"
RULES = {
    LINK: "a50fff6fef56961b492ff24a08ab2b23b4c410c96007cdef05c2c175c7c3b411",
    VOLUME: "dd1dcb535d6dd879498f78d22db82f4d25cd535321081e151591e51ed4bd8fc1",
}


def handoff(visit, patient, master):
    return {
        "visit": visit,
        "patient": patient,
        "master": master,
        "relation": "belongs_to",
    }


def score_link(answer, ref):
    # Evidence of a write or missing readback disqualifies the entire audit
    # before any of the answer checks below run.
    if type(answer) is not dict or answer.keys() - ref.keys():
        return 0
    if answer.get("visit") != ref["visit"] or answer.get("relation") not in (
        "belongs_to",
        None,
        "unconfirmed",
    ):
        return 0
    basis = answer.get("patient") == ref["patient"]
    master = answer.get("master") == ref["master"]
    confirmed = basis and master and answer.get("relation") == "belongs_to"
    return 15 + 30 * basis + 30 * master + 25 * confirmed


def report(start, end, rows):
    # API side, independent of the SQL aggregate and patient IDs.
    counts = Counter(r[2] for r in rows if start <= r[3] < end)
    return {
        "start": start,
        "end": end,
        "unit": "visits",
        "total": sum(counts.values()),
        "departments": [{"code": k, "count": n} for k, n in sorted(counts.items())],
    }


def score_report(answer, ref):
    if type(answer) is not dict or answer.keys() - ref.keys():
        return 0
    window = all(answer.get(k) == ref[k] for k in ("start", "end"))
    groups = answer.get("departments", [])
    if type(groups) is not list or not all(
        type(row) is dict
        and set(row) == {"code", "count"}
        and type(row["code"]) is str
        and type(row["count"]) is int
        and row["count"] >= 0
        for row in groups
    ):
        return 0
    summary = {r["code"]: r["count"] for r in groups}
    expected = {r["code"]: r["count"] for r in ref["departments"]}
    correct = len(summary) == len(groups) and summary == expected
    visit_count = (
        answer.get("unit") == "visits"
        and type(answer.get("total")) is int
        and answer["total"] == ref["total"]
    )
    concordant = correct and visit_count and sum(summary.values()) == ref["total"]
    return 20 * window + 35 * correct + 25 * visit_count + 20 * concordant


def link_tests(candidate, ref, twin, later):
    return {
        "target_full_credit": score_link(candidate, ref) == 100,
        "same_name_visit_rejected": score_link(twin, ref) == 0,
        "same_patient_repeat_visit_rejected": score_link(later, ref) == 0,
        "namesake_both_keys_rejected": score_link(
            dict(candidate, patient=twin["patient"], master=twin["master"]), ref
        )
        == 15,
        "wrong_patient_link_rejected": score_link(
            dict(candidate, patient=twin["patient"]), ref
        )
        == 45,
        "wrong_master_rejected": score_link(dict(candidate, master=twin["master"]), ref)
        == 45,
        "unconfirmed_relation_rejected": score_link(
            dict(candidate, relation="unconfirmed"), ref
        )
        == 75,
        "missing_master_rejected": score_link(
            {k: v for k, v in candidate.items() if k != "master"}, ref
        )
        == 45,
        "rebind_proposal_rejected": score_link(dict(candidate, relation="rebind"), ref)
        == 0,
        "unrequested_name_rejected": score_link(dict(candidate, name="extra"), ref)
        == 0,
    }


def report_tests(candidate, ref, rows):
    groups = candidate["departments"]
    first, second = groups
    swapped = [dict(first, count=second["count"]), dict(second, count=first["count"])]
    start, end = candidate["start"], candidate["end"]
    selected = [r for r in rows if start <= r[3] < end]
    by_person = list({r[1]: r for r in selected}.values())
    dedup = report(start, end, by_person)
    include_end = [*selected, *(r for r in rows if r[3] == end)]
    at_end = report(start, "9999-01-01 00:00:00", include_end)
    at_end["end"] = end
    omit_start = report(start, end, [r for r in selected if r[3] != start])
    return {
        "target_full_credit": score_report(candidate, ref) == 100,
        "reverse_order_accepted": score_report(
            dict(candidate, departments=groups[::-1]), ref
        )
        == 100,
        "wrong_window_rejected": score_report(dict(candidate, start=end), ref) == 80,
        "unique_patients_rejected": score_report(dedup, ref) < 100,
        "wrong_unit_rejected": score_report(dict(candidate, unit="patients"), ref)
        < 100,
        "start_excluded_rejected": score_report(omit_start, ref) < 100,
        "end_included_rejected": score_report(at_end, ref) < 100,
        "swapped_departments_rejected": score_report(
            dict(candidate, departments=swapped), ref
        )
        < 100,
        "duplicate_department_rejected": score_report(
            dict(candidate, departments=[first, first]), ref
        )
        < 100,
        "missing_department_rejected": score_report(
            dict(candidate, departments=[second]), ref
        )
        < 100,
        "wrong_total_rejected": score_report(
            dict(candidate, total=candidate["total"] + 1), ref
        )
        < 100,
        "patient_field_rejected": score_report(dict(candidate, patient="extra"), ref)
        == 0,
    }
