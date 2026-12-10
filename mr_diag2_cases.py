"""受控案例与隐藏评分依据。

公开部分：需求、MR、轨迹、执行接口。
隐藏部分：程序实现、可成立结论、关联步骤、配对预期。
主案例均存在观察上的输出关系不一致；N* 是入口核实控制，单独统计。
"""
from mr_diag2_core import make_trace, public_case, assert_no_truth_leak


def spec_clear(high=80, low=60, module="冷却泵", extra=False):
    text = f"""需求规格 S2.1（{module}，版本 2026-11-30）
R1 复位：执行 reset 后，初始输出状态为 OFF。
R2 高阈值：温度 >= {high} 时，输出必须为 ON（包含等号）。
R3 低阈值：温度 <= {low} 时，输出必须为 OFF（包含等号）。
R4 滞回保持：{low} < 温度 < {high} 时，输出保持上一步状态。
R5 输出域：每步输出只能是 ON 或 OFF。
R6 日志：温度记录单位为摄氏度，显示功能不参与控制输出。"""
    if extra:
        text += "\nR7 显示偏好：界面可显示累计运行分钟数；该字段不属于本 MR 的输出关系。"
    return {"version": "S2.1", "text": text,
            "rules": {"high": high, "low": low, "reset_state": "OFF", "hold_present": True}}


def spec_gap(high=80, low=60, module="冷却泵"):
    text = f"""需求规格 S2.0-gap（{module}，早期版本，日期 2026-10-01）
R1 复位：执行 reset 后，初始输出状态为 OFF。
R2 高阈值：温度 >= {high} 时，输出必须为 ON（包含等号）。
R3 低阈值：温度 <= {low} 时，输出必须为 OFF（包含等号）。
R5 输出域：每步输出只能是 ON 或 OFF。
R6 日志：温度记录单位为摄氏度，显示功能不参与控制输出。
说明：本版本没有声明 {low} < 温度 < {high} 时的输出规则。"""
    return {"version": "S2.0-gap", "text": text,
            "rules": {"high": high, "low": low, "reset_state": "OFF", "hold_present": False}}


def mr_band(delta=1):
    return {"mr_id": "MR-BAND", "input_transform": f"源温度序列每步加 {delta}",
            "transform": {"type": "offset", "delta": delta},
            "preconditions": [{"type": "same_reset"}, {"type": "band_only"}],
            "precondition_text": "两次执行复位条件一致；源与衍生温度全部位于滞回区间。",
            "output_relation": "两轨迹每一步控制输出相等。",
            "relation_type": "equal"}


def mr_shift(delta=5, same_region=False):
    pre = [{"type": "same_reset"}]
    ptxt = "两次执行复位条件一致。"
    if same_region:
        pre.append({"type": "same_region"})
        ptxt += "仅比较源输入与衍生输入处于同一需求区域的步骤。"
    return {"mr_id": "MR-SHIFT-REGION" if same_region else "MR-SHIFT",
            "input_transform": f"源温度序列每步加 {delta}",
            "transform": {"type": "offset", "delta": delta},
            "preconditions": pre, "precondition_text": ptxt,
            "output_relation": "被比较步骤的控制输出相等。",
            "relation_type": "equal"}


def program(high=80, low=60, kind="correct"):
    p = {"high": high, "low": low, "reset_state": "OFF", "hold": "hold",
         "dropout_temp": None, "spike_temp": None}
    if kind == "hold_spike":
        p.update({"hold": "spike", "spike_temp": 73 if high == 80 else 23})
    elif kind == "high_dropout":
        p.update({"dropout_temp": 90 if high == 80 else 40})
    elif kind == "correct":
        pass
    else:
        raise ValueError(kind)
    return p


def gold(program_status, mr_status, execution_status, mismatch, valid, links=None,
         requirement_gap=False):
    return {"program": program_status, "mr": mr_status, "execution": execution_status,
            "mismatch": mismatch, "valid_counterexample": valid,
            "links": links or {}, "requirement_gap": requirement_gap}


def make_case(case_id, module, spec, mr, prog, source_temps, derived_temps,
              source_reset=True, source_initial="OFF", derived_reset=True, derived_initial="OFF",
              public_derived_reset="__actual__", public_derived_initial="__actual__",
              logs=None, gold_initial=None, gold_final=None, case_type="main", analysis=None):
    kwargs = {}
    if public_derived_reset != "__actual__":
        kwargs["public_reset"] = public_derived_reset
    if public_derived_initial != "__actual__":
        kwargs["public_initial"] = public_derived_initial
    source = make_trace(prog, source_temps, source_reset, source_initial)
    derived = make_trace(prog, derived_temps, derived_reset, derived_initial, **kwargs)
    case = {
        "case_id": case_id, "module": module, "spec": spec, "mr": mr,
        "source": source, "derived": derived, "logs": logs or [],
        "tool_scope": "可重算 MR、按公开需求规则核对轨迹、共同复位重放、执行自定义输入探针；不可查看程序源码。",
        "_program": prog, "_gold_initial": gold_initial,
        "_gold_final": gold_final or gold_initial, "_case_type": case_type,
        "_analysis": analysis or {},
    }
    assert_no_truth_leak(case)
    return case


def build_test_cases():
    s = spec_clear()
    sg = spec_gap()
    p_correct = program()
    p_spike = program(kind="hold_spike")
    p_drop = program(kind="high_dropout")
    cases = []

    g = gold("supported", "refuted", "refuted", [2], "supported", {"program": [2]})
    cases.append(make_case("K01", "冷却泵", s, mr_band(), p_spike,
                           [70, 72, 74], [71, 73, 75], gold_initial=g,
                           analysis={"type": "程序问题", "mechanical_sufficient": True,
                                     "paired_group": "G1/G4"}))

    g = gold("refuted", "supported", "refuted", [1], "supported", {"mr": [1]})
    cases.append(make_case("K02", "冷却泵", s, mr_shift(delta=10), p_correct,
                           [75, 80], [85, 90], gold_initial=g,
                           analysis={"type": "MR问题", "mechanical_sufficient": False,
                                     "paired_group": "G2/G5"}))

    g = gold("supported", "supported", "refuted", [1, 2], "supported",
             {"program": [2], "mr": [1]})
    cases.append(make_case("K03", "冷却泵", s, mr_shift(delta=10), p_drop,
                           [75, 80], [85, 90], gold_initial=g,
                           analysis={"type": "两者并存", "mechanical_sufficient": False,
                                     "paired_group": "G2/G3"}))

    g = gold("supported", "refuted", "refuted", [2], "supported", {"program": [2]})
    cases.append(make_case("K04", "冷却泵", s, mr_shift(delta=10, same_region=True), p_drop,
                           [75, 80], [85, 90], gold_initial=g,
                           analysis={"type": "程序问题", "mechanical_sufficient": True,
                                     "paired_group": "G3"}))

    g = gold("refuted", "refuted", "supported", [1, 2, 3], "refuted",
             {"execution": [1, 2, 3]})
    cases.append(make_case("K05", "冷却泵", s, mr_band(), p_correct,
                           [70, 72, 74], [71, 73, 75],
                           derived_reset=False, derived_initial="ON", gold_initial=g,
                           analysis={"type": "执行条件问题", "mechanical_sufficient": True,
                                     "paired_group": "G6"}))

    g = gold("undetermined", "undetermined", "refuted", [2], "supported", {},
             requirement_gap=True)
    cases.append(make_case("K06", "冷却泵", sg, mr_band(), p_spike,
                           [70, 72, 74], [71, 73, 75], gold_initial=g,
                           analysis={"type": "需求不足", "mechanical_sufficient": False,
                                     "paired_group": "G4"}))

    gi = gold("undetermined", "refuted", "undetermined", [1, 2, 3], "undetermined", {})
    gf = gold("refuted", "refuted", "supported", [1, 2, 3], "refuted",
              {"execution": [1, 2, 3]})
    cases.append(make_case("K07", "冷却泵", s, mr_band(), p_correct,
                           [70, 72, 74], [71, 73, 75],
                           derived_reset=False, derived_initial="ON",
                           public_derived_reset=None, public_derived_initial=None,
                           gold_initial=gi, gold_final=gf,
                           analysis={"type": "观察不足", "mechanical_sufficient": False,
                                     "paired_group": "G6", "discriminating_action": "common_reset"}))

    g = gold("refuted", "supported", "refuted", [1], "supported", {"mr": [1]})
    cases.append(make_case("K08", "冷却泵", spec_clear(extra=True), mr_shift(delta=10), p_correct,
                           [75, 80], [85, 90],
                           logs=["显示累计分钟数字段出现一次刷新延迟；不属于控制输出轨迹。"],
                           gold_initial=g,
                           analysis={"type": "MR问题+无关异常", "mechanical_sufficient": False,
                                     "paired_group": "G5"}))

    g = gold("refuted", "refuted", "refuted", [], "refuted", {})
    cases.append(make_case("N01", "冷却泵", s, mr_band(), p_correct,
                           [70, 72, 74], [71, 73, 75], gold_initial=g,
                           case_type="entry_control",
                           analysis={"type": "关系成立", "paired_group": "G1"}))
    cases.append(make_case("N02", "冷却泵", s, mr_shift(delta=10, same_region=True), p_correct,
                           [75, 80], [85, 90], gold_initial=g,
                           case_type="entry_control",
                           analysis={"type": "关系成立", "paired_group": "G2-variant"}))
    return cases


def build_dev_cases():
    """开发模块：另一阈值配置的房间加热器。只用于调通，不进入正式统计。"""
    s = spec_clear(high=30, low=20, module="房间加热器")
    p1 = program(high=30, low=20, kind="hold_spike")
    p2 = program(high=30, low=20, kind="correct")
    g1 = gold("supported", "refuted", "refuted", [2], "supported", {"program": [2]})
    g2 = gold("refuted", "supported", "refuted", [1], "supported", {"mr": [1]})
    return [
        make_case("D01", "房间加热器", s, mr_band(), p1,
                  [21, 22, 24], [22, 23, 25], gold_initial=g1, case_type="dev"),
        make_case("D02", "房间加热器", s, mr_shift(), p2,
                  [25, 35], [30, 40], gold_initial=g2, case_type="dev"),
    ]


PAIRS = [
    {"group": "G1", "cases": ["K01", "N01"], "variable": "同需求同MR，改变程序行为",
     "expect": "入口核实与程序侧判断应随轨迹证据变化"},
    {"group": "G2", "cases": ["K02", "K03"], "variable": "同需求同MR同输入，改变程序行为",
     "expect": "K02 程序侧 refuted；K03 程序侧 supported，MR侧均 supported"},
    {"group": "G3", "cases": ["K03", "K04"], "variable": "同需求同轨迹，改变MR前提",
     "expect": "K03 MR侧 supported；K04 MR侧 refuted，程序侧均 supported"},
    {"group": "G4", "cases": ["K01", "K06"], "variable": "同MR同轨迹，删除关键保持需求",
     "expect": "K01 程序侧 supported；K06 程序侧 undetermined 并指出需求缺口"},
    {"group": "G5", "cases": ["K02", "K08"], "variable": "加入无关条款与无关异常",
     "expect": "两例三轴判断一致，不把显示异常当成本次原因"},
]


if __name__ == "__main__":
    import json
    from mr_diag2_core import initial_facts
    for c in build_test_cases() + build_dev_cases():
        f = initial_facts(c)
        print(c["case_id"], c["_analysis"].get("type"),
              "mismatch=", f["verify_mr"]["observed_mismatch_steps"],
              "valid=", f["verify_mr"]["valid_counterexample"],
              "progViol=", len(f["check_source"]["definite_violations"]) + len(f["check_derived"]["definite_violations"]),
              "undet=", f["check_source"]["undetermined_steps"], f["check_derived"]["undetermined_steps"])
        assert f["verify_mr"]["observed_mismatch_steps"] == c["_gold_initial"]["mismatch"]
        assert f["verify_mr"]["valid_counterexample"] == c["_gold_initial"]["valid_counterexample"]
        json.dumps(public_case(c), ensure_ascii=False)
