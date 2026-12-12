-- Disposable administrator setup. The old slots are supplied in the question.
-- All offsets are minutes relative to the start of the proposed closure in UTC.
BEGIN;
INSERT INTO party_party(code, name, is_patient, is_person, active)
 SELECT '@P@-P' || n, 'Synthetic booking ' || (n % 4), TRUE, TRUE, TRUE
 FROM generate_series(1, 8) AS n;
INSERT INTO gnuhealth_patient(party, active)
 SELECT id, TRUE FROM party_party WHERE code LIKE '@P@-P%';

WITH chart(k,person,doc,lo,hi,status) AS (
 VALUES
 (1,1,1,10,30,'confirmed'),
 (2,2,1,30,45,'center_cancelled'),
 (3,3,1,-45,-10,'confirmed'),
 (4,4,1,-10,10,'confirmed'),
 (5,5,1,30,60,'checked_in'),
 (6,6,1,60,75,'confirmed'),
 (7,2,1,100,120,'confirmed'),
 (8,8,2,10,30,'confirmed'),
 (9,7,1,-1430,-1410,'confirmed'),
 (10,5,1,-90,-70,'confirmed')
), staff AS (
 SELECT id,row_number() OVER (ORDER BY id) AS rn FROM gnuhealth_healthprofessional
)
INSERT INTO gnuhealth_appointment(name,patient,healthprof,institution,
 appointment_date,appointment_date_end,state,checked_in_date)
SELECT '@P@-A' || k,p.id,h.id,(SELECT min(id) FROM gnuhealth_institution),
 TIMESTAMP '@BASE@' + lo * INTERVAL '1 minute',
 TIMESTAMP '@BASE@' + hi * INTERVAL '1 minute',status,
 CASE WHEN status='checked_in' THEN TIMESTAMP '@BASE@' - INTERVAL '2 minutes' END
 FROM chart c JOIN party_party b ON b.code='@P@-P'||person
 JOIN gnuhealth_patient p ON p.party=b.id JOIN staff h ON h.rn=doc ORDER BY k;
COMMIT;
