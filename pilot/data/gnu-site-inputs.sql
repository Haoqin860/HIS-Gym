-- Synthetic read-only census, local reporting window [Nov 10, Nov 12) UTC+08.
-- Executed only on a private, freshly restored PostgreSQL copy, before login.
BEGIN;
INSERT INTO party_party (code,name,is_person,is_patient,gender,active)
VALUES ('@P@-Old','Bench Prior',true,true,'f',true),
       ('@P@-A','Bench Twin',true,true,'f',true),
       ('@P@-B','Bench Twin',true,true,'m',true),
       ('@P@-C','Bench Other',true,true,'@SEX@',true),
       ('@P@-Late','Bench Late',true,true,'m',true);
WITH t(ref,stamp) AS (VALUES ('Old',timestamp '2026-11-09 23:59:59'),
             ('A',  timestamp '2026-11-10 00:00:00'),
             ('B',  timestamp '2026-11-10 00:00:00'),
             ('C',  timestamp '2026-11-11 23:59:59'),
             ('Late',timestamp '2026-11-12 00:00:00'))
INSERT INTO gnuhealth_patient (party,active,create_date,write_date)
SELECT p.id, true, t.stamp-interval '8 hours',
       CASE WHEN t.ref='Old' THEN timestamp '2026-11-11 04:10:01' END
FROM t
JOIN party_party p ON p.code='@P@-'||t.ref;
INSERT INTO gnuhealth_specialty (code,name)
VALUES ('@P@-X','@P@ Service X'),('@P@-Y','@P@ Service Y'),('@P@-Z','@P@ Service Z');
-- The zero is a synthetic data-quality control. It must never replace a missing value.
-- GNU Health 5.0.6 defaults discharge_reason to home even when the field is hidden.
WITH t(visit,pat,stamp,grp,st) AS (VALUES
      ('Original','A',  timestamp '2026-11-10 00:00:00','X','done'),
      ('Other',   'B',  timestamp '2026-11-10 00:00:00','X','done'),
      ('Again',   'A',  timestamp '2026-11-11 10:00:00','Y','done'),
      ('Return',  'Old',timestamp '2026-11-11 12:00:00','@GROUP@','done'),
      ('Open',    'A',  timestamp '2026-11-11 15:00:00','Z','in_progress'),
      ('After',   'A',  timestamp '2026-11-12 00:00:00','X','done'),
      ('Prior',   'Old',timestamp '2026-11-09 23:59:59','X','done')
    )
INSERT INTO gnuhealth_patient_evaluation
(code,patient,evaluation_start,evaluation_endtime,evaluation_type,state,discharge_reason,specialty,
 healthprof,systolic,diastolic,bpm,respiratory_rate,osat,temperature)
SELECT '@P@-'||t.visit, p.id, t.stamp-interval '8 hours',
       CASE WHEN t.st='done' THEN t.stamp-interval '7 hours 40 minutes' END,
       'outpatient', t.st, 'home', s.id,(SELECT min(id) FROM gnuhealth_healthprofessional),
       110+@N@, 70, 74+@N@, CASE WHEN t.visit='Original' THEN 0 ELSE 16 END,
       CASE WHEN t.visit<>'Original' THEN 97 END, 36.5
FROM t
JOIN party_party u ON u.code='@P@-'||t.pat
JOIN gnuhealth_patient p ON p.party=u.id
JOIN gnuhealth_specialty s ON s.code='@P@-'||t.grp;
COMMIT;
