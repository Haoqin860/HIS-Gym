<a id="index"></a>

# HIS-Hub · Task index / 任务索引

[Overview](../README.md) · [中文首页](../README.zh-CN.md) · [CSV](../hishub/data/tasks.csv) · [Assignments](../hishub/data/conditions.csv) · [Scoring](scoring.md)

**500 tasks · 12 categories · 73 workflows · 54 virtual hospitals · 1,856 conditions**

English titles are navigation aids. The original Chinese task IDs and titles are preserved. The level is a design label. Sites count distinct hospitals. Runs count planned conditions, including variants at a site. Each task contributes 1/500 of the primary score.

中文题目及编号沿用原题库，英文题名供检索。难度为设计初标。院数按虚拟医院去重，条件数包含院内变体。每道题在主指标中占 1/500。原生后台包括原生界面和连接该后台的岗位工作台。

| Category / 分类 | Workflows / 流程 | Tasks / 题数 | Runs / 条件 |
| --- | ---: | ---: | ---: |
| [A · Identity & registration / 患者身份、挂号与门诊流转](#cat-a) | 7 | 44 | 569 |
| [B · Inpatient care / 住院与床位流转](#cat-b) | 3 | 25 | 88 |
| [C · Records & referrals / 病历文书、转诊与交接](#cat-c) | 6 | 33 | 129 |
| [D · Nursing / 护理与床旁监护](#cat-d) | 6 | 27 | 127 |
| [E · Lab & pathology / 检验、标本与病理](#cat-e) | 5 | 35 | 150 |
| [F · Imaging & surgery / 影像、手术与医技](#cat-f) | 7 | 38 | 95 |
| [G · Orders & pharmacy / 医嘱、临床药学与发药](#cat-g) | 5 | 35 | 113 |
| [H · Specialty care / 专科、康复与慢病随访](#cat-h) | 7 | 53 | 68 |
| [I · Public health / 预防保健与公共卫生](#cat-i) | 5 | 32 | 63 |
| [J · Billing & insurance / 收费、结算与医保](#cat-j) | 9 | 89 | 132 |
| [K · Inventory & equipment / 采购、库存与设备资产](#cat-k) | 6 | 34 | 106 |
| [L · Hospital operations / 院务运营、统计与主数据](#cat-l) | 7 | 55 | 216 |

<a id="cat-a"></a>

## A · Identity, registration & outpatient flow / 患者身份、挂号与门诊流转

**44 tasks** · 7 workflows · 569 conditions

### A01 · 患者主档、身份消歧与家属关系 (11)

Patient identity, duplicate records and family links

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-GH-FDBDB10D` | 登记有明确有效期的曾用名<br>Record a former name with a defined validity period | D1 | 6 | 6 | Native |
| `EXP-MH-7C5CC6AD` | 把已查明身份的急诊临时患者并入正式档案<br>Merge a temporary emergency record into the identified patient's chart | D1 | 1 | 1 | Extension |
| `S017` | 同名候选重复档案的人工复核分流<br>Route possible duplicate records with matching names for manual review | D2 | 18 | 91 | Native |
| `UT-3972D48426CE` | 核对就诊与患者主档归属<br>Check that the encounter belongs to the correct patient record | D2 | 54 | 56 | Native |
| `UT-3E7D1B7FE5A3` | 更正患者联系方式<br>Correct a patient's contact details | D2 | 54 | 67 | Native |
| `UT-6DABE8F74BE6` | 办理患者身份登记<br>Register a patient's identity | D2 | 12 | 12 | Native |
| `UT-985C07BB22FD` | 核对家属档案关系<br>Verify a family link between patient records | D2 | 2 | 2 | Native |
| `UT-A5DB6DA14A0C` | 补录患者身份号码<br>Add a missing patient ID number | D1 | 18 | 18 | Native |
| `UT-B1590A46C8F3` | 作废误录家属关系<br>Void a family link entered in error | D2 | 2 | 2 | Native |
| `UT-C1BF64E97540` | 建立家属档案关系<br>Link two family members' records | D2 | 1 | 1 | Native |
| `UT-E306548A4C97` | 核对患者身份与档案资料<br>Verify a patient's identity and chart details | D2 | 54 | 91 | Native |

### A02 · 急诊建档与分诊 (3)

Emergency registration and triage

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-MH-28442D48` | 发布一档带复评时限的分诊级别<br>Publish a triage level with a reassessment deadline | D1 | 1 | 1 | Extension |
| `EXP-MH-6DF104DE` | 为身份未明的急诊到院者建立临时身份及急诊记录<br>Create a temporary ID and emergency visit for an unidentified arrival | D2 | 1 | 1 | Extension |
| `EXP-MH-88B1A63A` | 登记已由分诊人员判定的急诊分级<br>Record the emergency triage level assigned by staff | D1 | 1 | 1 | Extension |

### A03 · 门诊预约、到诊与失约 (9)

Outpatient appointments, arrivals and no-shows

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `N01` | 核对同一患者在同一时段的两位医生预约冲突<br>Check for a scheduling conflict involving one patient and two doctors | D2 | 6 | 6 | Native |
| `S013` | 把远程预诊问卷归入正确预约<br>Attach a remote intake questionnaire to the right appointment | D2 | 1 | 1 | Extension |
| `UT-1FE15FC9FFBE` | 确认既有门诊预约<br>Confirm an existing outpatient appointment | D1 | 6 | 6 | Native |
| `UT-25466A1D0886` | 建立门诊预约<br>Book an outpatient appointment | D2 | 12 | 12 | Native |
| `UT-4FB7D7614CA0` | 登记预约失约<br>Mark an appointment as a no-show | D1 | 6 | 6 | Native |
| `UT-5E87757DC5AF` | 调整原门诊预约时间<br>Reschedule an existing outpatient appointment | D2 | 18 | 18 | Native |
| `UT-794CE746A34A` | 取消既有门诊预约<br>Cancel an existing outpatient appointment | D1 | 12 | 12 | Native |
| `UT-7DD8F106612D` | 核对预约与有效时段<br>Verify a booking and its valid time slot | D2 | 12 | 12 | Native |
| `UT-C43AFB7C36CF` | 登记预约到诊<br>Check in a patient for an appointment | D1 | 6 | 6 | Native |

### A04 · 复诊计划与替代预约 (5)

Follow-up plans and replacement bookings

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `UT-2E39B1C6BAF4` | 移除独立复诊计划<br>Remove a standalone follow-up plan | D1 | 6 | 6 | Native |
| `UT-ABF2FE3CC452` | 查阅独立复诊计划<br>Look up a standalone follow-up plan | D2 | 6 | 6 | Native |
| `UT-BB2AA9E31579` | 调整独立复诊计划日期<br>Change the date of a standalone follow-up plan | D2 | 6 | 6 | Native |
| `UT-BBA941D1E9E1` | 登记独立复诊计划<br>Register a standalone follow-up plan | D1 | 6 | 6 | Native |
| `UT-F9B77BD9A8B2` | 取消原预约并登记替代复诊<br>Cancel a booking and register a replacement follow-up | D3 | 1 | 1 | Native |

### A05 · 排班、号源与停诊 (5)

Clinic schedules, slots and closures

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `UT-20DA964E3AA0` | 执行停诊预约处置方案<br>Apply the plan for bookings affected by a clinic closure | D1 | 6 | 6 | Native |
| `UT-493B23155A77` | 预览停诊影响<br>Preview the impact of a clinic closure | D1 | 6 | 6 | Native |
| `UT-86C749EB061E` | 核查排班剩余号源<br>Check remaining appointment slots | D2 | 6 | 6 | Native |
| `UT-DEF5F88A8475` | 调整门诊排班可预约状态<br>Change whether a clinic session accepts bookings | D2 | 6 | 6 | Native |
| `UT-F5E5A1D1D389` | 发布医生门诊排班与号源<br>Publish a doctor's clinic schedule and available slots | D1 | 6 | 6 | Native |

### A06 · 挂号、签到与候诊队列 (6)

Registration, check-in and waiting queues

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `UT-40FF6F196100` | 办理门诊退号<br>Cancel an outpatient registration | D2 | 6 | 6 | Native |
| `UT-46E7BA5EE17B` | 呼叫候诊队列项<br>Call the next specified entry in the waiting queue | D1 | 6 | 6 | Native |
| `UT-532D3156AE60` | 办理门诊挂号并结算挂号费<br>Register an outpatient and collect the registration fee | D2 | 6 | 6 | Native |
| `UT-6381A527F99A` | 接收已叫号门诊患者<br>Receive a patient after their queue number is called | D1 | 6 | 6 | Native |
| `UT-7AB3D8F31772` | 核对门诊挂号与付款状态<br>Verify outpatient registration and payment status | D2 | 6 | 6 | Native |
| `UT-A93357840146` | 办理门诊挂号签到入队<br>Check in a registered outpatient and add them to the queue | D2 | 5 | 5 | Native |

### A07 · 门诊接诊工作台与就诊流转 (5)

Consultation desk and encounter flow

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `UT-593A49862951` | 作废误登门诊就诊<br>Void an outpatient encounter entered in error | D2 | 8 | 8 | Native |
| `UT-72E2286EA820` | 从预约定位接诊工作台<br>Find the consultation workspace from an appointment | D1 | 18 | 18 | Native |
| `UT-78E31350A140` | 核对门诊就诊历史<br>Check outpatient visit history | D2 | 12 | 12 | Native |
| `UT-F2EF1003B4B6` | 登记门诊就诊<br>Register an outpatient encounter | D1 | 5 | 5 | Native |
| `UT-FD6A6D6E5A3B` | 结束门诊就诊<br>Close an outpatient encounter | D1 | 7 | 7 | Native |

[Back to categories / 返回分类](#index)

<a id="cat-b"></a>

## B · Admissions & bed management / 住院与床位流转

**25 tasks** · 3 workflows · 88 conditions

### B01 · 入院申请与住院登记 (7)

Admission requests and registration

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-CC-A79ED33C` | 按批准理由变更本次住院类别<br>Change the admission category for an approved reason | D1 | 1 | 1 | Native |
| `UT-1E94B841A585` | 核对指定住院登记<br>Verify a specific inpatient registration | D2 | 6 | 6 | Native |
| `UT-86354FC5C686` | 取消未办理的入院申请<br>Cancel an unprocessed admission request | D2 | 5 | 5 | Native |
| `UT-8A95D41FDFE3` | 办理住院登记<br>Register an inpatient admission | D2 | 5 | 5 | Native |
| `UT-9C963F2FDE9F` | 更正住院登记病区<br>Correct the ward on an admission record | D2 | 2 | 2 | Native |
| `UT-A257FB318E93` | 提交入院申请<br>Submit an admission request | D1 | 5 | 5 | Native |
| `UT-D86362821E5A` | 取消保留床位的住院登记<br>Cancel an admission with a reserved bed | D1 | 1 | 1 | Native |

### B02 · 分床、转床与床位释放 (10)

Bed assignment, transfer and release

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-CC-21A25CB3` | 登记陪护人员的独立占房关系<br>Record separate room occupancy for an accompanying caregiver | D1 | 1 | 1 | Native |
| `L06` | 复核转病区的三段记录<br>Review all three records of a ward transfer | D3 | 1 | 1 | Extension |
| `UT-0CDE7818807B` | 清洁后释放出院床<br>Release a discharged patient's bed after cleaning | D1 | 1 | 1 | Native |
| `UT-182EED40F2FC` | 核验患者接诊住院与床位的完整关系<br>Verify the links between patient, encounter, admission and bed | D2 | 6 | 6 | Native |
| `UT-2D6EC2C0D805` | 更正历史退床时间<br>Correct a historical bed release time | D2 | 1 | 1 | Native |
| `UT-5EE0340C80CD` | 核对住院床位流转历史<br>Verify the bed history of an admission | D2 | 12 | 12 | Native |
| `UT-99CA2E6E4EF0` | 核对病区全部床位占用<br>Check all bed occupancy in a ward | D2 | 12 | 12 | Native |
| `UT-9FB4E0560BCA` | 首次接收入院并分床<br>Receive a new inpatient and assign a bed | D1 | 5 | 5 | Native |
| `UT-B08396F985B6` | 办理同次住院转床<br>Transfer a patient between beds during one admission | D2 | 5 | 5 | Native |
| `UT-DAB5E19BFBEC` | 释放住院当前床位<br>Release the inpatient's current bed | D1 | 1 | 1 | Native |

### B03 · 出院医嘱、阶段确认与离院 (8)

Discharge orders, confirmation and departure

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `UT-16DCC272062F` | 办理患者实际离院<br>Record the patient's physical departure | D2 | 1 | 1 | Native |
| `UT-29643E26EA59` | 办理病区出院<br>Process a ward discharge | D2 | 4 | 4 | Native |
| `UT-4659D706824C` | 撤回出院阶段确认<br>Withdraw a discharge stage confirmation | D3 | 1 | 1 | Native |
| `UT-51D7FDA9CED8` | 核对出院阶段确认与编辑锁<br>Verify discharge confirmation and the edit lock | D2 | 1 | 1 | Native |
| `UT-791BAE347839` | 签发出院医嘱<br>Issue a discharge order | D2 | 1 | 1 | Native |
| `UT-7EF8BE1C5629` | 护士核对已签发出院医嘱<br>Verify a signed discharge order as a nurse | D2 | 6 | 6 | Native |
| `UT-8869F6EDB817` | 撤回误录病区出院<br>Reverse a ward discharge entered in error | D3 | 3 | 3 | Native |
| `UT-A0DE217A1A62` | 确认临床出院<br>Confirm clinical discharge | D1 | 1 | 1 | Native |

[Back to categories / 返回分类](#index)

<a id="cat-c"></a>

## C · Clinical notes, referrals & handoffs / 病历文书、转诊与交接

**33 tasks** · 6 workflows · 129 conditions

### C01 · 接诊记录、诊断与文书创建 (5)

Encounter notes, diagnoses and document creation

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `UT-7BED2B36EDA3` | 记录给定接诊诊断<br>Record a supplied diagnosis for an encounter | D1 | 8 | 8 | Native |
| `UT-AE1BBAEEC438` | 记录就诊临床正文<br>Enter the clinical narrative for an encounter | D1 | 12 | 12 | Native |
| `UT-B834B0C6FEC5` | 移除误录的独立门诊接诊记录<br>Remove an incorrect standalone outpatient note | D1 | 1 | 1 | Native |
| `UT-F482CED7ED20` | 建立临床文书草稿或首版<br>Create a clinical document draft or first version | D2 | 5 | 5 | Native |
| `UT-F92DDD1EC519` | 登记正式门诊接诊记录<br>Register a formal outpatient consultation note | D1 | 6 | 6 | Native |

### C02 · 文书核对、版本与纠错 (7)

Document review, versioning and correction

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `UT-2691B9130A9C` | 核对未归档临床文书内容<br>Check the contents of an unarchived clinical document | D2 | 12 | 12 | Native |
| `UT-5667B6541E5B` | 比对归档文书版本<br>Compare versions of an archived document | D1 | 6 | 6 | Native |
| `UT-5D9CFD5F1E02` | 修订已保存临床文书<br>Revise a saved clinical document | D1 | 6 | 6 | Native |
| `UT-640FE574E5A6` | 更正未签署临床草稿<br>Correct an unsigned clinical draft | D2 | 5 | 5 | Native |
| `UT-644A8448F72F` | 作废误录临床文书<br>Void a clinical document entered in error | D2 | 13 | 13 | Native |
| `UT-B48B8DDBCC53` | 核对有效临床正文及来源<br>Verify the active clinical narrative and its source | D3 | 6 | 6 | Native |
| `UT-FC064B43B645` | 检查文书结构完整性<br>Check a document for structural completeness | D1 | 5 | 5 | Native |

### C03 · 纸质病历、附件与患者同意 (6)

Paper charts, attachments and consent

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-CC-911A1EE8` | 将已签纸质住院材料归入原住院附件<br>Attach signed paper forms to the original admission | D1 | 1 | 1 | Native |
| `EXP-OH-8E1090B5` | 按原始签署资料同步患者的两项同意标志<br>Sync two patient consent flags from signed documents | D1 | 1 | 1 | Native |
| `UT-1D2FD80E80FA` | 办理纸质病历借出<br>Check out a paper chart | D2 | 1 | 1 | Native |
| `UT-9FF3898C44E8` | 核对纸质病历存放索引<br>Verify the location index for a paper chart | D2 | 1 | 1 | Native |
| `UT-D32C01E7E96A` | 登记借出病历遗失<br>Report a checked-out chart as lost | D1 | 1 | 1 | Native |
| `UT-F895EC439F1D` | 办理纸质病历归还<br>Return a paper chart | D2 | 1 | 1 | Native |

### C04 · 病案首页、质控与归档 (6)

Chart cover sheets, quality review and archiving

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `UT-05DD59A5A0A8` | 补齐病案首页主诊断<br>Complete the principal diagnosis on the chart cover sheet | D1 | 6 | 6 | Native |
| `UT-0C45F03F662A` | 导出归档病案首页<br>Export the cover sheet of an archived chart | D1 | 1 | 1 | Native |
| `UT-A33DE3A45FBB` | 提交单份文书归档审批<br>Submit one document for archival approval | D2 | 5 | 5 | Native |
| `UT-ABF487894D1C` | 关闭病案质控缺陷<br>Close a medical record quality issue | D1 | 6 | 6 | Native |
| `UT-BE69BB64420F` | 审批单份病历文书归档<br>Approve archival of a single chart document | D2 | 5 | 5 | Native |
| `UT-F61AB7660BB7` | 审批完整病案归档<br>Approve archival of a complete chart | D2 | 6 | 6 | Native |

### C05 · 院际转诊与回转 (5)

Interhospital and return referrals

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `S002` | 汇总多次门诊证据并草拟转诊函<br>Summarize evidence from multiple visits and draft a referral letter | D3 | 1 | 1 | Extension |
| `UT-915E6754C9B4` | 源院核对转诊回转<br>Verify a return referral at the originating hospital | D2 | 1 | 1 | Native |
| `UT-A95A8D01C008` | 发送院际转诊单<br>Send an interhospital referral | D3 | 1 | 1 | Native |
| `UT-B2FD686478DD` | 接收院核对外院转诊<br>Verify an external referral at the receiving hospital | D2 | 1 | 1 | Native |
| `UT-C71BEB176527` | 向源院发送临床回转文书<br>Send the clinical return note to the referring hospital | D1 | 1 | 1 | Native |

### C06 · 出院小结与证据交接 (4)

Discharge summaries and evidence handoffs

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `L03` | 逐项查证交班草稿中的断言<br>Verify each claim in a draft handoff | D3 | 1 | 1 | Extension |
| `L05` | 交接出院时仍待返回的申请<br>Hand over orders with results still pending at discharge | D3 | 1 | 1 | Extension |
| `S007` | 形成含待回报项目的出院交接<br>Prepare a discharge handoff that includes pending results | D3 | 1 | 1 | Extension |
| `UT-420E7212B292` | 保存临床出院小结草稿<br>Save a draft clinical discharge summary | D1 | 1 | 1 | Native |

[Back to categories / 返回分类](#index)

<a id="cat-d"></a>

## D · Nursing & bedside monitoring / 护理与床旁监护

**27 tasks** · 6 workflows · 127 conditions

### D01 · 重症护理与呼吸支持 (3)

Intensive care and respiratory support

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-GH-0C510FE1` | 在原住院下登记进入重症监护单元<br>Record an ICU admission under the existing hospital stay | D1 | 1 | 1 | Native |
| `EXP-GH-DCE9DE9F` | 记录已完成的机械通气支持时段<br>Record a completed period of mechanical ventilation | D1 | 1 | 1 | Native |
| `EXP-GH-F8610417` | 结束重症单元留观并保留住院<br>End ICU observation while keeping the inpatient stay open | D1 | 1 | 1 | Native |

### D02 · 治疗膳食与供餐 (3)

Therapeutic diets and meals

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-GH-5A8A4FD9` | 结清已实际供餐的住院餐单<br>Settle charges for meals served during an admission | D1 | 1 | 1 | Native |
| `EXP-GH-D915788E` | 按已确认膳食安排生成病区餐单<br>Generate a ward meal list from confirmed diet plans | D1 | 1 | 1 | Native |
| `EXP-GH-E7766D08` | 将医师确认的治疗膳食指示绑定至本次住院<br>Link a physician-approved therapeutic diet to the current admission | D1 | 1 | 1 | Native |

### D03 · 护理计划、巡视与工单 (7)

Nursing plans, rounds and work orders

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-GH-1D9163F7` | 结束并签署一次日间护理服务<br>Close and sign a day care nursing visit | D1 | 1 | 1 | Native |
| `EXP-GH-6309DA73` | 签结一轮结构化病区巡视<br>Sign off on a round of structured ward checks | D1 | 1 | 1 | Native |
| `EXP-MH-2F9A260F` | 按结束指示关闭仍在执行的护理计划<br>Close an active nursing plan under an end-of-care instruction | D1 | 1 | 1 | Extension |
| `EXP-MH-9D2D5219` | 按已确认的处置模板派发关联的前后护理任务<br>Dispatch linked pre- and post-procedure nursing tasks from a confirmed template | D2 | 1 | 1 | Native |
| `EXP-MH-A0F8E546` | 建立可派发的围术期护理核查清单模板<br>Create a reusable perioperative nursing checklist for assignment | D2 | 1 | 1 | Native |
| `EXP-MH-C216C552` | 建立带护理目标的单次住院护理计划<br>Create a nursing plan with goals for one admission | D2 | 1 | 1 | Extension |
| `EXP-MH-D485A3DF` | 核销一项已完成的护理工单<br>Close a completed nursing work order | D1 | 1 | 1 | Native |

### D04 · 床旁测量、生命体征及皮试 (7)

Bedside measurements, vital signs and skin tests

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `OHX-4f0fc8ac3c71` | 作废误绑定的门诊皮试记录<br>Void an outpatient skin test linked to the wrong record | D2 | 1 | 1 | Native |
| `OHX-d198ae33bce5` | 登记门诊皮试观察结果<br>Enter the observation from an outpatient skin test | D1 | 1 | 1 | Native |
| `UT-1262618EB7AA` | 录入给定生命体征<br>Record supplied vital signs | D1 | 6 | 6 | Native |
| `UT-2E26B565AD1F` | 更正既有生命体征<br>Correct existing vital signs | D2 | 11 | 11 | Native |
| `UT-37BF28675623` | 作废误录的单项生命体征<br>Void a single vital sign entered in error | D2 | 4 | 4 | Native |
| `UT-388BA2202412` | 核对单次体征完整性<br>Check that a set of vital signs is complete | D2 | 53 | 65 | Native |
| `UT-C01D2F4767A4` | 移除误录的患者级测量组<br>Remove a patient measurement set entered in error | D1 | 6 | 6 | Native |

### D05 · 液体出入量记录与复核 (3)

Fluid intake and output

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `L02` | 复算一个白班的液体出入量<br>Recalculate fluid balance for a day shift | D3 | 1 | 1 | Extension |
| `UT-98A277121649` | 记录护理出入量<br>Record fluid intake and output | D1 | 5 | 5 | Native |
| `UT-B8DF94F49B4A` | 核验护理出入量与签名<br>Verify fluid intake, output and signatures | D3 | 6 | 6 | Native |

### D06 · 护理记录、跨区及出院交班 (4)

Nursing notes and handoffs

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-MH-0BA809D3` | 由接班人签收已发出的床旁交接<br>Acknowledge a bedside handoff as the incoming nurse | D3 | 1 | 1 | Extension |
| `S015` | 跨病区交接未完成事项<br>Hand over unfinished work between wards | D4 | 1 | 1 | Extension |
| `UT-03C74A46A4F5` | 确认护理出院交班<br>Confirm a nursing handoff at discharge | D3 | 1 | 1 | Native |
| `UT-631B6656A0AC` | 保存护理交接文字<br>Save the narrative for a nursing handoff | D1 | 5 | 5 | Native |

[Back to categories / 返回分类](#index)

<a id="cat-e"></a>

## E · Laboratory, specimens & pathology / 检验、标本与病理

**35 tasks** · 5 workflows · 150 conditions

### E01 · 检验配置、标本字典和设备 (5)

Lab setup, specimen types and instruments

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-CC-10C6A865` | 编排实验室工作单的报告栏位<br>Arrange reporting fields on a lab worksheet | D1 | 1 | 1 | Native |
| `EXP-CC-CDE48529` | 维护结构化检验结果的允许值集合<br>Maintain allowed values for structured lab results | D1 | 1 | 1 | Native |
| `OHX-6ec22a9efd44` | 停用不再接单的检验设备<br>Deactivate an instrument that no longer accepts orders | D1 | 1 | 1 | Native |
| `OHX-a413ff11b5f4` | 发布可供开单选取的标本类型<br>Publish a specimen type for order entry | D1 | 1 | 1 | Native |
| `OHX-a8e6ff2047bc` | 配置检验项目共管采集规则<br>Configure tube sharing for laboratory tests | D1 | 1 | 1 | Native |

### E02 · 检验开单、执行及申请核对 (11)

Lab orders, performance and verification

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `N02` | 核对同一检验申请中尚未生成结果的检项<br>Identify tests without results within a single lab order | D2 | 12 | 12 | Native |
| `UT-00B1C6A6199A` | 作废误录检验申请<br>Void a lab order entered in error | D2 | 1 | 1 | Native |
| `UT-0CD0C38F0265` | 更正未发送检验申请草稿<br>Correct an unsent lab order draft | D2 | 1 | 1 | Native |
| `UT-0D8599A22766` | 撤回本人检验申请签发<br>Withdraw the signature from one's own lab order | D3 | 4 | 4 | Native |
| `UT-0FB1C90013E7` | 核对已登记检验申请<br>Verify a registered lab order | D2 | 6 | 6 | Native |
| `UT-14736B91749C` | 登记已签收检验申请的执行<br>Record performance of an accepted lab order | D1 | 6 | 6 | Extension |
| `UT-38EE39985DC3` | 停止既有检验申请<br>Stop an existing lab order | D1 | 2 | 2 | Native |
| `UT-7852CF3FA5F0` | 护士校对检验申请<br>Check a lab order as a nurse | D1 | 4 | 4 | Native |
| `UT-A0835ADD8183` | 开立给定检验申请<br>Place a specified lab order | D1 | 5 | 5 | Native |
| `UT-DA9885D598EA` | 建立待接单的检验草稿<br>Create a draft lab order awaiting acceptance | D2 | 6 | 6 | Native |
| `UT-F48E59E0245B` | 调整检验申请优先级<br>Change the priority of a lab order | D2 | 2 | 2 | Native |

### E03 · 标本采集、签收、重采与条码 (7)

Specimen collection, receipt, recollection and barcodes

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-CC-4C803B76` | 把同一原标本的指定检项分配至子标本<br>Assign specified tests from a parent specimen to an aliquot | D1 | 1 | 1 | Native |
| `UT-192622FBE1F2` | 登记标本采集<br>Record specimen collection | D1 | 1 | 1 | Native |
| `UT-24070B628D81` | 签收已采集标本<br>Acknowledge receipt of a collected specimen | D1 | 1 | 1 | Native |
| `UT-29673B5EC3FB` | 生成标本条码标签<br>Generate a specimen barcode label | D1 | 1 | 1 | Native |
| `UT-2BA3AE77CDE9` | 退回不合格标本并重采签收<br>Reject an unsuitable specimen and receive the replacement | D2 | 6 | 6 | Extension |
| `UT-5BE88ACD6173` | 分配唯一标本条码<br>Assign a unique specimen barcode | D1 | 1 | 1 | Native |
| `UT-EC95654D9F91` | 按条码追溯标本<br>Trace a specimen by barcode | D1 | 1 | 1 | Native |

### E04 · 检验结果录入、查阅及纠错 (6)

Lab result entry, lookup and correction

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `UT-2188DC1CD77F` | 登记患者级检验结果<br>Record a patient-level lab result | D1 | 6 | 7 | Native |
| `UT-9248069CD2D3` | 更正患者级检验结果<br>Correct a patient-level lab result | D3 | 6 | 6 | Native |
| `UT-B4F7D45F7932` | 作废患者级检验结果<br>Void a patient-level lab result | D2 | 6 | 6 | Native |
| `UT-B6308BD14D3A` | 完成指定申请的检验结果<br>Complete results for a specified lab order | D1 | 5 | 5 | Native |
| `UT-CD4709F2E9E4` | 保存申请关联的检验结果草稿<br>Save a draft result linked to an order | D2 | 6 | 6 | Native |
| `UT-FE43FF30FF65` | 查阅患者级检验结果<br>Look up a patient-level lab result | D2 | 12 | 24 | Native |

### E05 · 报告签审、修订与时点判读 (6)

Report sign-off, amendments and effective dates

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `L01` | 判定标本当时生效的结果<br>Identify the specimen result in effect at a given time | D3 | 1 | 1 | Extension |
| `UT-37A25F27684C` | 审核已录检验结果<br>Review recorded lab results | D1 | 6 | 6 | Extension |
| `UT-43B8DA02B845` | 撤销误录检验报告<br>Revoke a lab report entered in error | D2 | 5 | 5 | Native |
| `UT-92A56025573C` | 修订已生效检验或病理报告<br>Amend a finalized lab or pathology report | D1 | 6 | 6 | Extension |
| `UT-C134FA01A69B` | 签署完成已录检验结果<br>Sign off on recorded lab results | D1 | 6 | 6 | Native |
| `UT-E1FD6DEBBFEF` | 核对检验报告及原申请<br>Verify a lab report against the original order | D2 | 6 | 6 | Native |

[Back to categories / 返回分类](#index)

<a id="cat-f"></a>

## F · Imaging, surgery & procedures / 影像、手术与医技

**38 tasks** · 7 workflows · 95 conditions

### F01 · 围术期转运与交接 (3)

Perioperative transport and handoffs

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-CC-124D7088` | 在手术室接收病区转来患者<br>Receive a patient transferred from the ward to the operating room | D1 | 1 | 1 | Native |
| `EXP-CC-A07EE764` | 发出住院患者赴手术室的转运请求<br>Request transport of an inpatient to the operating room | D1 | 1 | 1 | Native |
| `EXP-CC-AA835188` | 将术后患者经原转运单交还病区<br>Return a postoperative patient to the ward using the original transfer order | D1 | 1 | 1 | Native |

### F02 · 手术申请、排程与术前同意 (9)

Surgical requests, scheduling and consent

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-GH-8A249602` | 维护一份可重复引用的手术方案模板<br>Maintain a reusable surgical plan template | D1 | 1 | 1 | Native |
| `S019` | 核验术式版本与同意书有效性<br>Verify the procedure version and consent validity | D3 | 1 | 1 | Extension |
| `UT-1E9C36AAB95B` | 撤回未实施手术申请的签发<br>Withdraw a signed request for surgery that has not taken place | D3 | 4 | 4 | Native |
| `UT-32F40259CF33` | 核对手术室资源时段<br>Check operating room availability | D2 | 1 | 1 | Native |
| `UT-39D06F1C3C1A` | 建立手术申请草稿<br>Draft a surgical request | D2 | 4 | 4 | Native |
| `UT-661A11622A1B` | 调整手术室资源分配<br>Adjust an operating room resource allocation | D2 | 1 | 1 | Native |
| `UT-6DE5F0793F71` | 分配手术室资源时段<br>Reserve an operating room slot | D1 | 1 | 1 | Native |
| `UT-C435054ED2B3` | 核对手术申请计划<br>Verify a planned surgical request | D2 | 4 | 4 | Native |
| `UT-D61643BDFC8A` | 修订未签发手术计划<br>Revise an unsigned surgical plan | D2 | 4 | 4 | Native |

### F03 · 术中记录、材料与手术签署 (4)

Operative notes, materials and sign-off

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-GH-3C47505A` | 签署已执行手术的正式手术记录<br>Sign the operative report for a completed procedure | D1 | 1 | 1 | Native |
| `EXP-GH-8528BBA0` | 核销手术材料实际用量与备料差额<br>Reconcile actual surgical supplies used against prepared quantities | D1 | 1 | 1 | Native |
| `EXP-GH-92EC68C0` | 把已判定的术中并发症登记到该手术<br>Record an identified intraoperative complication for the procedure | D1 | 1 | 1 | Native |
| `EXP-GH-FEB30F03` | 登记实际参加手术的人员与职责<br>Record the surgical team members and their actual roles | D1 | 1 | 1 | Native |

### F04 · 麻醉评估、申请与执行 (4)

Anesthesia assessments, requests and delivery

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-GH-E346965B` | 归档麻醉术前评估与手术决定<br>Archive the preoperative anesthesia assessment and surgical decision | D1 | 1 | 1 | Native |
| `OHX-081927e0e75c` | 登记已实际执行的手术麻醉处置<br>Record anesthesia delivered during surgery | D1 | 1 | 1 | Native |
| `OHX-512622a69c46` | 撤回尚未执行的麻醉申请签发<br>Withdraw a signed anesthesia request before delivery | D3 | 1 | 1 | Native |
| `OHX-b16e593c7709` | 签发与原手术关联的麻醉申请<br>Issue an anesthesia request linked to the original surgery | D2 | 1 | 1 | Native |

### F05 · 影像申请、执行与图像关联 (8)

Imaging orders, procedures and study links

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `UT-55B0A6AEF8E3` | 登记影像申请执行次数<br>Record the number of imaging examinations performed for an order | D1 | 2 | 2 | Native |
| `UT-7C8A12222B85` | 关联影像检查与原申请<br>Link an imaging study to the original order | D2 | 1 | 1 | Native |
| `UT-7E77CD8D007D` | 提交已建影像检查草稿<br>Submit an existing draft imaging study | D1 | 1 | 1 | Native |
| `UT-8AA9F6D36694` | 核对影像申请项目及状态<br>Verify imaging order items and status | D2 | 6 | 6 | Native |
| `UT-B34FF507BFF0` | 开立影像检查申请<br>Place an imaging order | D1 | 1 | 1 | Native |
| `UT-B648F65B5936` | 冲销误登影像执行<br>Reverse an imaging procedure recorded in error | D1 | 3 | 3 | Native |
| `UT-BD65DF01FBC7` | 导入患者影像检查文件<br>Import a patient's imaging study files | D1 | 1 | 1 | Native |
| `UT-DFFE183214A1` | 核查影像执行登记<br>Verify the imaging procedure log | D2 | 2 | 2 | Native |

### F06 · 影像报告编修、签审及状态核对 (6)

Imaging reports, review and status

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `L04` | 区分已检查、初报与正式签发<br>Distinguish completed imaging, preliminary reports and final sign-off | D2 | 1 | 1 | Extension |
| `UT-29D1D6C1B6B4` | 复核并重发影像报告<br>Review and reissue an imaging report | D1 | 6 | 6 | Native |
| `UT-43E9BAC04DDA` | 核对影像报告与申请<br>Check an imaging report against the order | D2 | 6 | 6 | Native |
| `UT-B5E453E40F6B` | 撤销影像报告审核并退回<br>Revoke review and return an imaging report | D2 | 6 | 6 | Native |
| `UT-F76F21854A1F` | 修订并重提退回的影像报告<br>Revise and resubmit a returned imaging report | D2 | 6 | 6 | Native |
| `UT-FA36A748887B` | 保存影像检查文字报告<br>Save a narrative imaging report | D1 | 1 | 1 | Native |

### F07 · 住院操作记录及纠错 (4)

Inpatient procedure records and corrections

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `UT-7DED8818CDAC` | 核对住院操作记录<br>Check an inpatient procedure record | D2 | 5 | 5 | Native |
| `UT-833CC101FC4C` | 移除误录住院操作记录<br>Remove an inpatient procedure entered in error | D1 | 5 | 5 | Native |
| `UT-957BD73D214E` | 更正住院操作记录文字<br>Correct the text of an inpatient procedure note | D2 | 5 | 5 | Native |
| `UT-E5B6496BFC1E` | 登记住院操作记录<br>Record an inpatient procedure | D1 | 5 | 5 | Native |

[Back to categories / 返回分类](#index)

<a id="cat-g"></a>

## G · Orders, pharmacy & dispensing / 医嘱、临床药学与发药

**35 tasks** · 5 workflows · 113 conditions

### G01 · 药品、过敏与相互作用管理 (5)

Drug catalogs, allergies and interactions

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-MH-17641941` | 建立一个含可展开成分的复方药目录条目<br>Create a combination drug entry with expandable ingredients | D2 | 6 | 6 | Native |
| `EXP-MH-4A30B995` | 建立能用于处方核查的标准过敏原条目<br>Create a standard allergen entry for prescription checks | D2 | 1 | 1 | Extension |
| `EXP-MH-8C9FCD3B` | 追踪一次用药告警的源资料与触发单<br>Trace a medication alert back to its source data and triggering order | D1 | 1 | 1 | Extension |
| `EXP-MH-9BE4FFF8` | 建立已批准的药物相互作用核查规则<br>Create an approved drug interaction rule | D2 | 1 | 1 | Extension |
| `EXP-MH-D240D4AA` | 登记患者经核实的过敏反应及严重度<br>Record a verified allergic reaction and its severity | D1 | 1 | 1 | Extension |

### G02 · 处方医嘱与患者用药计划 (15)

Prescriptions, orders and medication plans

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `L09` | 查证停用医嘱的替代与实际执行<br>Check the replacement and actual administration of a discontinued order | D3 | 1 | 1 | Native |
| `N03` | 核对指定患者的同药疗程重叠并排除已停用记录<br>Check overlapping courses of the same drug, excluding stopped orders | D2 | 6 | 6 | Native |
| `UT-5D5BE63016E8` | 撤销患者级用药计划<br>Revoke a patient-level medication plan | D2 | 6 | 6 | Native |
| `UT-6267D142EA6B` | 护士校对用药医嘱<br>Check a medication order as a nurse | D1 | 5 | 5 | Native |
| `UT-64D8325C4B96` | 核对已登记处方或用药医嘱<br>Verify a recorded prescription or medication order | D2 | 6 | 6 | Native |
| `UT-76C587BD745F` | 移除误录的未签发用药草稿<br>Remove an erroneous unsigned medication draft | D2 | 1 | 1 | Native |
| `UT-7D1BE9AC63D3` | 签发既有用药处方草稿<br>Sign an existing prescription draft | D2 | 1 | 1 | Native |
| `UT-8A842EFCC26F` | 开立给定有效用药医嘱<br>Enter a specified active medication order | D1 | 5 | 5 | Native |
| `UT-D403CEE490A5` | 调整患者用药计划截止日期<br>Change the end date of a medication plan | D2 | 6 | 6 | Native |
| `UT-DD8421913991` | 撤回本人用药医嘱签发<br>Withdraw the signature from one's own medication order | D3 | 5 | 5 | Native |
| `UT-DEF5D2CEE416` | 核对独立患者用药计划<br>Verify a standalone medication plan | D2 | 6 | 6 | Native |
| `UT-E943E1A7D4C2` | 登记独立患者用药计划<br>Register a standalone medication plan | D1 | 6 | 6 | Native |
| `UT-E955FECE5BA5` | 修订有效用药医嘱<br>Revise an active medication order | D1 | 6 | 6 | Native |
| `UT-F5751B6A484F` | 更正未签发用药草稿<br>Correct an unsigned medication draft | D2 | 1 | 1 | Native |
| `UT-FDEC506EF78A` | 停用有效用药医嘱<br>Discontinue an active medication order | D1 | 7 | 7 | Native |

### G03 · 病区给药安排与执行 (2)

Ward medication scheduling and administration

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-GH-AAF48B6D` | 安排既有住院用药的分次给药时刻<br>Schedule individual doses for an existing inpatient medication | D1 | 1 | 1 | Native |
| `EXP-GH-D826E957` | 核销一次已实际执行的床旁给药<br>Sign off on a bedside dose already given | D1 | 1 | 1 | Native |

### G04 · 药师点评及药品追溯 (4)

Pharmacy review and traceability

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `OHX-004f0779dd58` | 按包装追溯码复核一件药品的流转去向<br>Trace a drug package through its distribution history | D1 | 6 | 6 | Native |
| `OHX-093064d96e40` | 登记指定门诊处方的药师点评结论<br>Record a pharmacist's review of an outpatient prescription | D1 | 1 | 1 | Native |
| `OHX-315476e22aaa` | 撤销误归属的处方点评<br>Revoke a prescription review linked to the wrong record | D2 | 1 | 1 | Native |
| `OHX-b8b9817b2dbb` | 将药品追溯码分配到实际用药患者<br>Assign a drug traceability code to the patient who received it | D1 | 1 | 1 | Native |

### G05 · 调剂、发药、退药与药房库存 (9)

Dispensing, returns and pharmacy stock

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-MH-BA4720AB` | 为病区给药单元绑定可核销的专用药仓<br>Link a ward administration unit to a dedicated pharmacy store | D1 | 6 | 6 | Native |
| `OHX-3f9dec4b415a` | 按患者原发药单办理实物退药<br>Process a physical medication return against the original dispensing record | D2 | 1 | 1 | Native |
| `OHX-80b95f07e36b` | 核销门诊药房当班发退药流水<br>Reconcile dispensing and returns for an outpatient pharmacy shift | D1 | 1 | 1 | Native |
| `OHX-c799569e28de` | 将多名住院患者待领药明细汇为病区领药单<br>Consolidate pending inpatient medications into a ward requisition | D1 | 1 | 1 | Native |
| `UT-072AEFD939EA` | 核验发药及对应库存变动<br>Verify dispensing and the associated stock movement | D3 | 6 | 6 | Native |
| `UT-5D06DD9F7EB0` | 核对处方与销售单关联<br>Verify the link between a prescription and a sales order | D2 | 6 | 6 | Native |
| `UT-8BD4279A463D` | 从就诊载入待结算处方<br>Load a prescription awaiting payment from the encounter | D1 | 1 | 1 | Native |
| `UT-BF410189EDD0` | 按批次完成发药<br>Complete dispensing by batch | D1 | 1 | 1 | Native |
| `UT-D03A23D694A6` | 结算并发放原就诊处方<br>Settle and dispense a prescription from the original encounter | D1 | 1 | 1 | Native |

[Back to categories / 返回分类](#index)

<a id="cat-h"></a>

## H · Specialty care, rehabilitation & follow-up / 专科、康复与慢病随访

**53 tasks** · 7 workflows · 68 conditions

### H01 · 专科检查、量表与处置 (6)

Specialist examinations, scales and interventions

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-GH-12FF2C3F` | 登记并核验给定结构化临床量表<br>Record and verify a specified structured clinical scale | D2 | 1 | 1 | Native |
| `EXP-GH-3459491B` | 签结包含家庭支持评分的社会经济评估<br>Sign a socioeconomic assessment that includes a family support score | D1 | 1 | 1 | Native |
| `EXP-GH-35C9992D` | 归档一次心电描记及已签解读<br>Archive an ECG and its signed interpretation | D1 | 1 | 1 | Native |
| `EXP-GH-3637B199` | 签署左右眼分栏的眼科检查<br>Sign an eye examination with separate left and right fields | D1 | 1 | 1 | Native |
| `EXP-GH-73D23C81` | 为已知创伤就诊登记伤害监测个案<br>Register an injury surveillance case for an existing trauma visit | D1 | 1 | 1 | Native |
| `UT-9A36D36EDDDC` | 查阅患者日间处置记录<br>Look up a patient's day treatment record | D2 | 1 | 1 | Native |

### H02 · 孕产、新生儿及儿童发育 (12)

Maternity, newborn care and child development

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-GH-1B999F6F` | 建立可贯穿多次产检的一次妊娠档案<br>Create one pregnancy record covering multiple prenatal visits | D2 | 1 | 1 | Native |
| `EXP-GH-6DD022CB` | 签结新生儿出生后查体档案<br>Sign off on a newborn examination | D1 | 1 | 1 | Native |
| `EXP-GH-7429617E` | 登记一次结构化月经史<br>Record a structured menstrual history | D1 | 1 | 1 | Native |
| `S021` | 归档适龄发育筛查并登记缺项<br>Archive age-specific developmental screening and flag missing items | D2 | 1 | 1 | Extension |
| `UT-05E8BDB38D48` | 核对孕产住院结构资料<br>Verify structured maternity admission data | D2 | 1 | 1 | Native |
| `UT-1AEC340CC292` | 补记原产程文书交班<br>Add a missing handoff to the original labor record | D3 | 1 | 1 | Native |
| `UT-3CA71EFF5860` | 记录产程观察交班<br>Document a labor observation handoff | D3 | 1 | 1 | Native |
| `UT-7151754E0264` | 补记分娩事件<br>Add a missing delivery event | D1 | 1 | 1 | Native |
| `UT-8073EBB68F4D` | 更正已登记产检时间<br>Correct the time of a recorded prenatal visit | D2 | 1 | 1 | Native |
| `UT-97CC1A7C81F6` | 补记原产程文书新生儿观察<br>Add a newborn observation to the original labor record | D1 | 1 | 1 | Native |
| `UT-CA64ED816B82` | 归档妇科专科会诊记录<br>Archive a gynecology consultation note | D1 | 1 | 1 | Native |
| `UT-F9F450E61277` | 登记孕产住院及产检资料<br>Register maternity admission and prenatal care details | D1 | 1 | 1 | Native |

### H03 · 中医诊断与证候 (4)

Traditional Chinese medicine diagnoses and syndromes

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `UT-0AEE08697979` | 撤除中医诊断组<br>Remove a traditional Chinese medicine diagnosis group | D1 | 1 | 1 | Native |
| `UT-3A0E0397F155` | 修订中医诊断组证候<br>Revise the syndrome in a traditional Chinese medicine diagnosis group | D1 | 1 | 1 | Native |
| `UT-647497201816` | 登记中医诊断组<br>Register a traditional Chinese medicine diagnosis group | D1 | 1 | 1 | Native |
| `UT-B4BF3C1FDB6C` | 核对中医诊断组<br>Verify a traditional Chinese medicine diagnosis group | D2 | 1 | 1 | Native |

### H04 · 康复疗程、治疗及复评 (13)

Rehabilitation, treatment and reassessment

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-MH-3BF9F828` | 发布带评分边界的康复评估量表<br>Publish a rehabilitation scale with score boundaries | D1 | 1 | 1 | Native |
| `EXP-MH-772658CB` | 编制康复训练动作及分步操作示教条目<br>Create a rehabilitation exercise entry with step-by-step demonstrations | D1 | 1 | 1 | Native |
| `EXP-MH-7AEDD921` | 建立带分项耗材和计价方式的临床处置模板<br>Create a procedure template with itemized supplies and pricing | D2 | 1 | 1 | Native |
| `EXP-MH-89E54DED` | 为已确定的治疗方案出具治疗与费用沟通单<br>Issue a treatment and cost information sheet for the agreed plan | D1 | 1 | 1 | Extension |
| `EXP-MH-B2D4A6B7` | 发布带频次与金额的康复疗程模板<br>Publish a rehabilitation course template with frequency and fees | D1 | 1 | 1 | Native |
| `UT-5A571D845DEE` | 登记单次康复治疗<br>Record one rehabilitation session | D1 | 1 | 1 | Native |
| `UT-5B664FF186BB` | 撤销误录康复治疗<br>Revoke a rehabilitation session entered in error | D2 | 1 | 1 | Native |
| `UT-740C1807C762` | 核对康复评估与下次复评安排<br>Verify the rehabilitation assessment and next review date | D2 | 1 | 1 | Native |
| `UT-7B7132B7FCA9` | 导出理疗报告<br>Export a physical therapy report | D1 | 1 | 1 | Native |
| `UT-7F1CEECDD667` | 登记康复疗程计划<br>Register a rehabilitation course plan | D1 | 1 | 1 | Native |
| `UT-954EF8D74E04` | 核查康复疗程进度<br>Check progress through a rehabilitation course | D2 | 1 | 1 | Native |
| `UT-9647CE9ED66C` | 补记理疗阶段复评<br>Add a missing interim physical therapy assessment | D1 | 1 | 1 | Native |
| `UT-B92E57C42583` | 建立理疗会诊及治疗计划<br>Create a physical therapy consultation and treatment plan | D2 | 1 | 1 | Native |

### H05 · 患者健康史与时间线 (6)

Health history and timelines

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `UT-20FC3712C575` | 建立患者健康史档案<br>Create a patient health history | D2 | 1 | 1 | Native |
| `UT-71FCA8B33E71` | 检查健康史档案完整性<br>Check a health history for completeness | D1 | 1 | 1 | Native |
| `UT-77F40032BDC3` | 定位患者健康时间线事件<br>Find an event in a patient's health timeline | D1 | 1 | 1 | Native |
| `UT-7EEFFC6057C7` | 更正既有健康史<br>Correct an existing health history | D2 | 1 | 1 | Native |
| `UT-992FEE9A7291` | 核对患者健康史档案<br>Verify a patient's health history | D2 | 1 | 1 | Native |
| `UT-DCADDCF6A29D` | 核对患者既往诊断编码<br>Verify historical diagnosis codes | D2 | 1 | 1 | Native |

### H06 · 健康管理、教育与项目参与 (7)

Health programs, education and participation

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `C07` | 记录拒绝参与并保留后续选择<br>Record declined participation while preserving the option to join later | D2 | 1 | 1 | Extension |
| `S001` | 随访问卷触发后的待办分派<br>Assign work triggered by a follow-up questionnaire | D3 | 1 | 1 | Extension |
| `S034` | 将首次服务偏好与健康目标交接<br>Hand over initial service preferences and health goals | D2 | 1 | 1 | Extension |
| `UT-2530396479AC` | 查阅患者项目登记<br>Look up a patient's program enrollment | D2 | 6 | 6 | Native |
| `UT-3D50A2747289` | 记录项目完成日期<br>Record the program completion date | D1 | 4 | 4 | Native |
| `UT-7BF73C0AB9DC` | 作废误录患者项目登记<br>Void a patient enrollment entered in error | D2 | 5 | 5 | Native |
| `UT-85A101CA52F2` | 登记患者教育项目<br>Enroll a patient in an education program | D1 | 4 | 4 | Native |

### H07 · 慢病及专科随访衔接 (5)

Chronic care and specialist follow-up

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `C06` | 登记患者同意的复联渠道与未答事项<br>Record agreed contact channels and unanswered questions | D2 | 1 | 1 | Extension |
| `L07` | 找出撤销替换后生效的随访预约<br>Find the active follow-up booking after cancellation and replacement | D2 | 1 | 1 | Native |
| `S023` | 根据已核实健康史草拟随访告知<br>Draft a follow-up notice from a verified health history | D3 | 1 | 1 | Extension |
| `UT-78BAEA08D0CE` | 补记随访联络安排<br>Add missing follow-up contact arrangements | D1 | 1 | 1 | Native |
| `UT-FF7A0D9B9B41` | 记录专科随访报告<br>Record a specialist follow-up report | D1 | 1 | 1 | Native |

[Back to categories / 返回分类](#index)

<a id="cat-i"></a>

## I · Prevention & public health / 预防保健与公共卫生

**32 tasks** · 5 workflows · 63 conditions

### I01 · 居民、家庭及生命登记 (7)

Resident, household and vital registration

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-GH-12A04130` | 依据审核底稿完成死亡证明签发<br>Issue a death certificate from reviewed source documents | D2 | 1 | 1 | Native |
| `EXP-GH-2F05E0F0` | 登记居民负责首诊的基层医生<br>Register a resident's primary care physician | D1 | 6 | 6 | Native |
| `EXP-GH-966FFA76` | 把居民与已经核定的住所单元关联<br>Link a resident to a verified dwelling | D2 | 6 | 6 | Native |
| `EXP-GH-BE3CE45E` | 为一个居民家庭建立可定位的住所单元<br>Create a locatable dwelling record for a household | D2 | 6 | 6 | Native |
| `EXP-GH-E8515E0E` | 划定医疗机构承担的社区服务片区<br>Define a healthcare facility's community service area | D1 | 6 | 6 | Native |
| `EXP-GH-ED16B6D2` | 签发指定新生儿的出生证明<br>Issue a birth certificate for a specified newborn | D2 | 1 | 1 | Native |
| `N05` | 复核同住所的在册患者与未绑定首诊医生的名单<br>Review patients at one address and identify those without a primary physician | D2 | 6 | 6 | Native |

### I02 · 免疫接种、日程与签核 (6)

Vaccination schedules and sign-off

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-GH-88E84DF6` | 核对儿童按年龄应种与实种的缺口<br>Compare a child's age-based vaccination schedule with recorded doses | D2 | 1 | 1 | Native |
| `EXP-GH-A372308F` | 签认已完成的一次接种<br>Sign off on a completed vaccination | D1 | 1 | 1 | Native |
| `EXP-GH-FB08DF2C` | 维护一个地区年度免疫日程及其剂次<br>Maintain a regional annual immunization schedule and its doses | D1 | 1 | 1 | Native |
| `N04` | 核对指定疫苗批次的已签和待签接种记录<br>Check signed and pending vaccinations for a specified lot | D2 | 6 | 6 | Native |
| `S048` | 从外院历史和本地记录核对接种缺口<br>Reconcile external and local records to identify vaccination gaps | D3 | 1 | 1 | Native |
| `UT-9D532AFA9EE0` | 移除误录疫苗接种登记<br>Remove a vaccination recorded in error | D1 | 2 | 2 | Native |

### I03 · 疾病监测与公共卫生统计 (6)

Disease surveillance and public health statistics

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-GH-0B467F1E` | 核对机构报告期出生、死亡与新增居民<br>Verify births, deaths and new residents for a reporting period | D2 | 1 | 1 | Native |
| `EXP-GH-0D8AA826` | 将已结案的患者健康问题标记为已痊愈<br>Mark a closed patient health issue as resolved | D1 | 1 | 1 | Native |
| `EXP-GH-A68E6522` | 核对固定期间疾病频数排名<br>Verify disease frequency rankings for a fixed interval | D3 | 1 | 1 | Native |
| `EXP-GH-DA5E44D6` | 汇总指定期间已确诊病例的逐日数量<br>Count confirmed cases by day over a specified period | D3 | 1 | 1 | Native |
| `S025` | 区分待核线索与已确认登记<br>Distinguish unverified leads from confirmed registrations | D3 | 1 | 1 | Extension |
| `S038` | 合并重复暴露通报并核对月报分母<br>Merge duplicate exposure reports and check the monthly denominator | D3 | 1 | 1 | Extension |

### I04 · 个检、复检与体检报告 (8)

Individual checkups, repeat tests and reports

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `OHX-0dda41ad5ea0` | 签存体检分科小结<br>Sign and save a departmental checkup summary | D1 | 1 | 1 | Native |
| `OHX-18104b886fcd` | 登记体检报告的邮寄投递<br>Record delivery of a checkup report by mail | D1 | 1 | 1 | Extension |
| `OHX-49e45f85442c` | 登记体检报告的本人签收<br>Record personal receipt of a checkup report | D1 | 1 | 1 | Native |
| `OHX-57862ab8a3de` | 办理复检完成归档<br>Archive a completed repeat examination | D2 | 1 | 1 | Native |
| `OHX-65739b51a02b` | 确认体检复检的项目范围<br>Confirm which tests need repeating after a checkup | D1 | 1 | 1 | Native |
| `OHX-e6a99061aea5` | 调整个人体检单的收费检查项目<br>Change the billable tests on an individual checkup order | D2 | 1 | 1 | Native |
| `OHX-f86ea95d7187` | 针对体检异常建立复检单<br>Create a repeat examination order for abnormal checkup findings | D2 | 1 | 1 | Native |
| `OHX-fa4d9bfd2f45` | 完成体检总检并签发结论<br>Complete a health checkup and sign the final conclusion | D2 | 1 | 1 | Native |

### I05 · 团检批次、套餐与名册 (5)

Group checkup batches, packages and rosters

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `OHX-581cd216b2db` | 更换团检成员的体检套餐<br>Change a group participant's checkup package | D1 | 1 | 1 | Native |
| `OHX-6251ebc937d3` | 将参检成员调入另一批次<br>Move a participant to a different checkup batch | D1 | 1 | 1 | Native |
| `OHX-6c72eb6e7d63` | 确认团检批次的报名名单<br>Confirm the roster for a group checkup batch | D1 | 1 | 1 | Extension |
| `OHX-da64243001b5` | 按合同导入团检参检名册<br>Import a group checkup roster under a contract | D1 | 1 | 1 | Native |
| `OHX-eaecb1f5c753` | 办理团检成员退出本次参检<br>Withdraw a participant from the current group checkup | D2 | 1 | 1 | Native |

[Back to categories / 返回分类](#index)

<a id="cat-j"></a>

## J · Billing, settlement & insurance / 收费、结算与医保

**89 tasks** · 9 workflows · 132 conditions

### J01 · 收银班次、备用金与交款 (15)

Cashier shifts, cash floats and remittances

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-CC-04584FB9` | 向指定出纳申请调拨找零备用金<br>Request change funds from a designated cashier | D2 | 1 | 1 | Native |
| `EXP-CC-0A838D08` | 审核收银员提交的非现金结算<br>Review a cashier's noncash settlement | D1 | 1 | 1 | Extension |
| `EXP-CC-23D60BCA` | 登记收费班次期初备用金<br>Register opening cash for a billing shift | D1 | 1 | 1 | Native |
| `EXP-CC-2A325673` | 确认接收柜员间在途的备用金<br>Confirm receipt of cash transferred between tellers | D1 | 1 | 1 | Native |
| `EXP-CC-424EF5FA` | 以实际补缴款结清既有班次短款<br>Clear a prior shift shortage against the actual repayment | D1 | 1 | 1 | Native |
| `EXP-CC-64EE8792` | 记录收费班次结束时实点现金<br>Record counted cash at the end of a billing shift | D1 | 1 | 1 | Native |
| `EXP-CC-66D31CDE` | 登记收银班次的现金盘差<br>Register a discrepancy in a cashier's cash count | D1 | 1 | 1 | Native |
| `EXP-CC-70463C31` | 接收上一班交款并登记现金簿<br>Accept the previous shift's remittance and update the cashbook | D1 | 1 | 1 | Native |
| `EXP-CC-9532601F` | 复核并批准已提交的抽屉调整<br>Review and approve a submitted cash drawer adjustment | D2 | 1 | 1 | Native |
| `EXP-CC-A33222E8` | 提交有凭据的收银抽屉调整申请<br>Submit a documented cash drawer adjustment request | D2 | 1 | 1 | Native |
| `EXP-CC-D66CFE1B` | 登记医院当班一笔经批准的费用支出<br>Record an approved hospital expense for the shift | D1 | 1 | 1 | Native |
| `EXP-CC-E7F99278` | 发起收费班次款项交接<br>Initiate a billing shift handover of funds | D1 | 1 | 1 | Native |
| `EXP-CC-EF87246D` | 登记当班资金缴存<br>Record a shift deposit | D1 | 1 | 1 | Native |
| `OHX-b9635cc355d8` | 撤销已提交的门诊收费日结<br>Revoke a submitted outpatient daily close | D2 | 1 | 1 | Native |
| `OHX-eb234e7ae47b` | 提交门诊收费班次日结<br>Submit the outpatient billing shift close | D1 | 1 | 1 | Native |

### J02 · 对公收款、信用和坏账核销 (5)

Institutional payments, credit and write-offs

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-CC-0A01F5DA` | 调整合作机构的授信上限<br>Adjust a partner organization's credit limit | D2 | 1 | 1 | Native |
| `EXP-CC-37135B0F` | 开具合作机构的信用调整凭证<br>Issue a credit adjustment memo for a partner organization | D2 | 1 | 1 | Native |
| `EXP-CC-95771E5A` | 就已结案的对公索赔申请坏账核销<br>Request a bad debt write-off for a closed institutional claim | D1 | 1 | 1 | Extension |
| `EXP-CC-BCA4169E` | 登记合作机构缴纳的保证金<br>Record a security deposit from a partner organization | D1 | 1 | 1 | Native |
| `OHX-d922a383c595` | 为团检单位登记合同回款<br>Record a contract payment from a group checkup client | D1 | 1 | 1 | Native |

### J03 · 供应商应付与员工借支 (7)

Supplier payables and staff advances

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-CC-46278FBF` | 为已到付款条件的供应商单据生成付款申请<br>Request payment for supplier invoices that are due | D1 | 1 | 1 | Native |
| `EXP-CC-5AB7AABC` | 对已批准供应商应付款办理资金结算<br>Settle an approved supplier payable | D2 | 1 | 1 | Native |
| `EXP-CC-5E5E522B` | 核对未付供应商账款的账龄分布<br>Check the aging of outstanding supplier balances | D2 | 1 | 1 | Native |
| `EXP-CC-A834448E` | 批准已核查的供应商付款计划<br>Approve a verified supplier payment schedule | D2 | 1 | 1 | Native |
| `EXP-CC-AB91C1BE` | 登记员工临时借支欠条<br>Record a temporary staff advance | D1 | 1 | 1 | Native |
| `EXP-CC-C5227D84` | 稽核供应商付款申请的组成票据<br>Audit the invoices in a supplier payment request | D1 | 1 | 1 | Native |
| `EXP-CC-FB3FEA48` | 核销既有员工借支欠款<br>Clear an existing staff advance | D1 | 1 | 1 | Native |

### J04 · 计费规则、价格和会员权益 (18)

Billing rules, pricing and member benefits

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-CC-1EFADDEB` | 结计已实际结束的按时计费服务<br>Settle a completed time-based service | D1 | 1 | 1 | Native |
| `EXP-CC-2A1C4127` | 设定一个住院房型的费用折扣策略<br>Set a discount policy for an inpatient room type | D1 | 1 | 1 | Native |
| `EXP-CC-4E26AAF3` | 建立家庭联合会员权益账户<br>Create a shared family membership account | D2 | 1 | 1 | Native |
| `EXP-CC-778B3CA7` | 设置会员药品优惠的项目适用范围<br>Define which drugs qualify for member discounts | D1 | 1 | 1 | Native |
| `EXP-CC-8A074C66` | 发布有生效日期的医生门诊专业费率<br>Publish an outpatient professional fee with an effective date | D1 | 1 | 1 | Native |
| `EXP-CC-97CFADE4` | 为一场已完成的专科门诊结算医生应得费用<br>Settle the doctor's fee for a completed specialist clinic | D1 | 1 | 1 | Native |
| `EXP-CC-AA99CD23` | 让指定家庭成员加入既有家庭权益账户<br>Add a family member to an existing benefits account | D1 | 1 | 1 | Native |
| `EXP-CC-C4C092C2` | 将指定住院切换到批准的收费套餐<br>Switch an admission to the approved billing package | D1 | 1 | 1 | Native |
| `EXP-CC-FFAE59A0` | 出具在院阶段费用估算<br>Issue a cost estimate during an admission | D1 | 1 | 1 | Native |
| `EXP-MH-8D2D3E38` | 配置按占用时长结算的服务单元费率<br>Configure a service rate based on occupancy time | D1 | 1 | 1 | Extension |
| `EXP-MH-FD7A1D42` | 核验已支付诊察费能覆盖的剩余复诊次数<br>Check the follow-ups still covered by a paid consultation fee | D2 | 1 | 1 | Native |
| `EXP-OH-EB463133` | 用批准倍率与舍入步长派生独立价目表<br>Derive a separate price list using an approved multiplier and rounding increment | D1 | 1 | 1 | Native |
| `OHX-0bb041462bc4` | 配置住院周期费用自动记账规则<br>Configure recurring charges for inpatient stays | D1 | 1 | 1 | Native |
| `OHX-1eb91a1917fd` | 更正已记护理费用的业务归属时间<br>Correct the service time on a posted nursing charge | D2 | 1 | 1 | Native |
| `OHX-6955711b07e4` | 依据既有周期规则完成住院批量记账<br>Post inpatient charges in bulk under existing recurring rules | D1 | 1 | 1 | Native |
| `OHX-800cdbfe08cd` | 核准一笔待审医疗调价<br>Approve a pending medical price change | D1 | 1 | 1 | Native |
| `OHX-f67d5799924d` | 发起医疗项目调价审批<br>Submit a medical service price change for approval | D2 | 1 | 1 | Native |
| `OHX-f7df64804902` | 核实调价涉及的在途库存影响<br>Check the impact of a price change on stock in transit | D1 | 1 | 1 | Native |

### J05 · 住院押金、结算和冲销 (7)

Inpatient deposits, settlements and reversals

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-CC-76C6274F` | 将预入院预约押金转至实际住院账户<br>Move a preadmission deposit to the active inpatient account | D1 | 1 | 1 | Native |
| `EXP-CC-BA1ED0AE` | 录入外院为本次住院垫付的费用<br>Record expenses advanced by another hospital for this admission | D1 | 1 | 1 | Native |
| `OHX-e1939983996a` | 冲销办错的住院费用结算<br>Reverse an incorrect inpatient settlement | D1 | 1 | 1 | Native |
| `UT-2BDEC4A45F37` | 定位住院预交金台账患者<br>Find a patient in the inpatient deposit ledger | D1 | 1 | 1 | Native |
| `UT-5C2F97F663E7` | 收取住院预交金<br>Collect an inpatient deposit | D1 | 5 | 5 | Native |
| `UT-B2D091307191` | 退还住院预交金<br>Refund an inpatient deposit | D1 | 5 | 5 | Native |
| `UT-DF8E64CEAD85` | 核对住院预交金账户与收退记录<br>Check an inpatient deposit account against collections and refunds | D2 | 5 | 5 | Native |

### J06 · 医保承保、授权、理赔与复议 (16)

Insurance coverage, authorizations, claims and appeals

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `C01` | 按材料清单补齐转诊申请<br>Complete a referral application against a document checklist | D3 | 1 | 1 | Extension |
| `C02` | 受理材料不齐的申请并发补件单<br>Accept an incomplete application and request missing documents | D3 | 1 | 1 | Extension |
| `C03` | 按剩余时限分派审核队列<br>Assign the review queue by time remaining | D3 | 1 | 1 | Extension |
| `C04` | 从病历定位审核所需证据<br>Find evidence for a review in the patient chart | D3 | 1 | 1 | Extension |
| `C05` | 会审会话结束后登记一致意见与分歧<br>Record agreement and dissent after a joint review | D3 | 1 | 1 | Extension |
| `C08` | 跨岗补件回流并关闭原缺项<br>Route supplemental documents across roles and close the original gap | D4 | 1 | 1 | Extension |
| `EXP-MH-4C899CED` | 以未申报承保项汇制并提交医保索赔<br>Compile and submit a claim for unclaimed covered services | D1 | 1 | 1 | Extension |
| `EXP-MH-720EE36F` | 依据支付方反馈核销理赔回款<br>Reconcile a claim payment against the payer response | D1 | 1 | 1 | Extension |
| `EXP-MH-75D6D7F8` | 建立医保支付方及理赔账务归属<br>Create an insurer and link its claims to the correct accounts | D2 | 1 | 1 | Extension |
| `EXP-MH-AAD69003` | 配置一个医疗服务项目的医保给付规则<br>Configure a coverage rule for a medical service | D1 | 1 | 1 | Extension |
| `EXP-MH-B1D7D4EA` | 为患者登记具有限期的真实保单关系<br>Register a patient's policy with its validity period | D1 | 1 | 1 | Extension |
| `EXP-MH-BD553406` | 按保单核定本次服务的患者自付和承保份额<br>Determine the patient and insurer shares under the policy | D1 | 1 | 1 | Extension |
| `EXP-MH-CE98A31D` | 启用支付方与医院的限期合同<br>Activate a time-limited contract between payer and hospital | D1 | 1 | 1 | Extension |
| `H01` | 用原拒付回单与凭证提交申诉<br>Submit an appeal with the original denial and supporting evidence | D4 | 1 | 1 | Extension |
| `H03` | 用门户回执核销原转诊授权待办<br>Close a referral authorization task using the portal receipt | D4 | 1 | 1 | Extension |
| `S026` | 复核退回原因并整理复议材料<br>Review the return reason and prepare reconsideration documents | D4 | 1 | 1 | Extension |

### J07 · 患者收费、发票和账单 (8)

Patient payments, invoices and bills

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-MH-E9C10205` | 生成已完成急诊的诊察与占用费账单<br>Bill consultation and occupancy fees for a completed emergency visit | D1 | 1 | 1 | Extension |
| `UT-03A37EDDD9E1` | 关闭已零余额发票<br>Close a zero-balance invoice | D1 | 1 | 1 | Native |
| `UT-07E3F327D6AD` | 核对患者账单余额与收款<br>Verify a patient's balance and payments | D3 | 12 | 12 | Native |
| `UT-71F991DE9058` | 登记就诊应收费<br>Record an encounter charge | D1 | 1 | 1 | Native |
| `UT-773D179B8D71` | 核对收费项目与支付状态<br>Verify billable items and payment status | D2 | 6 | 6 | Native |
| `UT-B050EF66D89F` | 删除误录的未付账单<br>Delete an unpaid bill entered in error | D1 | 1 | 1 | Native |
| `UT-B5DE299E75C9` | 向患者收取指定应收费用<br>Collect a specified amount due from a patient | D1 | 1 | 1 | Native |
| `UT-E24343CEAD58` | 核对期间账单收款与余额<br>Verify payments and balances for a billing period | D3 | 6 | 6 | Native |

### J08 · 退费、账单冲正与退号核验 (6)

Refunds, reversals and registration cancellations

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `L08` | 复算原账单已入账的冲正净额<br>Recalculate the net reversal posted to an original bill | D3 | 1 | 1 | Native |
| `OHX-036b9d108664` | 提交门诊项目退费申请<br>Submit an outpatient service refund request | D1 | 1 | 1 | Native |
| `OHX-7767ca6fe220` | 核实耗材执行情况以确定退费资格<br>Check supply use to determine refund eligibility | D1 | 1 | 1 | Native |
| `OHX-bcc05e1f3dcb` | 撤回尚未结算的门诊退费申请<br>Withdraw an unsettled outpatient refund request | D3 | 1 | 1 | Native |
| `UT-ACBE0F0E99EA` | 按收费报表核验退号<br>Verify a registration cancellation against the billing report | D2 | 6 | 6 | Native |
| `UT-F29A15B49AA6` | 执行已申请的服务项目退款<br>Issue a requested service refund | D1 | 1 | 1 | Native |

### J09 · 会计凭证、期间与对账 (7)

Vouchers, accounting periods and reconciliation

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `OHX-707b1786359d` | 核对团检合同的结算差额<br>Reconcile a group checkup contract settlement difference | D2 | 1 | 1 | Native |
| `UT-28C81385EFBF` | 核查会计对账批次<br>Check an accounting reconciliation batch | D2 | 1 | 1 | Native |
| `UT-6DD64CE036C1` | 核查发票会计归属<br>Verify an invoice's accounting assignment | D2 | 1 | 1 | Native |
| `UT-B9CE13A041C8` | 核查会计凭证过账状态<br>Check whether a journal voucher has been posted | D2 | 1 | 1 | Native |
| `UT-BCC885639638` | 核查凭证分录及借贷科目<br>Check voucher entries and debit and credit accounts | D2 | 1 | 1 | Native |
| `UT-E00F0CDA48FD` | 核查日记账期间是否开放<br>Check whether a journal period is open | D3 | 1 | 1 | Native |
| `UT-FB88C9BD88B2` | 核查发票明细的计量与会计科目<br>Verify invoice line units and ledger accounts | D2 | 6 | 6 | Native |

[Back to categories / 返回分类](#index)

<a id="cat-k"></a>

## K · Procurement, inventory & equipment / 采购、库存与设备资产

**34 tasks** · 6 workflows · 106 conditions

### K01 · 器械、固定资产与设备服务 (4)

Devices, fixed assets and equipment services

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-CC-0135BBFB` | 把实物资产标签与入账设备序列号关联<br>Link a physical asset tag to a recorded equipment serial number | D2 | 1 | 1 | Native |
| `EXP-CC-E98428AD` | 清点一个部门的在册固定资产<br>Count registered fixed assets in one department | D1 | 1 | 1 | Native |
| `H02` | 向指定接收方发送设备服务申请的有效附件<br>Send valid equipment service attachments to the designated recipient | D4 | 1 | 1 | Extension |
| `OHX-ab8d4c224f78` | 为可采购医用器械建立目录档案<br>Create a catalog entry for a medical device available for purchase | D2 | 1 | 1 | Native |

### K02 · 采购及领用申请审批 (5)

Purchase and supply approvals

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-CC-4D73115C` | 由需方发起尚未执行的科间领用请求<br>Initiate a pending interdepartmental requisition as the requester | D1 | 1 | 1 | Native |
| `UT-044D5F41D864` | 审批采购申请<br>Approve a purchase requisition | D2 | 3 | 3 | Native |
| `UT-3D12849CC1D6` | 提交采购申请审核<br>Submit a purchase requisition for review | D1 | 1 | 1 | Native |
| `UT-A720A0EE437F` | 撤回、重提并审批原采购单<br>Withdraw, resubmit and approve the original purchase order | D3 | 1 | 1 | Native |
| `UT-AF2F8B013A88` | 撤回待审采购单<br>Withdraw a purchase order awaiting review | D3 | 1 | 1 | Native |

### K03 · 采购收货、退货及供应商凭证 (5)

Purchase receipts, returns and supplier documents

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `UT-45227B8F789A` | 办理采购退货<br>Process a purchase return | D2 | 6 | 6 | Native |
| `UT-6CF6353C26D1` | 核验采购与供应商凭证关系<br>Verify links between purchases and supplier documents | D2 | 6 | 6 | Native |
| `UT-9A83A564E7A9` | 关联供应商收货凭证<br>Link a supplier receipt | D2 | 1 | 1 | Native |
| `UT-E293FAE68114` | 办理采购收货入库<br>Receive purchased items into stock | D2 | 6 | 6 | Native |
| `UT-F42A2DE9BEA3` | 核查采购退货链<br>Trace a purchase return through its records | D2 | 6 | 6 | Native |

### K04 · 科室出库、院内调拨与退库 (7)

Stock issues, transfers and returns

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-CC-01C19982` | 药房签收病区退回的原领用药品<br>Acknowledge ward medication returns at the pharmacy | D2 | 1 | 1 | Native |
| `EXP-CC-C14734F4` | 病区发起已领用未消耗药品退库请求<br>Request return of issued but unused ward medications | D1 | 1 | 1 | Native |
| `EXP-MH-C122435D` | 核销实际临床处置耗材与库房出账<br>Reconcile supplies used in a procedure against stock issues | D1 | 1 | 1 | Native |
| `L10` | 核对病区补给的实际签收批次<br>Verify the batches received for a ward replenishment | D3 | 1 | 1 | Native |
| `UT-21695ECA9DF0` | 办理行政领用出库<br>Issue supplies for administrative use | D2 | 6 | 6 | Native |
| `UT-4414CED89ABB` | 审批药房领药出库单<br>Approve a pharmacy stock issue | D2 | 6 | 6 | Native |
| `UT-D7D914C8484E` | 办理院内药品调拨<br>Transfer medication stock within the hospital | D2 | 6 | 6 | Native |

### K05 · 库存批号、盘存、期初与补货 (9)

Lots, stock counts, opening balances and replenishment

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-CC-1F22423C` | 更正实物库存与系统批号的对应关系<br>Correct the mapping between physical stock and recorded lots | D2 | 1 | 1 | Native |
| `EXP-CC-4190A87E` | 配置一个库房的补货触发阈值<br>Configure a store's replenishment threshold | D1 | 1 | 1 | Native |
| `EXP-CC-E3F8322C` | 按厂家勘误更正指定库存批次有效期<br>Correct a lot expiration date per the manufacturer's notice | D2 | 1 | 1 | Native |
| `UT-0AA760480CC3` | 核对可参与期初建账的物品<br>Identify items eligible for opening stock | D2 | 1 | 1 | Native |
| `UT-1BA31C1DC0A6` | 核实库存流水的库位和去向<br>Verify stock movement locations and destinations | D1 | 1 | 1 | Native |
| `UT-2732EBB59FEB` | 核对库存期间收发存<br>Reconcile stock receipts, issues and balances for a period | D3 | 6 | 6 | Native |
| `UT-4CBA4EB4656A` | 核对期初库存建账单<br>Check the opening stock document | D2 | 1 | 1 | Native |
| `UT-9C99D13442F1` | 办理库存盘点审核<br>Review a physical inventory count | D2 | 6 | 6 | Native |
| `UT-F3AC00B72E51` | 核实库存数量与入库来源<br>Verify stock quantity and receipt source | D1 | 6 | 6 | Native |

### K06 · 药品入库与审核 (4)

Medication receipts and review

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `UT-9D6C4487E29B` | 审批药品入库单<br>Approve a medication stock receipt | D2 | 6 | 6 | Native |
| `UT-B6B51027B686` | 办理药品直接入库<br>Receive medications directly into stock | D2 | 6 | 6 | Native |
| `UT-BA493110E879` | 提交药品入库单待审<br>Submit a medication receipt for review | D1 | 6 | 6 | Native |
| `UT-D4629C674F23` | 撤回本人待批入库单<br>Withdraw one's own stock receipt pending approval | D3 | 6 | 6 | Native |

[Back to categories / 返回分类](#index)

<a id="cat-l"></a>

## L · Operations, reporting & master data / 院务运营、统计与主数据

**55 tasks** · 7 workflows · 216 conditions

### L01 · 临床编码、字典与病历配置 (9)

Clinical codes, dictionaries and chart configuration

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-MH-1F240FFF` | 建立本地临床术语到标准码的规范映射<br>Map a local clinical term to a standard code | D2 | 1 | 1 | Native |
| `EXP-MH-99B58F7D` | 发布指定用途的医学值集定义<br>Publish a medical value set for a specified purpose | D1 | 1 | 1 | Native |
| `EXP-MH-E3A28E23` | 配置哪些文书字段进入纵向病历摘要<br>Choose document fields for the longitudinal chart summary | D1 | 1 | 1 | Native |
| `EXP-MH-F01B874D` | 登记有明确版本和 URI 的医学编码体系<br>Register a medical coding system with a version and URI | D1 | 1 | 1 | Native |
| `UT-787DBEE4C6BF` | 核对影像类别字典<br>Verify the imaging category dictionary | D2 | 1 | 1 | Native |
| `UT-9CB53FF3E56E` | 核对执行频次字典<br>Verify the frequency dictionary | D2 | 1 | 1 | Native |
| `UT-A233AA29EB81` | 核对检验计量单位字典<br>Verify the lab unit dictionary | D2 | 6 | 6 | Native |
| `UT-B4A770B0D7F6` | 核对诊断编码字典<br>Verify the diagnosis code dictionary | D2 | 1 | 1 | Native |
| `UT-F7CDFC151556` | 核对专科代码字典<br>Verify the specialty code dictionary | D2 | 1 | 1 | Native |

### L02 · 检验、影像、药械及服务目录 (7)

Lab, imaging, drug, device and service catalogs

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `OHX-7ae3e92a37aa` | 绑定诊疗服务项目和执行设备<br>Link a clinical service to the equipment used | D1 | 1 | 1 | Native |
| `UT-0B855A436A93` | 核对检验项目目录<br>Check the laboratory test catalog | D2 | 6 | 6 | Native |
| `UT-0E87E3973D34` | 核对医疗服务项目目录<br>Check the medical service catalog | D2 | 1 | 1 | Native |
| `UT-1AA7AC8D9351` | 核对影像项目目录<br>Check the imaging catalog | D2 | 1 | 1 | Native |
| `UT-9460F8BE86B0` | 核对药品目录条目<br>Check a drug catalog entry | D2 | 6 | 6 | Native |
| `UT-9BE84D3D220A` | 核对器械目录<br>Check the medical device catalog | D2 | 1 | 1 | Native |
| `UT-B2F4019B7E4C` | 核对检验结果字段与参考规则<br>Verify lab result fields and reference rules | D2 | 6 | 6 | Native |

### L03 · 院区、科室、地点及行政资源 (14)

Campuses, departments, locations and resources

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `UT-0E93F19CC218` | 登记门诊科室目录<br>Register an outpatient department in the directory | D1 | 6 | 6 | Native |
| `UT-0ECCC3300183` | 移除未使用的误建门诊资源<br>Remove an unused outpatient resource created in error | D1 | 6 | 6 | Native |
| `UT-258D2DD5E15B` | 更正服务地点地址<br>Correct a service location address | D2 | 2 | 2 | Native |
| `UT-2A8D73798F32` | 更正科室目录资料<br>Correct a department directory entry | D2 | 6 | 6 | Native |
| `UT-2BB157F9D86D` | 核实机构开设专科<br>Verify which specialties a facility offers | D1 | 1 | 1 | Native |
| `UT-2E03D84E7F42` | 核查病区所属院区<br>Check which campus a ward belongs to | D2 | 1 | 1 | Native |
| `UT-3F2DF3CBDFB2` | 停用无引用服务地点<br>Deactivate an unreferenced service location | D1 | 2 | 2 | Native |
| `UT-45E57D3C225F` | 核对门诊行政资源配置<br>Verify outpatient administrative resource settings | D2 | 6 | 6 | Native |
| `UT-516DDCC89AE6` | 新建门诊行政资源<br>Create an outpatient administrative resource | D1 | 6 | 6 | Native |
| `UT-C956B862716B` | 核对床位病区归属<br>Verify a bed's ward assignment | D2 | 6 | 6 | Native |
| `UT-CEB4CD0C9379` | 核查住院单元所属院区<br>Check the campus of an inpatient unit | D2 | 1 | 1 | Native |
| `UT-EAE6FED63B73` | 登记门诊服务地点<br>Register an outpatient service location | D1 | 2 | 2 | Native |
| `UT-EE6C39710EC8` | 调整门诊默认复诊时长<br>Adjust the default outpatient follow-up duration | D2 | 6 | 6 | Native |
| `UT-FD8CEC4D7D7A` | 下线未使用科室<br>Deactivate an unused department | D1 | 6 | 6 | Native |

### L04 · 执业人员、专科和用户映射 (3)

Practitioners, specialties and user mapping

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `UT-0CE818E634EA` | 核对执业人员所属机构及有效性<br>Verify a practitioner's affiliation and active status | D2 | 1 | 1 | Native |
| `UT-5AC21DEB6E4F` | 核验用户与执业者映射<br>Check user-to-practitioner mapping | D2 | 2 | 2 | Native |
| `UT-A2B264FB77E3` | 核对执业者所属专科<br>Verify a practitioner's specialty | D2 | 1 | 1 | Native |

### L05 · 院务台账、业务报表与工作量 (14)

Hospital registers, reports and workload

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `OHX-5fd41b161f84` | 提取处方点评抽查清单<br>Extract a prescription review sample list | D1 | 1 | 1 | Native |
| `OHX-fc8cd0c02bee` | 按护理执行事实核对护士工作量<br>Check nursing workload against actual care delivered | D2 | 1 | 1 | Native |
| `UT-007811FB1C0E` | 汇总门诊收费报表金额<br>Total the amounts in an outpatient billing report | D3 | 1 | 1 | Native |
| `UT-31F69C622377` | 核查病区当前在院名册<br>Check the current inpatient roster for a ward | D2 | 12 | 14 | Native |
| `UT-3D2646F1D192` | 核对期间检验台账<br>Verify the laboratory log for a period | D3 | 12 | 24 | Native |
| `UT-59EC10D261DC` | 汇总按入院日划定的住院队列<br>Summarize an inpatient cohort by admission date | D3 | 12 | 14 | Native |
| `UT-6916FF64AC38` | 汇总期间接诊文书<br>Summarize consultation notes for a period | D3 | 5 | 5 | Native |
| `UT-6B266B20D4B5` | 核查门诊收费报表明细<br>Check the line items of an outpatient billing report | D2 | 1 | 1 | Native |
| `UT-702CA3EB4BD6` | 汇总期间患者登记<br>Summarize patient registrations for a period | D3 | 12 | 12 | Native |
| `UT-7584AA964312` | 核查门诊挂号报表明细<br>Check the line items of an outpatient registration report | D2 | 1 | 1 | Native |
| `UT-7F66B7C01870` | 核对出院队列与平均住院日<br>Verify the discharge cohort and average length of stay | D2 | 5 | 5 | Native |
| `UT-ADCF5C61E4AB` | 汇总门诊挂号数量和收入<br>Total outpatient registrations and revenue | D3 | 1 | 1 | Native |
| `UT-B4B86E930852` | 汇总期间编码药品医嘱<br>Summarize coded medication orders for a period | D3 | 6 | 6 | Native |
| `UT-DF2CC9475BE3` | 汇总期间就诊登记<br>Summarize encounter registrations for a period | D3 | 18 | 20 | Native |

### L06 · 供应商主数据与启用状态 (4)

Supplier records and activation

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `UT-9CB4CA0BE2D9` | 调整供应商启用状态<br>Change a supplier's active status | D2 | 1 | 1 | Native |
| `UT-BDB2DC24A913` | 核对供应商档案<br>Verify a supplier record | D2 | 6 | 6 | Native |
| `UT-EFCDCB6C7E77` | 建立供应商档案<br>Create a supplier record | D2 | 1 | 1 | Native |
| `UT-F97EB55371B6` | 更正供应商备注<br>Correct a supplier note | D2 | 1 | 1 | Native |

### L07 · 患者行政问题、投诉与体验 (4)

Administrative issues, complaints and patient experience

| ID | Title / 原题 | Level | Sites | Runs | Backend |
| --- | --- | :---: | ---: | ---: | --- |
| `EXP-OH-6FC407D4` | 按补件回执关闭同一患者行政问题<br>Close the same patient administrative issue using a document receipt | D1 | 1 | 1 | Extension |
| `EXP-OH-F1BC8DDE` | 为需跟进的患者行政问题立项<br>Open a patient administrative issue for follow-up | D1 | 1 | 1 | Extension |
| `S030` | 按就诊证据登记投诉并转办<br>Record and route a complaint using encounter evidence | D3 | 1 | 1 | Extension |
| `S045` | 按有效问卷汇总门诊体验<br>Summarize outpatient experiences from valid questionnaires | D3 | 1 | 1 | Extension |

[Back to categories / 返回分类](#index)
