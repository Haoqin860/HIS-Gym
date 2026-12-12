-- Only used on the private, disposable clone before the protected baseline.
-- No patient values, product IDs or answer keys are exported by the audit.
BEGIN;
INSERT INTO party_party(code, name, is_patient, is_person, active)
VALUES ('@P@-P1','Synthetic Pair @P@',TRUE,TRUE,TRUE),
       ('@P@-P2','Synthetic Pair @P@',TRUE,TRUE,TRUE);
INSERT INTO gnuhealth_patient(party, active)
SELECT id,TRUE FROM party_party WHERE code IN ('@P@-P1','@P@-P2');

-- Date of analysis drives inclusion. Use both edges of a local day and
-- samples whose request date would put them on the wrong side of a boundary.
WITH samples(i, person, kind, minute_offset, specimen, result_value) AS (
 VALUES
 (0,1,1,-1,'whole blood','@V@.30 AU/mL'),
 (1,1,1,0,'plasma','@V@.20 AU/mL'),
 (2,1,2,60,'serum','@V@.20 AU/L'),
 (3,2,1,90,'plasma','@V@.10 AU/mL'),
 (4,1,1,1440,'plasma','@V@.40 AU/mL')
), tests AS (
 SELECT id,row_number() OVER(ORDER BY id) AS kind FROM gnuhealth_lab_test_type
 WHERE active ORDER BY id LIMIT 2
)
INSERT INTO gnuhealth_lab(name,test,patient,source_type,date_requested,date_analysis,
                          state,done_by,done_date,specimen_type,results)
SELECT '@P@-L'||s.i,t.id,p.id,'patient',d.at_time-INTERVAL '2 hours',d.at_time,
       'done',(SELECT min(id) FROM gnuhealth_healthprofessional),
       d.at_time+INTERVAL '1 minute',s.specimen,s.result_value
FROM samples s JOIN tests t ON t.kind=s.kind
JOIN party_party a ON a.code='@P@-P'||s.person
JOIN gnuhealth_patient p ON p.party=a.id
CROSS JOIN LATERAL (SELECT TIMESTAMP '2030-04-@DAY@ 00:00:00' - INTERVAL '8 hours'
                    + s.minute_offset * INTERVAL '1 minute' AS at_time) d;

-- Independent plans are neither orders nor records of administration.
WITH plans(i, person, begins, ends, active_flag, freq) AS (
 VALUES (0,1,-20,-10,FALSE,24),(1,1,0,7,TRUE,@FREQ@),(2,2,0,7,TRUE,12)
)
INSERT INTO gnuhealth_patient_medication(patient,medicament,prescription,start_treatment,
        end_treatment,is_active,discontinued,course_completed,frequency,frequency_unit,
        frequency_prn,notes)
SELECT p.id,m.id,NULL,base.ts+q.begins*INTERVAL '1 day',base.ts+q.ends*INTERVAL '1 day',
       q.active_flag,FALSE,NOT q.active_flag,q.freq,'hours',FALSE,'@P@-M'||q.i
FROM plans q
JOIN party_party a ON a.code='@P@-P'||q.person
JOIN gnuhealth_patient p ON p.party=a.id
CROSS JOIN (SELECT TIMESTAMP '2030-04-@DAY@ 01:00:00' AS ts) base
CROSS JOIN (SELECT id FROM gnuhealth_medicament WHERE active AND NOT is_vaccine ORDER BY id LIMIT 1) m;
COMMIT;
