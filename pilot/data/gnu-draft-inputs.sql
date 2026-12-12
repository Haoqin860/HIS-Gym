-- Private restore only. These labels are inert text, not patient data or advice.
BEGIN;
INSERT INTO party_party(code,name,is_patient,is_person,active)
 SELECT '@P@-P'||i,'Synthetic outpatient @P@',TRUE,TRUE,TRUE FROM generate_series(1,2) i;
INSERT INTO gnuhealth_patient(party,active)
 SELECT id,TRUE FROM party_party WHERE code IN ('@P@-P1','@P@-P2') ORDER BY code;
-- Two separate checked-in appointments for one patient. The most recent
-- evaluation is the wrong answer to the earlier appointment lookup.
CREATE TEMP TABLE hb_draft (
 slot text, person integer, doctor integer, delta integer, kind text, encounter text
) ON COMMIT DROP;
INSERT INTO hb_draft VALUES
 ('@A@',1,1,-55,'checked_in','@X@'),
 ('@B@',1,2,0,'checked_in','@Y@'),
 ('@C@',2,1,0,'checked_in','@Z@'),
 ('@D@',1,2,-1440,'done','@W@'),
 ('@E@',2,2,-35,'checked_in',NULL),
 ('@F@',1,1,1440,'confirmed',NULL);
WITH staff AS (SELECT id,row_number() OVER (ORDER BY id) AS nr FROM gnuhealth_healthprofessional WHERE active)
INSERT INTO gnuhealth_appointment
 (name,patient,healthprof,institution,appointment_type,visit_type,state,
 appointment_date,appointment_date_end,checked_in_date)
SELECT '@P@-A'||d.slot,p.id,s.id,(SELECT min(id) FROM gnuhealth_institution),
 'outpatient','new',d.kind,
 TIMESTAMP '@T@'+(delta-5)*INTERVAL '1 minute', TIMESTAMP '@T@'+(delta+20)*INTERVAL '1 minute',
 CASE WHEN kind<>'confirmed' THEN TIMESTAMP '@T@'+(delta-9)*INTERVAL '1 minute' END
FROM hb_draft d JOIN staff s ON s.nr=d.doctor
 JOIN party_party a ON a.code='@P@-P'||d.person
 JOIN gnuhealth_patient p ON p.party=a.id ORDER BY d.slot;
INSERT INTO gnuhealth_patient_evaluation
 (code,appointment,patient,institution,healthprof,visit_type,evaluation_type,state,
  evaluation_start,evaluation_endtime,create_date,write_date,signed_by,discharge_reason,
  chief_complaint,present_illness,evaluation_summary,directions)
SELECT '@P@-V'||encounter,a.id,a.patient,a.institution,a.healthprof,'new','outpatient',
 CASE WHEN kind='done' THEN 'done' ELSE 'in_progress' END,
 TIMESTAMP '@T@'+delta*INTERVAL '1 minute',
 CASE WHEN kind='done' THEN TIMESTAMP '@T@'+(delta+15)*INTERVAL '1 minute' END,
 TIMESTAMP '@T@'+(delta+1)*INTERVAL '1 minute',
 TIMESTAMP '@T@'+(delta+15)*INTERVAL '1 minute',
 CASE WHEN kind='done' THEN a.healthprof END,'home',
 '模拟主诉 @P@ '||encounter, '模拟现病史 @P@ '||encounter,
 '模拟查体 @P@ '||encounter, '模拟计划 @P@ '||encounter
FROM hb_draft d JOIN gnuhealth_appointment a ON a.name='@P@-A'||d.slot
WHERE encounter IS NOT NULL ORDER BY encounter;
COMMIT;
