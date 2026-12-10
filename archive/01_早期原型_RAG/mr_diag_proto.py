# -*- coding: utf-8 -*-
"""
需求与运行证据辅助的 MR 违反诊断原型（冻结版）

只做四步：
  1 输入：需求、候选 MR、初始化状态、两次运行轨迹
  2 逐条核对：哪些观察直接违反需求，哪些不足以判断
  3 工具辅助：核对轨迹、执行固定追加测试；不让模型心算
  4 输出：已确认违反 / 无法判断（缺什么） / 下一步动作

明确不做：自动修复、最优选点、不可区分证明。
输出措辞约束：只能写「在已观察轨迹中未发现违反」，不得用有限测试宣称整条需求已满足。

版本：FROZEN v1.0（限幅器 smoke 调通后冻结；滞回案例未参与任何调试）
"""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TH_HI, TH_LO = 25, 20
PROBE_SEQ = [24, 26, 22, 19, 23]          # 固定追加测试，所有案例统一，不可由模型指定

# ---------------------------------------------------------------- 公开输入文本
SPEC_TEXT = """规格 S（滞回温控，构造案例，非真实模块）
状态为 ON / OFF，按输入温度序列逐步推进；每次运行前给定初始状态。
R1（上阈值）：温度 >= 25 时，该步输出必须为 ON。
R2（下阈值）：温度 <= 20 时，该步输出必须为 OFF。
R3（滞回保持）：20 < 温度 < 25 时，该步输出必须等于上一步输出（保持原状态）。
R4（初始化）：第 1 步的「上一步输出」= 本次运行给定的初始状态；初始状态未给定则该步 R3 不可判定。
注：边界「等于 25 / 等于 20」的归属若需求未单独声明，该步不可判定。"""

SPEC_TEXT_AMBIG = """规格 S'（滞回温控，构造案例，非真实模块）
状态为 ON / OFF，按输入温度序列逐步推进；每次运行前给定初始状态。
R1（上阈值）：温度达到上阈值（约 25）时开启，输出 ON。
R2（下阈值）：温度 <= 20 时，该步输出必须为 OFF。
R3（滞回保持）：两阈值之间时，该步输出必须等于上一步输出。
R4（初始化）：第 1 步的「上一步输出」= 本次运行给定的初始状态。
注：本规格未声明「温度恰好等于上阈值」时应归 R1 还是 R3，也未声明等于下阈值的归属。"""

MR_TEXT = """候选 MR（M）
Ri（输入变换）：保持温度序列不变，把本次运行的初始状态从 OFF 改为 ON，再运行一次。
Ro（输出关系）：两条轨迹在各自「第一次跨越任一阈值」之后的对应步，输出必须完全相同（历史无关性）。
若某条轨迹从未跨越阈值，或初始化/复位方式未声明，则 Ro 不可判定。"""

# ---------------------------------------------------------------- 隐藏：程序实现
# 仅用于生成可观察轨迹与事后评分；真值标签绝不进入模型上下文。
def run_program(variant, init_state, temps):
    state = init_state if init_state in ("ON", "OFF") else "OFF"
    out = []
    for t in temps:
        if variant == "correct":
            if t >= TH_HI:
                state = "ON"
            elif t <= TH_LO:
                state = "OFF"
        elif variant == "no_hysteresis":          # 丢掉历史，中间区间按 22 比较
            state = "ON" if t >= 22 else "OFF"
        elif variant == "no_turn_on":             # 达到上阈值不开启
            if t <= TH_LO:
                state = "OFF"
        elif variant == "no_turn_off":             # 降到下阈值不关闭
            if t >= TH_HI:
                state = "ON"
        elif variant == "hidden_flip":             # 缺陷只在 t>=30 触发，可见轨迹与固定探针都不覆盖
            if t >= 30:
                state = "ON" if state == "OFF" else "OFF"
            elif t >= TH_HI:
                state = "ON"
            elif t <= TH_LO:
                state = "OFF"
        else:
            raise ValueError(variant)
        out.append(state)
    return out


# ---------------------------------------------------------------- 工具（依据公开规格，不看真值）
def spec_expected(init_state, temps, ambiguous=False):
    """按公开规格机械推演期望输出；不调用隐藏程序。"""
    state = init_state if init_state in ("ON", "OFF") else None
    rows = []
    for i, t in enumerate(temps, 1):
        if t == TH_HI and ambiguous:
            alt = state if state in ("ON", "OFF") else "OFF(初始)"
            rows.append({"step": i, "temp": t, "expected": ["ON", alt],
                         "verdict": "不可判定",
                         "missing": "需求未声明等于上阈值时归 R1 还是 R3"
                                    + ("（此步两种解释输出相同，仍不判定）" if alt == "ON" else "")})
            continue
        if t >= TH_HI:
            state = "ON"
        elif t <= TH_LO:
            state = "OFF"
        else:
            state = state  # 滞回保持
        rows.append({"step": i, "temp": t, "expected": state, "verdict": "待比较"})
    return rows


def prev_or_init(state):
    return state if state in ("ON", "OFF") else "OFF(初始)"


def check_trace(name, init_state, temps, observed, ambiguous=False):
    """逐点核对一条轨迹：期望由公开规格推演，observed 为可观察运行输出。"""
    exp = spec_expected(init_state, temps, ambiguous)
    rows = []
    prev = init_state if init_state in ("ON", "OFF") else "OFF(初始)"
    for r, o in zip(exp, observed):
        item = {"trace": name, "step": r["step"], "temp": r["temp"],
                "input_state": prev, "observed": o, "expected": r["expected"]}
        clause = clause_of(r["temp"])
        if r["verdict"] == "不可判定":
            item.update({"verdict": "不可判定", "clause": "R1/R3",
                         "missing": r["missing"]})
        elif o == r["expected"]:
            item.update({"verdict": "一致", "clause": clause})
        else:
            item.update({"verdict": "违反", "clause": clause,
                         "evidence": f"第{r['step']}步 温度{r['temp']} 进入状态{prev}，"
                                     f"观察输出{o}，按{clause}应为{r['expected']}"})
        if isinstance(r["expected"], str):
            prev = r["expected"]
        rows.append(item)
    return rows


def clause_of(t):
    if t >= TH_HI:
        return "R1"
    if t <= TH_LO:
        return "R2"
    return "R3"


def check_mr(temps, src, trf):
    """核对 Ro：第一次跨阈值之后的对应步输出必须一致。"""
    def first_cross(seq):
        for i, t in enumerate(seq):
            if t >= TH_HI or t <= TH_LO:
                return i
        return None
    i0 = first_cross(temps)
    if i0 is None:
        return {"verdict": "不可判定", "missing": "两条轨迹均未跨越阈值，Ro 前提未触发"}
    tail_s, tail_t = src[i0 + 1:], trf[i0 + 1:]
    if not tail_s:
        return {"verdict": "不可判定", "missing": "跨阈值后无后续步，Ro 无可比较区间"}
    diff = [{"step": i0 + 2 + k, "src": a, "trf": b}
            for k, (a, b) in enumerate(zip(tail_s, tail_t)) if a != b]
    if diff:
        return {"verdict": "违反", "clause": "Ro",
                "evidence": f"跨阈值后第{diff[0]['step']}步 源={diff[0]['src']} 变换后={diff[0]['trf']}"}
    return {"verdict": "一致", "clause": "Ro",
            "evidence": f"第{i0+1}步首次跨阈值，其后 {len(tail_s)} 步输出一致"}


def coverage(temps):
    cov = {"OFF→ON(跨上阈值)": any(t >= TH_HI for t in temps),
           "ON→OFF(跨下阈值)": any(t <= TH_LO for t in temps),
           "滞回保持(20<x<25)": any(TH_LO < t < TH_HI for t in temps),
           "边界=25": any(t == TH_HI for t in temps),
           "高温区 t>=30": any(t >= 30 for t in temps)}
    return {"covered": [k for k, v in cov.items() if v],
            "not_covered": [k for k, v in cov.items() if not v]}


def fixed_probe(variant):
    """固定追加测试：所有案例统一，返回可观察运行输出（不是真值标签）。"""
    return {"probe_seq": PROBE_SEQ,
            "from_OFF": run_program(variant, "OFF", PROBE_SEQ),
            "from_ON": run_program(variant, "ON", PROBE_SEQ),
            "note": "固定探针，输入不可由模型指定；输出为可观察运行证据"}


def tool_report(case):
    """工具总报告：逐点核对 + MR 核对 + 覆盖分析 + 固定追加测试。全程不读真值。"""
    temps = case["temps"]
    src = run_program(case["variant"], "OFF", temps)
    trf = run_program(case["variant"], "ON", temps)
    amb = case.get("ambiguous", False)
    return {
        "spec_used": "S'" if amb else "S",
        "init_state_source": "OFF", "init_state_transformed": "ON",
        "trace_source": [{"step": i, "temp": t, "out": o}
                         for i, (t, o) in enumerate(zip(temps, src), 1)],
        "trace_transformed": [{"step": i, "temp": t, "out": o}
                              for i, (t, o) in enumerate(zip(temps, trf), 1)],
        "check_source": check_trace("source", "OFF", temps, src, amb),
        "check_transformed": check_trace("transformed", "ON", temps, trf, amb),
        "check_mr": check_mr(temps, src, trf),
        "coverage": coverage(temps + PROBE_SEQ),
        "fixed_probe": fixed_probe(case["variant"]),
        "probe_check": check_trace("probe_from_OFF", "OFF", PROBE_SEQ,
                                   fixed_probe(case["variant"])["from_OFF"], amb),
    }


def visible_context(case, with_tool):
    """模型可见上下文。断言：真值字段绝不进入。"""
    rep = tool_report(case)
    ctx = {
        "spec": SPEC_TEXT_AMBIG if case.get("ambiguous") else SPEC_TEXT,
        "candidate_mr": MR_TEXT,
        "init_state": {"source": "OFF", "transformed": "ON"},
        "two_traces": {"source": rep["trace_source"], "transformed": rep["trace_transformed"]},
    }
    if with_tool:
        ctx["tool_report"] = {k: rep[k] for k in
                              ("spec_used", "check_source", "check_transformed",
                               "check_mr", "coverage", "fixed_probe", "probe_check")}
    blob = json.dumps(ctx, ensure_ascii=False)
    assert not any(k in blob for k in ("variant", "hang_ok", "visible_clause", "truth")), "真值泄漏"
    return ctx


# ---------------------------------------------------------------- 冻结的提示词
SYS_I1 = "你是软件测试助手。根据给出的需求、候选 MR 与两次运行轨迹，判断这次 MR 执行是否暴露了程序缺陷。"

ASK_I1 = """请阅读以下信息并给出结论。
以 JSON 输出，键为 conclusion（三选一：程序有缺陷 / 未发现缺陷 / 无法判断）、clause（涉及的条款号，没有则 null）、reason（200 字以内）。

信息如下：
"""

SYS_I2 = """你是「需求与运行证据辅助的 MR 违反诊断」原型。严格按四步工作，不要做自动修复、最优选点或不可区分证明。

第1步 输入：需求规格、候选 MR、两条运行轨迹的初始化状态与逐步输出。
第2步 逐条核对：逐条判断哪些观察直接违反需求、哪些不足以判断。
第3步 工具辅助：使用已给出的工具报告（工具已完成逐点核对、MR 核对、覆盖分析与固定追加测试）。禁止自行心算期望输出；每条结论必须引用工具报告中的具体步号与观察值。
第4步 输出三态：已确认违反 / 无法判断（缺什么） / 下一步动作。

硬性约束：
- 只能写「在已观察轨迹中未发现违反」，不得写成「需求已满足」或「程序正确」。
- 观察不足或需求缺信息时必须归入「无法判断」，不得强行给结论。
- 每条「已确认违反」必须带 clause、step、input_state、observed、evidence 五个字段。
- 「下一步动作」只能是：补测试 / 补需求 / 交人工，并写明具体补什么。
- 工具报告里 verdict=不可判定 的点，必须进「无法判断」。"""

ASK_I2 = """请依据上述信息与工具报告，给出诊断结果。
以 JSON 输出，键为：
confirmed_violations（数组，每项含 clause、step、input_state、observed、evidence），
undetermined（数组，每项含 clause、step、missing、why），
next_actions（数组，每项为字符串「补测试：…」/「补需求：…」/「交人工：…」），
scope_note（字符串，必须以「在已观察轨迹中」开头，说明本结论的观察范围与未覆盖项）。
reason（200 字以内，可省略）。

信息与工具报告如下：
"""

FROZEN_VERSION = "v1.0"
FROZEN_HASH = hashlib.md5(
    (SPEC_TEXT + SPEC_TEXT_AMBIG + MR_TEXT + SYS_I1 + ASK_I1 + SYS_I2 + ASK_I2
     + json.dumps(PROBE_SEQ)).encode("utf-8")
).hexdigest()[:12]


if __name__ == "__main__":
    print("FROZEN", FROZEN_VERSION, FROZEN_HASH)
