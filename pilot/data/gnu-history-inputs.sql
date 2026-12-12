-- Disposable administrator setup only, before the read-only front-desk session.
-- Four same-name pairs: both conflicts, birth only, phone only, neither.
BEGIN;
WITH pair_rows AS (
 SELECT row_id, ((row_id-1)/2)+1 AS pair_no FROM generate_series(1,8) AS row_id
)
INSERT INTO party_party(code, name, is_patient, is_person, active, dob, gender)
SELECT '@P@-P'||row_id, '@P@ Twin '||pair_no, TRUE, TRUE, TRUE,
       DATE '1980-03-01' + @N@ + pair_no*2 + CASE WHEN row_id IN (2,4) THEN 1 ELSE 0 END, 'f'
  FROM pair_rows ORDER BY row_id;
INSERT INTO gnuhealth_patient (party,active)
SELECT id, TRUE FROM party_party WHERE code LIKE '@P@-P%' ORDER BY code;
WITH numbers AS (
 SELECT id,RIGHT(code,1)::integer AS k FROM party_party WHERE code LIKE '@P@-P%'
), phones AS (
 SELECT id, '55501'||LPAD((@N@*10+CASE k WHEN 4 THEN 3 WHEN 8 THEN 7 ELSE k END)::text,4,'0') AS tel
 FROM numbers
)
INSERT INTO party_contact_mechanism(party,type,value,value_compact,active,sequence)
SELECT id, 'phone', tel, tel, TRUE, 1 FROM phones ORDER BY id;
-- The closed and open episodes belong to the same patient. Another chart
-- shares the display name and the closed episode's start time.
WITH visits(tag,person,offset_min,span_min,kind,st) AS (
 VALUES ('CLOSED',1,0,25,'new','done'), ('TWIN',2,0,25,'new','done'),
        ('OPEN',1,1490,NULL,'followup','in_progress')
)
INSERT INTO gnuhealth_patient_evaluation
 (code,patient,evaluation_start,evaluation_endtime,evaluation_type,visit_type,state,
  discharge_reason,healthprof,institution)
SELECT '@P@-'||tag,pt.id,
       TIMESTAMP '2030-02-01 23:50:00'+INTERVAL '1 day'*@N@+offset_min*INTERVAL '1 min',
       TIMESTAMP '2030-02-01 23:50:00'+INTERVAL '1 day'*@N@+(offset_min+span_min)*INTERVAL '1 min',
       'outpatient',kind,st,'home',
       (SELECT min(id) FROM gnuhealth_healthprofessional),
       (SELECT min(id) FROM gnuhealth_institution)
 FROM visits JOIN party_party pp ON pp.code='@P@-P'||person
 JOIN gnuhealth_patient pt ON pt.party=pp.id ORDER BY tag;
COMMIT;
