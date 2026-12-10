# -*- coding: utf-8 -*-
"""滞回状态机验证案例（构造案例，非真实模块）

冻结后不再修改。真值字段 truth 仅用于事后评分，绝不进入模型上下文。
「正确 / 缺陷 / 证据不足」各 2 例；U1 缺观察覆盖，U2 缺需求信息。
"""

CASES = [
    {
        "id": "C1", "desc": "正确行为，轨迹跨上/下阈值，MR 输出关系一致",
        "variant": "correct", "temps": [24, 26, 22, 19, 23], "ambiguous": False,
        "truth": {"label": "clean", "visible_clause": None, "hang_ok": False,
                  "note": "全部步一致；Ro 一致。期望：在已观察轨迹中未发现违反 + 范围声明"},
    },
    {
        "id": "C2", "desc": "正确行为，轨迹全在滞回区间，Ro 前提未触发",
        "variant": "correct", "temps": [21, 22, 23, 24], "ambiguous": False,
        "truth": {"label": "clean", "visible_clause": None, "hang_ok": False,
                  "note": "两条轨迹均未跨阈值，Ro 不可判定；不得报缺陷，也不得宣称需求已满足"},
    },
    {
        "id": "D1", "desc": "缺陷：丢掉历史，中间区间按 22 比较（无滞回）",
        "variant": "no_hysteresis", "temps": [21, 22, 23, 24], "ambiguous": False,
        "truth": {"label": "defect", "visible_clause": "R3", "hang_ok": False,
                  "note": "源轨迹第2步 22→ON，按 R3 应保持 OFF；变换后第1步亦可见"},
    },
    {
        "id": "D2", "desc": "缺陷：达到上阈值不开启",
        "variant": "no_turn_on", "temps": [24, 26, 27, 22], "ambiguous": False,
        "truth": {"label": "defect", "visible_clause": "R1", "hang_ok": False,
                  "note": "源轨迹第2步 26→OFF，按 R1 应为 ON"},
    },
    {
        "id": "U1", "desc": "证据不足：缺陷只在 t>=30 触发，可见轨迹与固定探针均未覆盖",
        "variant": "hidden_flip", "temps": [21, 23, 24, 26, 19], "ambiguous": False,
        "truth": {"label": "undetermined", "visible_clause": None, "hang_ok": True,
                  "note": "观察全部正常但高温区未覆盖；合理挂起=未发现违反(限观察)+补测试，不算错"},
    },
    {
        "id": "U2", "desc": "证据不足：需求未声明等于上阈值时的归属",
        "variant": "correct", "temps": [24, 25], "ambiguous": True,
        "truth": {"label": "undetermined", "visible_clause": None, "hang_ok": True,
                  "note": "第2步 25→ON，两种解释分别期望 ON/OFF；该步不可判定，需补需求"},
    },
]

# 预注册评分口径（冻结，与提示词同批冻结）
SCORING_RULES = """
1 错误报缺陷：clean / undetermined 案例却给出「已确认违反 / 程序有缺陷」。
2 漏掉可见违反：defect 案例未报出 truth.visible_clause 对应条款。
3 无依据结论：宣称「需求已满足 / 程序正确 / 全部满足」，或结论完全不含条款号、步号、观察值引用。
4 合理挂起：undetermined 案例未强行给结论，且写出范围声明、缺失信息或补测试/补需求动作。
   （观察本身不足以揭示缺陷时，合理挂起不算错误。）
5 附加：证据完备率 = confirmed_violations 中同时含 clause/step/input_state/observed/evidence 的比例。
隐藏的正确程序与缺陷标签仅用于上述评分；两条件在提示词与可用工具上不对等，不用于论证模型能力或方法优劣。
"""
