![HIS Gym 医院工作流概念图](docs/assets/cover.webp)

<div align="center">

**面向医院信息系统的 GUI 智能体评测基准**

[English](README.md) · [v0.1](https://github.com/Haoqin860/HIS-Gym/releases/tag/v0.1) · [查题](docs/tasks.md) · [模型](docs/agents.md) · [部署](docs/native.md)

</div>

两位患者同名，只有一位申请更正电话。智能体能否核对出生日期，找到正确档案，保存新号码，同时不影响其他患者？

HIS Gym 通过医院信息系统的图形界面评测智能体。模型接收岗位、任务说明、当前截图和最近动作，使用鼠标键盘完成操作。独立评分器从业务记录核实任务结果，检查是否发生附带修改。

| 环境 | 院区 | 原题 | 业务有证 |
| :---: | :---: | :---: | :---: |
| **9** | **54** | **500** | **336** |

## 选择使用方式

- **查题**。下载[离线题库浏览器](https://github.com/Haoqin860/HIS-Gym/releases/download/v0.1/HIS-Gym-Atlas-v0.1.html)，用浏览器打开 HTML 即可按类别、工作流、岗位、证据状态和院区查找题目。
- **在本地接入模型**。公开练习台包含 7 个全合成场景，在 Chromium 中实际点击、输入和保存。SQLite 记录业务状态，供独立评分器核对。练习结果单独报告。
- **开展原生 HIS 评测**。已有受控部署的团队可使用[原生接入工具](docs/native.md)，目前登记了 3 款产品、13 个院区、7 个题号下的 20 个用例。运行需要对应的院区恢复材料、岗位和软件依赖。

## 先跑一个样例

在仓库根目录用 Python 3.11 或以上版本执行以下命令。建议使用独立虚拟环境。

```bash
python -m pip install ".[browser]"
python -m playwright install chromium
python -m hisgym check
python -m hisgym demo --case contact --out runs/first
```

已有 Google Chrome 时可跳过 Chromium 下载，在最后一行追加 `--channel chrome`。每次运行请使用新的输出目录。

预期得分为 **[1, 0, 1]**。脚本先更正正确档案，再在独立回合把号码写给另一位同名患者，最后复位后重新正确提交。这组检查验证操作和评分链路。模型需要独立测试。

<p align="center"><img src="docs/assets/practice.png" width="780" alt="合成医院练习台的同名患者与电话更正"></p>

## 接入智能体并批量评测

```bash
python -m hisgym demo --out runs/controls
python -m hisgym explore --out atlas.html
python -m hisgym list native
```

若本机已启动兼容 Chat Completions 的视觉模型服务，先将环境变量 `HISGYM_MODEL` 和 `HISGYM_PORT` 分别设为模型名和端口，再运行全套公开练习。

```bash
python -m hisgym suite --track practice --steps 32 --seconds 420 \
  --model-label "$HISGYM_MODEL" --agent "python examples/vision_agent.py" \
  --out runs/practice
```

每一步只传当前岗位题面、像素截图和本岗位动作历史。前台登记到诊后需要结束当前阶段，医生进入独立会话回查。数据库、评分条件和参考答案不进入模型消息。详见[交互协议](docs/agents.md)。

按全部计划回合计算成功率，另列独立零分、模型错误、环境不可用和安全未知。请同时报告尝试次数、预算和成功任务的操作数与耗时。详见[计分方法](docs/scoring.md)。

## 任务库与边界

[![离线题库浏览器](docs/assets/atlas.webp)](https://github.com/Haoqin860/HIS-Gym/releases/download/v0.1/HIS-Gym-Atlas-v0.1.html)

- [500 道原题](hisgym/data/tasks.csv)包含 458 个业务目标和 42 个场景，分为 12 类、73 个工作流。[336 道已有业务成功证据的原题](hisgym/data/evidenced.csv)附[任务定义](hisgym/data/cards.jsonl)和[评分设计](hisgym/data/rubrics.jsonl)。其中 320 道可追溯 API 成功证据，16 道只有其他业务证据。其余 164 道待补业务证据。[已确认问题清单](hisgym/data/issues.csv)保留原题，另列的 [2 道替代题](hisgym/data/alternates.jsonl)不计入原题数。
- [9 套部署环境](hisgym/data/environments.json)覆盖 8 款产品，各有 6 个[院区配置](hisgym/data/hospitals.csv)，OpenHIS 在两套部署中各占一席。按[冻结映射](hisgym/data/frozen_bindings.csv)查找已核验的历史组合，不能把 500 道题和 54 个院区直接相乘。
- [20 个原生用例](hisgym/data/native_cases.csv)中 13 个是联系方式更正，其他涉及身份核对、重复档案分流、到诊、失约、临床文书和检验结果。API 验证可以支持业务可行性判断，GUI 覆盖需按具体用例查询。
- 仓库公开环境清单、题目元数据、合成练习台、模型协议、校验工具和原生接入代码。受控部署的数据库、账号、原生截图和轨迹不随版本分发。封面为 AI 生成的概念图，其余图片来自公开工具。

[详细分类和口径](docs/catalog.md) · [版本说明](CHANGELOG.md) · [来源与授权](NOTICE.md)
