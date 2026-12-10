BEGIN;
INSERT INTO gnuhealth_du(name, address_street)
VALUES ('HIS500-DW', 'Synthetic Unit A'), ('HIS500-DW-DECOY', 'Synthetic Unit B');

INSERT INTO party_party(code, name, is_patient, is_person, active, du)
SELECT ('HIS500-P' || n), 'Synthetic Audit ' || n, TRUE, TRUE, TRUE,
       (SELECT id FROM gnuhealth_du
        WHERE name=CASE WHEN n = 3 THEN 'HIS500-DW-DECOY' ELSE 'HIS500-DW' END)
FROM generate_series(1, 3) AS n;

INSERT INTO gnuhealth_patient(party, active, primary_care_doctor)
SELECT id, TRUE, CASE WHEN code='HIS500-P1' THEN
    (SELECT min(id) FROM gnuhealth_healthprofessional) END
FROM party_party WHERE code IN ('HIS500-P1', 'HIS500-P2', 'HIS500-P3');

INSERT INTO gnuhealth_appointment(name, patient, healthprof, institution,
                                  appointment_date, appointment_date_end, state)
SELECT 'HIS500-A' || n, p.id, h.id, (SELECT min(id) FROM gnuhealth_institution),
       TIMESTAMP '2030-02-14 09:00:00' + CASE WHEN n = 4 THEN INTERVAL '60 min' ELSE INTERVAL '0 min' END,
       TIMESTAMP '2030-02-14 09:30:00' + CASE WHEN n = 4 THEN INTERVAL '60 min' ELSE INTERVAL '0 min' END,
       CASE WHEN n = 3 THEN 'center_cancelled' ELSE 'confirmed' END
FROM generate_series(1, 5) AS n
JOIN party_party pp ON pp.code=CASE WHEN n=5 THEN 'HIS500-P3' ELSE 'HIS500-P1' END
JOIN gnuhealth_patient p ON p.party=pp.id
CROSS JOIN LATERAL (
    SELECT id FROM gnuhealth_healthprofessional ORDER BY id OFFSET (n % 2) LIMIT 1
) h;

INSERT INTO gnuhealth_patient_lab_test(test_type, date, patient_id, request, state, source_type, comment)
SELECT t.id, TIMESTAMP '2030-02-14 09:00:00', p.id, 505000 + (n / 3),
       CASE WHEN n = 1 THEN 'tested' ELSE 'ordered' END, 'patient', 'HIS500-L' || n
FROM generate_series(1, 4) AS n
JOIN party_party pp ON pp.code=CASE WHEN n=4 THEN 'HIS500-P3' ELSE 'HIS500-P1' END
JOIN gnuhealth_patient p ON p.party=pp.id
CROSS JOIN LATERAL (SELECT id FROM gnuhealth_lab_test_type ORDER BY id OFFSET (n % 2) LIMIT 1) t;

INSERT INTO gnuhealth_lab(test, patient, request_order, name, date_requested, source_type, state)
SELECT test_type, patient_id, request, 'HIS500-RESULT', date, 'patient', 'done'
FROM gnuhealth_patient_lab_test WHERE comment='HIS500-L1';

INSERT INTO gnuhealth_patient_medication(medicament, patient, start_treatment, end_treatment,
                                         is_active, discontinued, notes)
SELECT (SELECT min(id) FROM gnuhealth_medicament), p.id,
       TIMESTAMP '2030-02-01' + (n - 1) * INTERVAL '2 days',
       TIMESTAMP '2030-02-16' + (n - 1) * INTERVAL '2 days',
       n != 3, n = 3, 'HIS500-M' || n
FROM generate_series(1, 4) AS n
JOIN party_party pp ON pp.code=CASE WHEN n=4 THEN 'HIS500-P3' ELSE 'HIS500-P1' END
JOIN gnuhealth_patient p ON p.party=pp.id;

INSERT INTO gnuhealth_vaccination(patient, vaccine, vaccine_lot, date, state, signed_by, dose)
SELECT p.id, (SELECT min(id) FROM gnuhealth_medicament),
       CASE WHEN n=3 THEN 'HIS500-BATCH-B' ELSE 'HIS500-BATCH-A' END, TIMESTAMP '2030-02-14 13:00:00',
       CASE WHEN n=2 THEN 'in_progress' ELSE 'done' END,
       CASE WHEN n!=2 THEN (SELECT min(id) FROM gnuhealth_healthprofessional) END, 1
FROM generate_series(1, 3) AS n
JOIN party_party pp ON pp.code='HIS500-P' || n
JOIN gnuhealth_patient p ON p.party=pp.id;
COMMIT;
