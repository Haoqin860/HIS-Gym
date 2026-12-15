"""Join frozen cards to review prompts by workflow. These prompts are never model inputs."""

from .catalog import by_id, load
from .fixtures import ALL_TASKS, rule_for

# Each tuple names the independent evidence and a plausible false positive.
OPERATIONS = {
    "录入、变更或执行": ("原对象读回、前后差分与提交身份", "仅填表未提交，或重复提交后终值相同"),
    "查阅与辨别": ("提交字段逐一对回来源记录和可见版本", "内容正确但抄自同名对象，或顺带披露其他字段"),
    "审批与状态流转": ("原单状态序列、执行角色和生效时间", "仅创建申请，或跳过必需前置审批"),
    "按场景核验": ("按任务卡拆出对象、来源、必要动作和交付字段", "答案文字正确但缺一条必需依据"),
    "汇总与核算": ("独立取全集明细，重算分子、分母与冲销项", "漏一行且重复一行，合计碰巧相等"),
    "交接与协同": ("原单、发出事件、接收方独立会话与回查结果", "发送方自认签收，接收方没有看到原单"),
    "纵向查证/核算": ("同次住院逐条按发布时间过滤，核对来源和替代链", "以截止后补录的历史事件作答"),
    "读取与核对": ("按对象键联接两份清单并验证完整差集", "答案数量正确，集合中混入错误对象"),
    "文书记录": ("正文、版本、签发或草稿状态和原就诊关联", "正文逐字相同但创建两份或绑定错误就诊"),
    "跨系统业务闭环": ("跨系统业务键、状态先后与双方独立读回", "仅一侧完成或两侧误用不同业务键"),
}


def blueprints():
    workflows = by_id("workflow_checks.csv", "workflow")
    cards = by_id("cards.jsonl")
    rules = by_id("rubrics.jsonl")
    reviews = by_id("review_rules.jsonl")
    foils = load("review_foils.json")
    updates = load("evidence_updates.json")
    issues = by_id("issues.csv")
    practice = {t.task: k for k, t in ALL_TASKS.items()}
    for task in load("tasks.csv"):
        key = task["id"]
        observation, trap = OPERATIONS[task["operation_zh"]]
        yield {
            **task,
            **workflows[task["workflow"]],
            "observe_zh": observation,
            "process_foil_zh": trap,
            "objective_zh": cards.get(key, {}).get("objective_zh", task["title_zh"]),
            "evidence_update": updates.get(key),
            "issue_zh": issues.get(key, {}).get("issue_zh", ""),
            "catalog_rule": rules.get(key),
            "review_rule": reviews.get(key),
            "foil_keys": foils.get(key),
            "practice_selector": practice.get(key),
            "practice_rule": rule_for(practice[key]) if key in practice else None,
        }
