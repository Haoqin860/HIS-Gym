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
 WHERE g.name='@GROUP@' AND m.model IN ('gnuhealth.institution','gnuhealth.hospital.ward','gnuhealth.hospital.unit','gnuhealth.hospital.bed');

-- Two organizations share ward and unit display names. Only local membership
-- disambiguates them. The second ward in each is a reverse-index distractor.
INSERT INTO party_party(code,name,is_person,is_institution,active)
 VALUES ('@P@PA','North @P@',FALSE,TRUE,TRUE),('@P@PB','South @P@',FALSE,TRUE,TRUE);
INSERT INTO gnuhealth_institution(code,party,institution_type,public_level)
 SELECT '@P@' || right(code,1),id,'hospital','public'
 FROM party_party WHERE code IN ('@P@PA','@P@PB') ORDER BY code;
INSERT INTO gnuhealth_hospital_unit(name,code,institution)
 SELECT '@P@Care ' || q.n,'@P@' || CASE WHEN i.code='@P@A' THEN '@LEFT@' ELSE '@RIGHT@' END || q.n,i.id
 FROM gnuhealth_institution i CROSS JOIN (VALUES ('1'),('2')) q(n)
 WHERE i.code IN ('@P@A','@P@B') ORDER BY i.code,q.n;
INSERT INTO gnuhealth_hospital_ward(name,institution,unit,gender,state,number_of_beds)
 SELECT '@P@Ward ' || right(u.code,1),u.institution,u.id,'unisex','beds_available',2
 FROM gnuhealth_hospital_unit u WHERE u.code LIKE '@P@%' ORDER BY u.id;
CREATE TEMP TABLE places ON COMMIT DROP AS
 SELECT w.id AS ward,w.institution,u.code || '-' || q.n AS service,
        '@P@' || right(u.code,1) || '0' || q.n AS label,
        CASE WHEN q.n='1' THEN 'free' WHEN right(u.code,1)='1'
             THEN 'to_clean' ELSE 'na' END AS state
 FROM gnuhealth_hospital_ward w JOIN gnuhealth_hospital_unit u ON w.unit=u.id
 CROSS JOIN (VALUES ('1'),('2')) q(n) WHERE u.code LIKE '@P@%';
INSERT INTO product_template(name,code,default_uom,type,active)
 SELECT label,service,(SELECT min(id) FROM product_uom WHERE active),'service',TRUE
 FROM places ORDER BY service;
INSERT INTO product_product(template,code,is_bed,active)
 SELECT id,code,TRUE,TRUE FROM product_template WHERE code LIKE '@P@%' ORDER BY code;
INSERT INTO gnuhealth_hospital_bed(product,institution,ward,bed_type,state)
 SELECT p.id,q.institution,q.ward,'gatch',q.state FROM places q
 JOIN product_product p ON p.code=q.service AND p.active AND p.is_bed ORDER BY q.service;
COMMIT;
