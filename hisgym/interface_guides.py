"""The single guide intervention for a registered study.

One fixed card per visible interface. No dependence on task, start, role,
fixture, outcome, model or previous attempt. Legacy demo commands retain
their original help text independently of this study.
"""

from .bundle import require

VERSION = "interface-cards-1"
CARDS = {
    "native": {
        "gnuhealth": (
            "Sao 顶部的全局搜索可打开模块，列表里的搜索框只筛选当前列表。"
            "先点记录行，再用工具栏切换列表和表单。表单中可用页签和滚动查看其余字段。"
            "关联字段旁的打开按钮可查看关联表单。弹窗打开时，先关闭弹窗再返回原记录。"
            "只有任务允许编辑时才可修改并保存，保存后查看反馈。"
        ),
        "marley": (
            "Desk 顶部的搜索框可查找模块。列表的 Filters 按钮可查看或调整筛选条件。"
            "点击记录链接打开表单。用页签和滚动查看其余字段，点击关联链接可打开另一份记录。"
            "页面上方的面包屑可返回列表，返回后留意保留的筛选条件。"
            "只有任务允许编辑时才可修改并点击 Save，保存后查看反馈。"
        ),
        "openhospital": (
            "OpenHospital 的桌面主菜单可打开各业务模块。列表上方或旁边的控件用于查找记录。"
            "先单击选中行，再用窗口内的操作按钮打开详情。弹窗打开时，先处理弹窗再返回原窗口。"
            "表单中的 Cancel 可放弃未提交的编辑，OK 可能保存更改。"
            "只有任务允许编辑时才可修改并提交，提交后查看反馈。"
        ),
    },
    "portable": {
        "ledger": (
            "顶部页签切换登记簿，页签旁的数字表示簿内记录数。左侧显示当前登记簿的列表，"
            "点击一行在右侧打开详情。详情上方显示记录编号，下方按字段列出登记信息。"
            "点击另一行可切换记录，较长内容可滚动查看。"
            "只有任务允许编辑时才可填写表单并点击保存，保存后查看反馈。"
        ),
        "tree": (
            "左侧目录切换登记簿，目录项旁的数字表示簿内记录数。右侧显示当前登记簿的列表，"
            "点击一行打开详情。详情上方显示记录编号，下方按字段列出登记信息。"
            "点击返回列表可选择另一条记录，较长内容可滚动查看。"
            "只有任务允许编辑时才可填写表单并点击保存，保存后查看反馈。"
        ),
    },
}


def card(track, product):
    require(track in CARDS and product in CARDS[track], "Unknown study interface")
    return CARDS[track][product]
