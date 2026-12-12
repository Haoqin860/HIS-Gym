-- Setup for one disposable copy. There are no files or clinical images.
BEGIN;
INSERT INTO party_party(code, name, is_patient, is_person, active)
VALUES ('@P@-P1','Synthetic imaging pair @P@',TRUE,TRUE,TRUE),
       ('@P@-P2','Synthetic imaging pair @P@',TRUE,TRUE,TRUE);
INSERT INTO gnuhealth_patient(party, active)
SELECT id,TRUE FROM party_party WHERE code IN ('@P@-P1','@P@-P2');

INSERT INTO product_template(name,code,default_uom,type,active)
SELECT '@P@-Product-'||x,'@P@-Product-'||x,(SELECT min(id) FROM product_uom WHERE active),'service',TRUE
FROM (VALUES ('A'), ('B')) AS v(x);
INSERT INTO product_product(template,code,active)
SELECT id,code,TRUE FROM product_template WHERE code IN ('@P@-Product-A','@P@-Product-B');
INSERT INTO gnuhealth_imaging_test_type(code,name) VALUES ('@P@-T','@P@-Group');
INSERT INTO gnuhealth_imaging_test(code,name,product,test_type,active)
SELECT '@P@-Study-'||right(p.code,1), '@P@-Study-'||right(p.code,1), p.id, t.id, TRUE
FROM product_product p CROSS JOIN gnuhealth_imaging_test_type t
WHERE p.code IN ('@P@-Product-A','@P@-Product-B') AND t.code='@P@-T';

-- A prior study, two lines on one order, a namesake, a newer pending request.
CREATE TEMP TABLE demo_imaging (
    person integer, study text, order_id text, suffix text,
    minutes integer, accession text, text_field text
) ON COMMIT DROP;
INSERT INTO demo_imaging VALUES
 (1,'A','11','01-01',-1440,'018','prior'),
 (1,'A','12','02-@LINE@',0,'@ACCESS@','selected'),
 (1,'B','12','02-@OTHER@',0,'@NEAR@','other-line'),
 (2,'A','21','01-01',0,'180','namesake'),
 (1,'A','13','01-01',1440,NULL,NULL);
INSERT INTO gnuhealth_imaging_test_request
    (patient, date, requested_test, doctor, state, request, request_line, urgent)
SELECT p.id, TIMESTAMP '2030-11-@DAY@ 23:43:00' + s.minutes * INTERVAL '1 minute',
    t.id, (SELECT min(id) FROM gnuhealth_healthprofessional WHERE active),
    CASE WHEN s.accession IS NULL THEN 'requested' ELSE 'done' END,
    '@P@-O-'||s.order_id, '@P@-O-'||s.order_id||'-'||s.suffix, FALSE
FROM demo_imaging s
JOIN party_party a ON a.code='@P@-P'||s.person
JOIN gnuhealth_patient p ON p.party=a.id
JOIN gnuhealth_imaging_test t ON t.code='@P@-Study-'||s.study;
INSERT INTO gnuhealth_imaging_test_result
 (patient, number, date, request_date, requested_test, request, "order", doctor, comment, report_style)
SELECT r.patient,'@P@-R-'||s.accession,r.date+INTERVAL '30 minutes',r.date,
       r.requested_test,r.id,r.request,r.doctor,'@P@-Text-'||s.text_field,'no_images'
FROM demo_imaging s
JOIN gnuhealth_imaging_test_request r ON r.request_line='@P@-O-'||s.order_id||'-'||s.suffix
WHERE s.accession IS NOT NULL;
COMMIT;
