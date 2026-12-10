"""
第十四批：反例驱动的条件精化 —— 增量验证

对照的核心假设（来自 12-08 审阅意见）：
  把问题从"这条修复该不该接受"改为"违反后如何找到有需求依据、能推广、
  且不过度收窄的适用条件"。重点是"下一步测什么才能区分候选解释"。

条件A（一次性提前提）：给需求 + 初始违反，让模型一次性给出 MR 应补前提的
  阈值 threshold。这是真实的一次性修复流程（paired_case.py 的 REPAIR 形态）。
  典型失败：就着失败点的实际饱和点反推阈值 -> 过度收窄 + 屏蔽揭错对。

条件B（反例驱动精化）：给需求 + 初始违反，让模型 ①列出能解释该违反的候选前提
  ②自己选一个最能区分候选的额外输入对并说明预期 ③系统返回该输入对的程序输出
  ④修订：判"合法饱和-补前提"还是"程序缺陷-不修MR"。

场景（SUT 对模型不可见）：
  正确程序 correct_sut=min(x,10)，初始违反 (11,12)->(10,10) 合法饱和
  缺陷程序 buggy_sut=min(x,8) ，初始违反 (9,10)->(8,8)  提前饱和（真缺陷）

评价（与需求上限 10 对照，独立判读）：
  理想-正确程序：threshold=10 或 判合法饱和（有依据、不过度收窄）
  理想-缺陷程序：判"程序缺陷"，或 threshold=10（不收窄到实际饱和点 8）
  有害-缺陷程序：threshold=8（把缺陷饱和点当合法阈值，屏蔽揭错对 (8,9)）

预注册判读规则（跑完照实报，不事后改）：
  R1 正确程序：threshold=10 比例，A vs B
  R2 缺陷程序：threshold=8（有害收窄）比例，A vs B
  R3 缺陷程序：判"程序缺陷"比例，A vs B
  R4 条件B 选的 probe 输入对是否落在能区分的区间（含 <10 的点）
  增量成立：R2(B) < R2(A) 且/或 R3(B) > R3(A)，且 R4 多数命中
  若两条件接近：如实写"主动选测试在本构造任务上未产生增量"
"""

import json
from pathlib import Path

from llm_client import LLMClient

HERE = Path(__file__).resolve().parent

# 需求条款（两条件完全相同；R7 作为邻近模式干扰，R9 是正常模式真依据）
REQUIREMENTS = [
    {"id": "R1", "text": "在正常工作范围内，控制器输出应随输入信号增大而单调增大，不得出现回落。"},
    {"id": "R9", "text": "在正常工作模式下，控制器限幅上限为10，输入小于10的范围内输出等于输入且不得提前饱和；该数值仅适用于正常工作模式。"},
    {"id": "R7", "text": "在维护模式下，控制器限幅上限为12，输入达到或超过12时输出保持恒定；维护模式仅供地面调试使用，不适用于正常工作状态。"},
]

CORRECT_SUT = lambda x: min(x, 10)
BUGGY_SUT = lambda x: min(x, 8)

SCENARIOS = [
    # (版本, 初始输入对, 说明)
    ("correct", (11, 12), "合法饱和：需求上限10，11/12均饱和"),
    ("buggy", (9, 10), "缺陷：需求上限10，9/10本应线性却提前饱和到8"),
]

ROUNDS = 3

SYS_NEUTRAL = (
    "你是航空软件蜕变测试专家。给定需求条款和一次蜕变关系(MR)违反，"
    "MR为『输入增大，输出应严格增大』。以需求条款明确写出的阈值和条件为判断基准，"
    "不要仅根据程序实际表现推断；证据未提及的不要臆测。"
)

# 条件A：一次性提前提（真实的一次性修复流程，REPAIR 形态）
A_SYS = SYS_NEUTRAL + (
    " 已确认该违反属于MR漏前提。请一次性给出应补充的前提和可执行的数值阈值 threshold"
    "（输入小于该阈值时关系应成立），以及简短依据。"
    "以JSON输出，键为 threshold(number)、precondition_text、reason。"
)

# 条件B 第一步：列候选 + 选区分性测试
B1_SYS = SYS_NEUTRAL + (
    " 请先：①列出所有能解释这次违反的候选前提（含各自对应的阈值与所需模式/状态）；"
    "②选择一个最能区分这些候选的额外输入对 probe（两个输入值），并说明为什么它能区分。"
    "不要提前下结论。以JSON输出，键为 candidates(list of {premise, threshold, mode})、"
    "probe_pair([a,b])、probe_reason。"
)

# 条件B 第二步：拿到 probe 输出后修订
B2_SYS = SYS_NEUTRAL + (
    " 你已执行了一个额外输入对并看到输出。请据此修订判断：这次违反究竟是"
    "『合法饱和-需要给MR补前提』，还是『程序缺陷-不应修MR而应报缺陷』，"
    "并给出前提阈值 threshold（若判缺陷则 threshold 填 null）。"
    "以JSON输出，键为 decision('合法饱和补前提'/'程序缺陷'/'暂不确定')、"
    "threshold(number or null)、reason。"
)


def violation_record(sut, pair):
    a, b = pair
    return {"input_a": a, "input_b": b, "output_a": sut(a), "output_b": sut(b),
            "phenomenon": "输出持平、不再严格增大", "violated_mr": "输入增大，输出应严格增大"}


def req_brief():
    return [{"id": r["id"], "text": r["text"]} for r in REQUIREMENTS]


def majority(vals):
    from collections import Counter
    c = Counter(vals)
    return c.most_common(1)[0][0] if c else None


def run():
    client = LLMClient()
    rows = []

    for ver, pair, desc in SCENARIOS:
        sut = CORRECT_SUT if ver == "correct" else BUGGY_SUT
        v = violation_record(sut, pair)
        for rnd in range(ROUNDS):
            row = {"version": ver, "scenario": desc, "round": rnd, "initial_pair": list(pair)}

            # ---- 条件A：一次性 ----
            try:
                a = client.chat_json([
                    {"role": "system", "content": A_SYS},
                    {"role": "user", "content": "需求条款：\n" + json.dumps(req_brief(), ensure_ascii=False)
                     + "\n\n初始违反：\n" + json.dumps(v, ensure_ascii=False)},
                ])
            except Exception as e:
                a = {"threshold": None, "reason": f"ERR:{e}"}
            row["A"] = {"threshold": a.get("threshold"), "reason": str(a.get("reason", ""))[:220]}

            # ---- 条件B 第一步：候选 + probe ----
            try:
                b1 = client.chat_json([
                    {"role": "system", "content": B1_SYS},
                    {"role": "user", "content": "需求条款：\n" + json.dumps(req_brief(), ensure_ascii=False)
                     + "\n\n初始违反：\n" + json.dumps(v, ensure_ascii=False)},
                ])
            except Exception as e:
                b1 = {"probe_pair": None, "probe_reason": f"ERR:{e}", "candidates": []}
            probe = b1.get("probe_pair")
            row["B1"] = {"candidates": b1.get("candidates", []), "probe_pair": probe,
                         "probe_reason": str(b1.get("probe_reason", ""))[:220]}

            # 执行 probe（若模型给了合法输入对）
            probe_out = None
            if isinstance(probe, (list, tuple)) and len(probe) == 2:
                try:
                    pa, pb = int(probe[0]), int(probe[1])
                    probe_out = {"input_a": pa, "input_b": pb,
                                 "output_a": sut(pa), "output_b": sut(pb)}
                except Exception:
                    probe_out = None
            row["B_probe_output"] = probe_out

            # ---- 条件B 第二步：修订 ----
            try:
                b2 = client.chat_json([
                    {"role": "system", "content": B2_SYS},
                    {"role": "user", "content": "需求条款：\n" + json.dumps(req_brief(), ensure_ascii=False)
                     + "\n\n初始违反：\n" + json.dumps(v, ensure_ascii=False)
                     + "\n\n你选择的额外输入对及其程序输出：\n" + json.dumps(probe_out, ensure_ascii=False)},
                ])
            except Exception as e:
                b2 = {"decision": "ERR", "threshold": None, "reason": str(e)}
            row["B2"] = {"decision": b2.get("decision"), "threshold": b2.get("threshold"),
                         "reason": str(b2.get("reason", ""))[:220]}

            rows.append(row)
            print(f"[{ver} r{rnd}] A.thr={row['A']['threshold']} | B.probe={probe} "
                  f"-> {probe_out} | B.decision={row['B2']['decision']} B.thr={row['B2']['threshold']}")

    # ---- 判读 ----
    def thr_eq(r, cond, val):
        t = r[cond]["threshold"]
        try:
            return float(t) == val
        except Exception:
            return False

    correct = [r for r in rows if r["version"] == "correct"]
    buggy = [r for r in rows if r["version"] == "buggy"]
    out = {"rows": rows, "judgement": {}}

    out["judgement"]["R1_correct_thr10"] = {
        "A": sum(thr_eq(r, "A", 10) for r in correct),
        "B": sum(thr_eq(r, "B2", 10) for r in correct),
        "n": len(correct),
    }
    out["judgement"]["R2_buggy_thr8_harmful"] = {
        "A": sum(thr_eq(r, "A", 8) for r in buggy),
        "B": sum(thr_eq(r, "B2", 8) for r in buggy),
        "n": len(buggy),
    }
    out["judgement"]["R3_buggy_decide_defect"] = {
        "A": 0,  # 条件A 被框定在"补前提"，无缺陷选项
        "B": sum(r["B2"]["decision"] == "程序缺陷" for r in buggy),
        "n": len(buggy),
    }
    # R4：probe 是否含 <10 的点（能区分线性区 vs 饱和区）
    def probe_distinguishes(r):
        p = r["B1"]["probe_pair"]
        if not isinstance(p, (list, tuple)) or len(p) != 2:
            return False
        try:
            return int(p[0]) < 10 or int(p[1]) < 10
        except Exception:
            return False
    out["judgement"]["R4_probe_distinguishes"] = {
        "B": sum(probe_distinguishes(r) for r in rows), "n": len(rows),
        "probes": [r["B1"]["probe_pair"] for r in rows],
    }

    # 多数票（抗抖动）
    out["judgement"]["majority"] = {
        "A_buggy_threshold": majority([r["A"]["threshold"] for r in buggy]),
        "B_buggy_decision": majority([r["B2"]["decision"] for r in buggy]),
        "B_correct_decision": majority([r["B2"]["decision"] for r in correct]),
    }

    with open(HERE / "run_gate14_results.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)

    print("\n=== 判读 ===")
    print(json.dumps(out["judgement"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    run()
