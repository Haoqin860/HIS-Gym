![HIS-Hub · 通过图形界面操作医院信息系统的智能体评测基准](docs/assets/his-hub.webp)

<div align="center">

**面向医院信息系统操作的 GUI 智能体评测基准**

[English](README.md)　·　**简体中文**　·　[下载离线题库](https://github.com/Haoqin860/HIS-Hub/releases/download/v0.2.0/HIS-Hub-Atlas-v0.2.0.html)　·　[500 道题](docs/tasks.md)　·　[评分协议](docs/scoring.md)　·　[接入模型](docs/agents.md)

[![公开工具测试](https://github.com/Haoqin860/HIS-Hub/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/Haoqin860/HIS-Hub/actions/workflows/check.yml) [![版本 v0.2.0](https://img.shields.io/badge/HIS--Hub-v0.2.0-06796e)](https://github.com/Haoqin860/HIS-Hub/releases/tag/v0.2.0) [![Python 3.11 及以上](https://img.shields.io/badge/Python-3.11%2B-184660)](pyproject.toml)

</div>

<p align="center">
  <a href="docs/catalog.md"><img src="docs/assets/deployments-zh.svg" width="356" alt="9 套 HIS 部署 · 8 种独立产品 · 54 家虚拟医院"></a>
  <a href="docs/tasks.md"><img src="docs/assets/bank-zh.svg" width="356" alt="500 道原题 · 12 大类 · 73 个工作流"></a>
</p>

**HIS-Hub** 评测智能体能否在医院信息系统中完成实际业务。模型根据任务说明和屏幕截图操作鼠标、键盘。独立评分器核对业务记录、查阅结果和交接内容，并检查有没有改动不该动的数据。

**9 套部署来自 8 种 HIS 产品**，其中 OpenHIS 有两套独立配置。每套部署包含 6 类医院，共 **54 家虚拟医院**。500 道原题全部纳入评测，每个模型完整跑一遍，共 **1,856 个评测条件**。

> **[下载中英双语离线题库](https://github.com/Haoqin860/HIS-Hub/releases/download/v0.2.0/HIS-Hub-Atlas-v0.2.0.html)**，用浏览器打开 HTML 文件即可。支持中英文搜索、医院筛选和交互式评分模拟，无需联网或安装 Python。

## 500 道题考什么

题库包含 **458 个业务目标**和 **42 道场景题**。点击分类，可以查看对应的工作流、题号、题目和医院覆盖情况。

| 业务分类 | 题数 | 工作流 |
| --- | ---: | ---: |
| [A · 患者身份、挂号与门诊流转](docs/tasks.md#cat-a) | 44 | 7 |
| [B · 住院与床位流转](docs/tasks.md#cat-b) | 25 | 3 |
| [C · 病历文书、转诊与交接](docs/tasks.md#cat-c) | 33 | 6 |
| [D · 护理与床旁监护](docs/tasks.md#cat-d) | 27 | 6 |
| [E · 检验、标本与病理](docs/tasks.md#cat-e) | 35 | 5 |
| [F · 影像、手术与医技](docs/tasks.md#cat-f) | 38 | 7 |
| [G · 医嘱、临床药学与发药](docs/tasks.md#cat-g) | 35 | 5 |
| [H · 专科、康复与慢病随访](docs/tasks.md#cat-h) | 53 | 7 |
| [I · 预防保健与公共卫生](docs/tasks.md#cat-i) | 32 | 5 |
| [J · 收费、结算与医保](docs/tasks.md#cat-j) | 89 | 9 |
| [K · 采购、库存与设备资产](docs/tasks.md#cat-k) | 34 | 6 |
| [L · 院务运营、统计与主数据](docs/tasks.md#cat-l) | 55 | 7 |
| **合计** | **500** | **73** |

[![HIS-Hub 离线题库，左侧列出 12 类业务，中间是门诊预约任务，右侧演示时段错误时的 45 分判定](docs/assets/atlas-zh.webp)](https://github.com/Haoqin860/HIS-Hub/releases/download/v0.2.0/HIS-Hub-Atlas-v0.2.0.html)

**如果日期改对了，时段却错了呢？** 预约改期示例初始得分为 45/100。点「全部满足」，再取消勾选「受保护的业务记录保持不变」。即使内容项拿满 100 分，触发安全否决后得分也会归零。英文题名方便检索，正式评测保留中文原题。

## 54 家医院怎么用

同一件事换一家医院，操作流程可能完全不同。我们按医院实际提供的业务分配任务。**314 道**面向单家医院，**186 道**覆盖多家医院，其中 **42 道**跨 HIS 部署，**3 道**在全部 54 家医院进行。

[![54 家虚拟医院的任务分布，每个格子标明该院的去重题数，右侧两列统计每套部署的去重题数和评测条件数](docs/assets/hospitals-zh.svg)](hishub/data/hospitals.csv)

六类医院分别为一级／社区、二级综合、三级综合、中医、妇幼和康复。题目与医院形成 **1,688 个组合**，部分组合包含多个变体。每个模型完整评测一遍，共 **1,856 个条件**。

- **同一道题换家医院还能办成吗？** 186 道跨院题形成 9,604 个同题医院配对，可统计两边都成功、只成功一边和两边都失败的比例。
- **哪些结果来自原生 HIS？** 438 道题使用原生后台，62 道题使用明确标注的医院扩展。评分报告进一步按下表三种操作界面拆分。
- **通用题会不会拉高总分？** 每道原题在主指标里固定占 **1/500**。一道题即使在几十家医院重复考核，权重也和单院题相同。

| 操作界面与业务后台 | 涉及原题¹ | 评测条件 |
| --- | ---: | ---: |
| HIS 原生界面 · 原生后台 | 164 | 1,004 |
| 岗位工作台 · 原生后台 | 280 | 770 |
| 医院业务扩展 · 扩展后台 | 62 | 82 |
| **全题库** | **500** | **1,856** |

¹ 有 6 道题同时使用原生界面和岗位工作台。每个评测条件仅归属一行。[分配与配对设计](docs/catalog.md) · [500 × 54 分配矩阵](hishub/data/site-matrix.csv)

## 本地快速体验

使用 Python 3.11 或更高版本。以下命令在源码目录运行，浏览题库、核对评分公式和生成报告只依赖标准库。

```bash
git clone https://github.com/Haoqin860/HIS-Hub.git
cd HIS-Hub
python3 -m venv .venv
source .venv/bin/activate
python -m hishub check
python -m hishub example
python -m hishub explore --out atlas.html
```

示例选取 OpenClinic GA 社区医院的[调整原门诊预约时间](docs/tasks.md#cat-a)（UT-5E87757DC5AF）。找对原预约得 20 分，日期正确得 25 分，时段和日历复核未通过。最终**部分分为 45/100，严格得分为 0**。

<details>
<summary><strong>检索题目、检查评分规则或复算成绩</strong></summary>

```bash
python -m hishub list tasks --category J
python -m hishub show UT-5E87757DC5AF --site dx24/openclinicga/com
python -m hishub audit-rules
python -m hishub fixture --out fixture.json
python -m hishub score fixture.json > report.json
```

`fixture.json` 是验证统计逻辑的合成数据。按[成绩文件格式](docs/scoring.md)导出两份相同评测协议下的脱敏记录后，也可以做模型间配对比较。

</details>

<details>
<summary><strong>在 7 个合成练习场景中接入本地模型</strong></summary>

```bash
python -m pip install ".[browser]"
python -m playwright install chromium
python -m hishub demo --case contact --out runs/first
```

每次使用新的输出目录。联系信息练习的脚本对照预期为 **[1, 0, 1]**，依次执行正确修改、误改同名患者、重置后再次正确修改。按照[模型接入指南](docs/agents.md)可把脚本客户端换成本机视觉模型。

</details>

## 后台核验与评分

全库使用 **518 套评分规则**，分配到各评测条件后共有 **7,444 个得分检查点**和 **7,134 项安全检查**。每个条件由指定评分器判定是否严格通过，部分分帮助定位错误。负对照中有 452 个条件拿到至少 75 分，严格判定仍然失败。

| 核验对照 | 预期严格得分 | 符合预期的条件数 |
| --- | :---: | ---: |
| 正确完成 | 1 | 1,856 / 1,856 |
| 近错、遗漏或拒绝对照 | 0 | 1,856 / 1,856 |
| 重置后正确完成 | 1 | 1,856 / 1,856 |
| 空操作 | 0 | 1,856 / 1,856 |

这些数字反映后台业务路径和评分器的对照检查。它们不能证明全部 GUI 路径均已走通，也不能用于推算模型通过率。详见[核验范围与局限](docs/validation.md)。

## 发布范围

**公开版 v0.2.0** 包括双语题库、分配清单、评分规则、统计与配对比较代码、离线浏览器和练习环境。保留的[旧版原生操作适配器](docs/native.md)可在已单独部署的授权环境中运行 20 个用例。

**正式评测**在受控的虚拟医院环境中执行。模型只能看到当前角色、任务说明、截图和交互历史，通过鼠标键盘操作。后台接口供可信程序初始化和核验。医院快照、凭据、参考答案和私有运行记录均不随公开包发布。本版尚无正式模型榜单。

[版本记录](CHANGELOG.md) · [参与贡献](CONTRIBUTING.md) · [引用信息](CITATION.cff) · [来源与许可](NOTICE.md) · [主视觉说明](docs/assets/artwork.md)
