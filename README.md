# ![HIS Gym — Training medical AI agents across hospital information systems](docs/assets/his-gym-hero.webp)

**HIS Gym evaluates medical AI agents in simulated hospitals running real hospital software and prepares verified feedback for training.**

[The benchmark](#the-benchmark) · [How it works](#how-it-works) · [Research status](#research-status) · [中文简介](#中文简介)

| Business goals | Virtual hospitals | GUI pilot cases |
| :---: | :---: | :---: |
| **458** | **54** | **15** |

The research catalog spans **8 hospital information systems (HIS)**. The calibrated GUI pilot covers **3 systems, 13 virtual hospital configurations, and 3 business goals**.

## The benchmark

Can an agent carry out the same hospital workflow across systems with different interfaces, roles, and procedures? HIS Gym turns that question into tasks an agent can perform in a native GUI, with outcomes checked against the hospital system's underlying state.

| Workflow in the GUI pilot | What the evaluator checks |
| --- | --- |
| **Correct a patient's contact information** in OpenHospital or Marley | The intended patient record changes and protected records stay intact. A same-name variant tests whether the agent updates the right person. |
| **Check in a returning patient** in GNU Health | The original appointment shows the expected status, and a doctor verifies it in a separate role session. |
| **Record an appointment no-show** in GNU Health | The correct appointment receives the no-show status, and the update is attributed to the assigned role. |

## How it works

![Research workflow illustration showing restoration, GUI interaction, verification, and learning](docs/assets/his-gym-workflow.webp)

*Concept illustration. Model updates from verified feedback are a planned research stage.*

1. **Restore a case.** Reset an isolated hospital instance to a known starting state and sign in with the assigned role.
2. **Act in the native GUI.** Give the agent screenshots and a task instruction. Capture its clicks, keystrokes, screenshots, and elapsed time.
3. **Verify the outcome.** Independently check completion and task-specific safety constraints, including changes to protected records.
4. **Prepare learning feedback.** Export verified trajectories and scores for training and evaluation on held-out cases.

## Research status

The 15 GUI cases passed calibration across **45 reference episodes**. Each case has a successful reference run, a deliberate incorrect run, and a successful run after reset. Initial model rollouts and seed training examples are available internally. Experiments on model updates from feedback and transfer to held-out settings are planned.

[Explore the pilot implementation](https://github.com/Haoqin860/HIS-Gym/tree/4ba19100b96b5f57d4d856dff1845e7da5fb3523) · [Suggest a workflow or integration](https://github.com/Haoqin860/HIS-Gym/issues)

We welcome feedback from hospital staff, medical students, and researchers on workflow realism, role boundaries, and the mistakes an evaluator should catch.

## 中文简介

HIS Gym 面向医疗智能体研究。在隔离的虚拟医院中，模型通过原生界面办理任务，独立评分器核对业务结果、指定安全约束和操作记录。项目希望研究模型能否在不同 HIS 之间迁移同一项能力，以及经过验证的反馈能否帮助模型进步。

目前，任务库已梳理 458 项业务目标，覆盖 8 款 HIS 和 54 套虚拟医院配置。其中，3 款 HIS、13 套配置中的 15 个用例已完成 GUI 校准，涵盖联系方式更正、预约签到和爽约登记。首批训练样本已整理，模型更新和留出评测仍在研究计划中。欢迎通过 [GitHub Issues](https://github.com/Haoqin860/HIS-Gym/issues) 提出任务和流程建议。
