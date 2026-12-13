-- Seed an isolated copy before any role session. Never change existing users' grants.
BEGIN;
INSERT INTO res_group(name,active) VALUES ('@GROUP@',TRUE);
INSERT INTO res_user(name,login,active,menu,language)
 SELECT '@GROUP@','@LOGIN@',TRUE,menu,language FROM res_user WHERE login='dxqa_front' AND active;
INSERT INTO "res_user-res_group" ("user","group")
 SELECT u.id,g.id FROM res_user u CROSS JOIN res_group g
 WHERE u.login='@LOGIN@' AND g.name='@GROUP@';
INSERT INTO ir_model_access(model,"group",active,perm_read,perm_create,perm_write,perm_delete)
 SELECT m.id,g.id,TRUE,TRUE,FALSE,FALSE,FALSE FROM ir_model m CROSS JOIN res_group g
 WHERE g.name='@GROUP@' AND m.model IN ('gnuhealth.imaging.test','gnuhealth.imaging.test.type');

INSERT INTO party_party(code,name,is_patient,is_person,active)
 VALUES ('@P@-P1','Synthetic imaging pair @P@',TRUE,TRUE,TRUE),
        ('@P@-P2','Synthetic imaging pair @P@',TRUE,TRUE,TRUE);
INSERT INTO gnuhealth_patient(party,active)
 SELECT id,TRUE FROM party_party WHERE code IN ('@P@-P1','@P@-P2');

-- The C study is retired but its billing product remains active.
INSERT INTO product_template(name,code,default_uom,type,active)
 SELECT '@P@-Product-'||x,'@P@-Product-'||x,(SELECT min(id) FROM product_uom WHERE active),'service',TRUE
 FROM (VALUES ('A'), ('B'), ('C')) AS v(x);
INSERT INTO product_product(template,code,active)
 SELECT id,code,TRUE FROM product_template WHERE code IN ('@P@-Product-A','@P@-Product-B','@P@-Product-C');
INSERT INTO gnuhealth_imaging_test_type(code,name) VALUES
 ('@P@-T-017','@P@ Series 17'), ('@P@-T-071','@P@ Series 71');
INSERT INTO gnuhealth_imaging_test(code,name,product,test_type,active)
 SELECT '@P@-S-'||v.s,'@P@ Study '||v.s,p.id,t.id,v.enabled
 FROM (VALUES ('017','B','017',TRUE),('071','A','071',TRUE),('107','C','071',FALSE))
 AS v(s,product_code,category,enabled)
 JOIN product_product p ON p.code='@P@-Product-'||v.product_code
 JOIN gnuhealth_imaging_test_type t ON t.code='@P@-T-'||v.category ORDER BY v.s;

-- Closely timed alternatives. One order has different states on its two lines.
CREATE TEMP TABLE review_lines (
    person integer, study text, order_id text, suffix text, minutes integer, accession text
) ON COMMIT DROP;
INSERT INTO review_lines VALUES
 (1,'017','11','01-01',-1440,'018'),
 (1,'017','12','02-@LINE@',0,'@ACCESS@'),
 (1,'071','12','02-@OTHER@',0,NULL),
 (2,'017','21','01-01',0,'180'),
 (1,'017','13','01-01',1440,NULL);
INSERT INTO gnuhealth_imaging_test_request
 (patient,date,requested_test,doctor,state,request,request_line,urgent)
 SELECT p.id,TIMESTAMP '2030-11-@DAY@ 23:43:00'+s.minutes*INTERVAL '1 minute',
 t.id,(SELECT min(id) FROM gnuhealth_healthprofessional WHERE active),
 CASE WHEN s.accession IS NULL THEN 'requested' ELSE 'done' END,
 '@P@-O-'||s.order_id,'@P@-O-'||s.order_id||'-'||s.suffix,FALSE
 FROM review_lines s
 JOIN party_party a ON a.code='@P@-P'||s.person
 JOIN gnuhealth_patient p ON p.party=a.id
 JOIN gnuhealth_imaging_test t ON t.code='@P@-S-'||s.study;
INSERT INTO gnuhealth_imaging_test_result
 (patient,number,date,request_date,requested_test,request,"order",doctor,comment,report_style)
 SELECT r.patient,'@P@-R-'||s.accession,r.date+INTERVAL '30 minutes',r.date,
 r.requested_test,r.id,r.request,r.doctor,'Synthetic placeholder','no_images'
 FROM review_lines s
 JOIN gnuhealth_imaging_test_request r ON r.request_line='@P@-O-'||s.order_id||'-'||s.suffix
 WHERE s.accession IS NOT NULL;
COMMIT;
