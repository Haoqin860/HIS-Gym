"""Provision a same-role draft through OpenHIS and independently verify signing."""
from copy import deepcopy
import json
import re

from . import api_openhis as core

SOURCE = {"OH-COM-05-01": "UT-7D1BE9AC63D3"}
REQUEST = "med_medication_request"
FIELDS = "patient_id,encounter_id,medication_id,quantity,unit_code,dose,dose_unit_code,method_code,rate_code,requester_id"


def column_digests(sql, table, predicate):
    value = sql(f"SELECT coalesce(json_object_agg(key, digest),'{{}}') FROM ("
                f"SELECT j.key,md5(string_agg(jsonb_build_array(t.id,j.value)::text,'|' ORDER BY t.id)) AS digest "
                f"FROM {table} t CROSS JOIN LATERAL jsonb_each(to_jsonb(t)) j "
                f"WHERE {predicate} GROUP BY j.key) columns")
    return json.loads(value)


def verify_episode(clone, card, task, passwords, native_error):
    steps = deepcopy(card["api_workflow"]["steps"])
    [account] = {step["account"] for step in steps}
    receipt = {"task": task, "role": steps[-1]["role"], "fixture_derivation": "native_new_unpaid_draft"}
    stage, token = "bind_reference_encounter", None

    def sql(statement):
        return clone.sql("baseline", statement)

    def execute(step):
        nonlocal token
        if step["path"] == core.AUTH + "login":
            step["body"]["password"] = passwords[account]
        elif not token:
            raise core.AuditFailure("native_login_token_unavailable")
        result, status = clone.request(step["path"], step["body"], token)
        if status != 200:
            raise core.AuditFailure("native_http_unsuccessful")
        if isinstance(result, dict) and result.get("accessToken"):
            token = result["accessToken"]
        return result

    try:
        fixture = card["fixture"]
        encounter, patient, archived = (int(fixture[key]) for key in ("encounter_id", "patient_id", "medication_request_id"))
        [reference] = core.row(sql, REQUEST, FIELDS, f"id={archived} AND NOT is_deleted")
        if (reference["patient_id"], reference["encounter_id"]) != (patient, encounter):
            raise core.AuditFailure("original_prescription_binding_mismatch")
        core.activate_encounter(sql, encounter, patient, "AMB")
        scope = [("adm_patient", "TRUE"), ("adm_encounter", "TRUE"), ("med_medication_dispense", "TRUE"),
                 ("fin_payment_rec_detail", "TRUE"), ("fin_cashier_settlement", "TRUE"),
                 ("wkf_inventory_item", "TRUE")]
        archived_before = core.protection(sql, scope + [(REQUEST, "TRUE")])
        for index, step in enumerate(steps[:-2], 1):
            stage = f"native_auth_{index}"
            execute(step)

        stage = "native_draft_setup"
        [line] = steps[-2]["body"]["lines"]
        if int(line.pop("requestId")) != archived:
            raise core.AuditFailure("archived_line_not_bound")
        line["lineOp"] = "CREATE"
        line["sortNumber"] = 1
        draft = execute(steps[-2])
        [new] = draft["newMedicationRequestIds"]
        target = int(new)
        if draft.get("success") is not True or target == archived:
            raise core.AuditFailure("native_distinct_draft_unavailable")
        row_where = f"id={target} AND NOT is_deleted"
        current = core.row(sql, REQUEST, FIELDS, row_where)
        [state] = core.row(sql, REQUEST, "status_enum,prescription_no", row_where)
        if current != [reference] or state != {"status_enum": "DRAFT", "prescription_no": None}:
            raise core.AuditFailure("independent_native_draft_mismatch")
        protected = [(table, f"med_req_id<>{target}" if table == "med_medication_dispense" else predicate)
                     for table, predicate in scope] + [(REQUEST, f"id<>{target}")]
        if archived_before != core.protection(sql, protected):
            raise core.AuditFailure("draft_setup_touched_protected_records")
        before_columns = [column_digests(sql, *projection) for projection in protected]

        stage = "native_sign_exact_draft"
        [sign_target] = steps[-1]["body"]["signTargets"]
        sign_target["requestId"] = str(target)
        signed = execute(steps[-1])
        stage = "independent_terminal_readback"
        [end] = core.row(sql, REQUEST, "status_enum,prescription_no,req_authored_time IS NOT NULL AS signed", row_where)
        number = signed["prescriptionNoByMedicationRequestId"].get(str(target))
        pending = core.row(sql, "med_medication_dispense", "patient_id,encounter_id,medication_id,quantity,unit_code,"
                           "status_enum,is_deleted,dispense_time,dispense_quantity,lot_number,location_id,"
                           "trace_no,prepare_time,preparer_id,practitioner_id,cashier_settlement_id", f"med_req_id={target}")
        queue_checks = {}
        queue_diagnostic = "no_unique_queue_entry"
        if len(pending) == 1:
            [entry] = pending
            status = entry["status_enum"]
            known = {"DRAFT", "PREPARATION", "PREPARED", "IN_PROGRESS", "COMPLETED", "SUMMARIZED",
                     "PART_COMPLETED", "ON_HOLD", "STOPPED", "DECLINED", "PENDING_REFUND",
                     "PART_REFUND", "REFUNDED", "CANCELLED", "UNKNOWN"}
            queue_diagnostic = status if status in known else "missing" if status is None else "unclassified"
            queue_checks = {
                f"queue_matches_{key}": entry[key] == reference[key]
                for key in ("patient_id", "encounter_id", "medication_id", "quantity", "unit_code")
            }
            queue_checks.update({
                "queue_is_native_unprepared_state": status in ("DRAFT", "PREPARATION"),
                "queue_is_active": entry["is_deleted"] is False,
                "no_actual_dispense_time": entry["dispense_time"] is None,
                "no_actual_dispensed_quantity": entry["dispense_quantity"] in (None, 0),
                "no_prepare_time": entry["prepare_time"] is None,
                "no_actual_preparer_dispenser_or_trace": entry["preparer_id"] is None
                    and entry["practitioner_id"] is None and entry["trace_no"] in (None, ""),
                "no_cashier_settlement": entry["cashier_settlement_id"] is None,
            })
            # Native signing may preselect a stock lot. Its existence does not record a dispensing transaction.
            lot = entry["lot_number"]
            if lot:
                hex_lot = lot.encode().hex()
                lot_scope = ("NOT is_deleted AND item_id=" + str(int(reference["medication_id"])) +
                             " AND location_id=" + str(int(entry["location_id"])) +
                             f" AND lot_number=convert_from(decode('{hex_lot}','hex'),'UTF8')")
                queue_checks["native_preselected_lot_matches_same_inventory"] = sql(
                    f"SELECT EXISTS (SELECT 1 FROM wkf_inventory_item WHERE {lot_scope})") == "t"
        finished = core.protection(sql, protected)
        checks = {"same_original_patient_encounter_role_and_dose": core.row(sql, REQUEST, FIELDS, row_where) == current,
                  "native_signed_and_prescription_identifier_matches_sql": signed.get("success") is True and bool(number)
                  and end == {"status_enum": "ACTIVE", "prescription_no": number, "signed": True},
                  "one_new_linked_queue_entry": len(pending) == 1,
                  "old_prescription_billing_dispense_inventory_and_patient_preserved": archived_before == finished,
                  **queue_checks}
        changed = {}
        for (table, predicate), before, after, fields in zip(protected, archived_before, finished, before_columns):
            if before != after:
                end_fields = column_digests(sql, table, predicate)
                changed[table] = sorted(key for key in fields.keys() | end_fields.keys()
                                        if fields.get(key) != end_fields.get(key))
        return receipt | {"status": "api_pass" if all(checks.values()) else "api_mismatch",
                          "business_api": True, "independent_sql": True, "checks": checks,
                          "protected_columns_changed": changed, "new_queue_rows": len(pending),
                          "queue_state_class": queue_diagnostic}
    except (core.AuditFailure, native_error, KeyError, TypeError, ValueError, OSError) as exc:
        match = re.search(r"(?:HTTP |code=)([0-9]{3})$", str(exc)) if type(exc) is native_error else None
        diagnostic = str(exc) if type(exc) is core.AuditFailure else f"native_code_{match[1]}" if match else type(exc).__name__
        return receipt | {"status": "api_error", "stage": stage, "diagnostic": diagnostic}


def run(project, evidence, emit):
    return core.run(project, evidence, emit, SOURCE, verify_episode, "api_openhis_prescribing")
