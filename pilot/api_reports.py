"""Check native GNU Health reports against independently computed expected values."""
from base64 import b64decode
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
import json
from urllib.parse import unquote
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

from . import api_followup as followup
from .api_audit import RPCFailure
from .api_followup import Scope, guard, lookup, one_insert, party, patient, rpc_date

NS = {name: f"urn:oasis:names:tc:opendocument:xmlns:{name}:1.0"
      for name in ("table", "office", "draw")}
SVG = "http://www.w3.org/2000/svg"
HREF = "{http://www.w3.org/1999/xlink}href"
STATUS_ICONS = {
    "0c8243751c9ba7bcfe5e45bb6995cf31941fd782d6b64cec6dd86e5f6acb3bee": True,
    "caf8fab34e449f381f6a4a918a56bb5a88bedcfece93333665db6fb65c6999f8": False,
}


def report_document(clone, model, role, ids, data):
    # ODT is the native editable result before PDF conversion. The installed
    # report action's template, query and role are the original ones.
    try:
        result = clone.rpc(f"report.{model}.execute", [ids, data, {}], clone.session(role))
    except RPCFailure as exc:
        with (clone.service / "services.log").open("rb") as stream:
            end = stream.seek(0, 2)
            stream.seek(max(0, end - 32768))
            diagnostic = stream.read()
        signatures = {
            b"FileNotFoundError: [Errno 2] No such file or directory: 'soffice'": "native_office_renderer_unavailable",
            b"IndexError: tuple index out of range": "native_report_tuple_index_error",
            b"IndexError: list index out of range": "native_report_list_index_error",
            b"ZeroDivisionError:": "native_report_zero_division",
            b"ModuleNotFoundError:": "native_report_dependency_missing",
            b"AttributeError:": "native_report_attribute_error",
            b"TypeError:": "native_report_type_error",
            b"UndefinedError:": "native_report_template_variable_error",
            b"ValueError:": "native_report_value_error",
        }
        matching = [(diagnostic.rfind(pattern), label) for pattern, label in signatures.items() if pattern in diagnostic]
        if model == "gnuhealth.epidemics.report":
            frames = ("get_context", "get_epi_by_day", "plot_cases_timeseries", "plot_deaths_timeseries",
                      "plot_cases_ethnicity", "plot_cases_socioeconomics", "parse_compute_age", "convert", "render")
            known_reasons = {
                b"not enough values to unpack": "unpack_missing_values",
                b"Invalid RGBA argument": "invalid_figure_color",
                b"shape mismatch": "series_shape_mismatch",
                b"NaN or Inf": "nonfinite_figure_value",
                b"cannot convert float NaN to integer": "nonfinite_figure_value",
                b"ConversionError": "figure_date_conversion",
                b"invalid literal for int()": "unparseable_integer",
                b"does not match format": "report_date_format",
                b"need at least one array to stack": "empty_figure_series",
            }
            latest_trace = diagnostic[diagnostic.rfind(b"Traceback (most recent call last):"):]
            print("API_DIAGNOSTIC " + json.dumps({"report": "epidemics", "frames": [f for f in frames
                  if re.search(rb' in ' + f.encode() + rb'(?:\r?\n|$)', latest_trace)],
                  "reason_markers": [label for token, label in known_reasons.items() if token in latest_trace]}),
                  flush=True)
        raise RPCFailure(max(matching)[1] if matching else exc.category) from None
    fmt, binary, _, _ = result
    raw = binary.data
    try:
        if fmt == "odt":
            with ZipFile(BytesIO(raw)) as content:
                xml = content.read("content.xml")
                pictures = {name: content.read(name) for name in content.namelist()
                            if name.startswith("Pictures/") and not name.endswith("/")}
        elif fmt == "fodt":
            xml, pictures = raw, {}
        else:
            raise RPCFailure("native_editable_report_unavailable")
        return ET.fromstring(xml), pictures
    except (BadZipFile, ET.ParseError, KeyError):
        raise RPCFailure("native_document_malformed") from None


def editable_output(clone, model):
    changed = clone._sql(
        f"UPDATE ir_action_report SET extension=template_extension WHERE report_name='{model}' RETURNING id"
    )
    if not changed.isdecimal():
        raise RPCFailure("native_report_action_unbound")


def report_text(node):
    return " ".join("".join(node.itertext()).split())


def table_cells(table):
    return [row.findall("./table:table-cell", NS) for row in table.findall(".//table:table-row", NS)]


def period_row(document):
    for table in document.findall(".//table:table", NS):
        previous = []
        for row in table_cells(table):
            text = [report_text(cell) for cell in row]
            if "Birth certs" in previous and "Death certs" in previous and "Registrations" in previous:
                if len(text) != len(previous):
                    raise RPCFailure("native_period_columns_mismatch")
                return dict(zip(previous, text))
            previous = text
    raise RPCFailure("native_period_columns_unavailable")


def institutional_summary(clone, role):
    model = "gnuhealth.summary.report"
    editable_output(clone, model)
    country = lookup(clone, "country_country")
    institution = lookup(clone, "gnuhealth_institution")
    cause = lookup(clone, "gnuhealth_pathology")
    for n, (born, active) in enumerate((("2025-06-01", "2025-06-01"), ("2025-06-03", "2025-06-03"),
                                        ("2025-05-31", "2025-05-31"), ("2025-06-04", "2025-06-04")), 1):
        p = one_insert(clone, "party_party", "code,name,is_person,active,dob,activation_date,gender",
                       f"'HIS500-SUM{n}','Synthetic Population {n}',TRUE,TRUE,'{born}','{active}','f'")
        one_insert(clone, "gnuhealth_birth_certificate", "party,code,country,institution,dob,state",
                   f"{p},'HIS500-SUMBIRTH{n}',{country},{institution},'{born}','signed'")
    for n, day in enumerate(("2025-06-03", "2025-06-04"), 1):
        p = one_insert(clone, "party_party", "code,name,is_person,active,deceased,dob,gender",
                       f"'HIS500-SUMDEATH{n}','Synthetic Period Record {n}',TRUE,TRUE,TRUE,'1970-01-01','m'")
        one_insert(clone, "gnuhealth_death_certificate",
                   "party,code,country,institution,dod,cod,state,type_of_death,place_of_death",
                   f"{p},'HIS500-SUMDEATH{n}',{country},{institution},'{day} 23:59:00',{cause},"
                   "'signed','natural','health_center'")
    unchanged = guard(clone, extra=(Scope("ir_action_report"), Scope("gnuhealth_birth_certificate"),
                                    Scope("gnuhealth_death_certificate")))
    document, _ = report_document(clone, model, role, [], {
        "institution": institution, "start_date": rpc_date(2025, 6, 1), "end_date": rpc_date(2025, 6, 3),
        "demographics": True, "patient_evaluations": False,
    })
    row = period_row(document)
    birth, death, new = clone._sql("""
        SELECT (SELECT count(*) FROM gnuhealth_birth_certificate WHERE dob BETWEEN '2025-06-01' AND '2025-06-03'),
               (SELECT count(*) FROM gnuhealth_death_certificate WHERE dod >= '2025-06-01' AND dod < '2025-06-04'),
               (SELECT count(*) FROM party_party WHERE is_person AND deceased IS NOT TRUE AND active
                AND activation_date BETWEEN '2025-06-01' AND '2025-06-03')
    """).split("|")
    observed = [row[key].strip("(), ") for key in ("Birth certs", "Death certs", "Registrations")]
    return {"birth_death_registration_match_database": observed == [birth, death, new] and birth == "2" and death == "1",
            "reported_date_window": ("06/01/2025" in row["In this period"] and "06/03/2025" in row["In this period"])
                or ("2025-06-01" in row["In this period"] and "2025-06-03" in row["In this period"])
                or ("06/01/25" in row["In this period"] and "06/03/25" in row["In this period"]),
            "business_state_unchanged": unchanged()}


def illustrations(cell, pictures):
    for node in cell.findall(".//office:binary-data", NS):
        yield b64decode(node.text)
    for node in cell.findall(".//draw:image", NS):
        name = unquote(node.attrib.get(HREF, "")).removeprefix("./")
        if name in pictures:
            yield pictures[name]


def illustration(cell, pictures):
    return next(illustrations(cell, pictures), None)


def immunization(clone, role):
    model = "gnuhealth.immunization_status_report"
    editable_output(clone, model)
    vaccine = lookup(clone, "gnuhealth_medicament", "active AND is_vaccine")
    person, child = party(clone, 2), patient(clone, 2)
    second_child = patient(clone, 3)
    clone._sql(f"UPDATE party_party SET dob=CURRENT_DATE-INTERVAL '5 months',gender='f' WHERE id IN ({person},{party(clone, 3)})")
    t = "gnuhealth_immunization_schedule"
    schedule = one_insert(clone, t, 'sched,"desc",active', "'HIS500-DUE-REPORT','Synthetic due-sequence control',TRUE")
    line = one_insert(clone, t + "_line", "sched,vaccine,scope", f"{schedule},{vaccine},'systematic'")
    for n, age in ((1, 2), (2, 3), (3, 12)):
        one_insert(clone, t + "_dose", "vaccine,dose_number,age_dose,age_unit", f"{line},{n},{age},'months'")
    for who, dose in ((child, 1), (second_child, 2)):
        one_insert(clone, "gnuhealth_vaccination", "patient,vaccine,dose,date,state",
                   f"{who},{vaccine},{dose},NOW()-INTERVAL '1 month','done'")
    unchanged = guard(clone, extra=(Scope(t), Scope(t + "_line"), Scope(t + "_dose"), Scope("ir_action_report")))
    document, pictures = report_document(clone, model, role, [child], {
        "patient_id": child, "immunization_schedule_id": schedule,
    })
    expected = clone.rows(f"SELECT d.dose_number AS dose, d.age_dose AS age, i.vaccine,"
                          f"EXISTS(SELECT 1 FROM gnuhealth_vaccination v WHERE v.patient={child} "
                          f"AND v.vaccine=i.vaccine AND v.dose=d.dose_number AND v.state='done') AS given "
                          f"FROM {t}_dose d JOIN {t}_line i ON i.id=d.vaccine JOIN gnuhealth_patient p ON p.id={child} "
                          f"JOIN party_party y ON y.id=p.party WHERE i.sched={schedule} AND d.age_unit='months' "
                          "AND y.dob + d.age_dose * INTERVAL '1 month' <= CURRENT_DATE ORDER BY d.dose_number")
    native = []
    template_table = "{"+NS["table"]+"}name"
    [table] = [item for item in document.findall(".//table:table", NS) if item.attrib.get(template_table) == "Table1"]
    for cells in table_cells(table):
        if len(cells) != 4 or not report_text(cells[1]).isdigit():
            continue
        assets = list(illustrations(cells[3], pictures))
        known = {STATUS_ICONS[digest] for image in assets if (digest := sha256(image).hexdigest()) in STATUS_ICONS}
        status_label = report_text(cells[3]).casefold()
        status_by_label = {"ok": True, "given": True, "missing": False, "not given": False}.get(status_label)
        if status_by_label is not None:
            known.add(status_by_label)
        print("API_DIAGNOSTIC " + json.dumps({"report": "immunization", "status_assets": len(assets),
              "image_elements": len(cells[3].findall(".//draw:image", NS)),
              "status_text_class": ("given" if status_by_label is True else "missing" if status_by_label is False
                                    else "unrecognized" if status_label else "empty"),
              "only_matched_status": next(iter(known)) if len(known) == 1 else None,
              "asset_shapes": [[int.from_bytes(image[16:20], "big"), int.from_bytes(image[20:24], "big")]
                               for image in assets if image.startswith(b"\x89PNG\r\n\x1a\n")]}), flush=True)
        native.append((report_text(cells[0]), int(report_text(cells[1])), report_text(cells[2]).replace(" ", ""),
                       next(iter(known)) if len(known) == 1 else None))
    [row] = clone.rows("SELECT t.name FROM gnuhealth_medicament m JOIN product_product p ON p.id=m.product "
                       f"JOIN product_template t ON t.id=p.template WHERE m.id={vaccine}")
    return {"dose_sequence_complete": len(expected) == 2 and [r[1] for r in native] == [r["dose"] for r in expected],
            "vaccine_directory_row_matches": bool(native) and all(r[0] == row["name"] for r in native),
            "age_at_each_scheduled_dose": [r[2] for r in native] == [f'{r["age"]}months' for r in expected],
            "the_two_report_icons_distinguish_given_and_missing": [r[3] for r in native] == [r["given"] for r in expected],
            "due_report_no_changes": unchanged(),
            "explicit_unrelated_child_control": [r["given"] for r in expected] == [True, False]}


def daily_chart(document, pictures):
    for table in document.findall(".//table:table", NS):
        if "New cases by days:" in report_text(table):
            data = illustration(table, pictures)
            if data and b"<svg" in data:
                return ET.fromstring(data)
    raise RPCFailure("native_daily_series_not_recoverable_from_report")


def bar_heights(chart):
    node = chart.find(f".//{{{SVG}}}g[@id='axes_1']")
    if node is None:
        raise RPCFailure("native_daily_plot_axes_unavailable")
    spans = []
    for item in node.findall(f"./{{{SVG}}}g"):
        path = item.find(f"{{{SVG}}}path")
        if not item.get("id", "").startswith("patch_") or path is None or "clip-path" not in path.attrib:
            continue
        point = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", path.attrib.get("d", ""))]
        if len(point) == 8:
            spans.append((min(point[::2]), max(point[1::2])-min(point[1::2])))
    return [height for _, height in sorted(spans)]


def daily_cases(clone, role):
    model = "gnuhealth.epidemics.report"
    editable_output(clone, model)
    diagnosis = lookup(clone, "gnuhealth_pathology")
    decoy = lookup(clone, "gnuhealth_pathology", f"id<>{diagnosis}")
    subgroup = one_insert(clone, "gnuhealth_ethnicity", "code,name", "'HIS500-GROUP','Synthetic report classification'")
    for person in (1, 2, 3):
        clone._sql(f"UPDATE party_party SET ethnic_group={subgroup} WHERE id={party(clone, person)}")
        one_insert(clone, "gnuhealth_ses_assessment", "patient,ses,assessment_date,state",
                   f"{patient(clone, person)},'2',TIMESTAMP '2025-06-01 09:00:00','done'")
    for who, dx, date in ((1, diagnosis, "01"), (2, diagnosis, "01"), (3, diagnosis, "03"),
                          (1, diagnosis, "04"), (2, decoy, "02")):
        one_insert(clone, "gnuhealth_patient_disease", "patient,pathology,diagnosed_date,lab_confirmed",
                   f"{patient(clone, who)},{dx},'2025-07-{date}',TRUE")
    unchanged = guard(clone, extra=(Scope("gnuhealth_patient_disease"), Scope("ir_action_report")))
    document, pictures = report_document(clone, model, role, [], {
        "health_condition": diagnosis, "start_date": rpc_date(2025, 7, 1),
        "end_date": rpc_date(2025, 7, 3), "demographics": False,
    })
    expected = clone.rows(f"SELECT count(d.id) AS n FROM generate_series(DATE '2025-07-01',DATE '2025-07-03',"
                          f"'1 day') day LEFT JOIN gnuhealth_patient_disease d ON d.diagnosed_date=day::date "
                          f"AND d.pathology={diagnosis} GROUP BY day ORDER BY day")
    values = [r["n"] for r in expected]
    raw = bar_heights(daily_chart(document, pictures))
    found = [round(h / max(raw), 5) for h in raw] if max(raw, default=0) > 0 else []
    totals = []
    for table in document.findall(".//table:table", NS):
        rows = [[report_text(cell) for cell in row] for row in table_cells(table)]
        if len(rows) == 2 and rows[0][-2:] == ["Σ", "No Age"] and len(rows[1]) == 4:
            totals.append(rows[1][2])
    return {"three_requested_days_include_start_and_keep_zero_day": values == [2, 0, 1]
                and found == [value / max(values) for value in values],
            "native_confirmed_total_matches_database": totals == [str(sum(values))],
            "disease_rows_remain_read_only": unchanged()}


WORK = (
    ("EXP-GH-88E84DF6", "doctor", immunization),
    ("EXP-GH-DA5E44D6", "doctor", daily_cases),
)


def run(project, evidence, emit):
    return followup.run(project, evidence, emit, WORK, "api_reports", Path(__file__))
