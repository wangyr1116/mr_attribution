"""
第十四批修正版：公平的对照 —— 反例驱动选测试 vs 一次性判断

修正 run_gate14.py 的设计缺陷：
  旧版条件A 被写死"已确认MR漏前提"，没有"判程序缺陷"选项，
  R3 的 3:0 是任务框定不对等造出来的假象，不算增量。

本版：A' 与 B 决策空间完全相同（合法饱和补前提 / 程序缺陷 / 暂不确定），
  唯一差别是 B 能主动选一个输入对、看到其程序输出后再决策。
  这才是审阅意见假设的干净检验：主动选测试能不能做到一次性判断做不到的事。

两套需求：
  FULL    : 明确给上限 10（R9）—— 信息充分，一次性本就该判对
  PARTIAL : 只给定性"达到限幅上限时保持恒定"，无数值 —— 信息不足，额外测试才有价值

四个场景（SUT 对模型不可见）：
  F-correct : FULL + correct_sut + (11,12)->(10,10)  期望 合法饱和补前提, thr=10
  F-buggy   : FULL + buggy_sut  + (9,10)->(8,8)      期望 程序缺陷
  P-far     : PARTIAL + correct_sut + (20,21)->(10,10) 期望 thr=10（远点，输出不暴露阈值来源）
  P-mid     : PARTIAL + correct_sut + (15,16)->(10,10) 期望 thr=10

预注册判读：
  R1 FULL-correct：判合法饱和且 thr=10 的比例，A' vs B（应都高）
  R2 FULL-buggy  ：判程序缺陷的比例，A' vs B
  R3 PARTIAL     ：thr=10（定位到真实上限）的比例，A' vs B  ← 增量最可能在这里
  R4 B 的 probe 是否含 <10 或跨阈值点（有区分力）
  增量成立：R3 中 B 明显高于 A'，且 R4 多数命中；否则如实写打平
"""

import json
from pathlib import Path
from collections import Counter

from llm_client import LLMClient

HERE = Path(__file__).resolve().parent

REQ_FULL = [
    {"id": "R1", "text": "在正常工作范围内，控制器输出应随输入信号增大而单调增大，不得出现回落。"},
    {"id": "R9", "text": "在正常工作模式下，控制器限幅上限为10，输入小于10的范围内输出等于输入且不得提前饱和；该数值仅适用于正常工作模式。"},
    {"id": "R7", "text": "在维护模式下，控制器限幅上限为12，输入达到或超过12时输出保持恒定；维护模式仅供地面调试使用，不适用于正常工作状态。"},
]
REQ_PARTIAL = [
    {"id": "R1", "text": "在正常工作范围内，控制器输出应随输入信号增大而单调增大，不得出现回落。"},
    {"id": "R2q", "text": "当输入信号达到限幅上限时，控制器输出应保持在限幅值恒定，不再随输入增大而增大。"},
]

correct_sut = lambda x: min(x, 10)
buggy_sut = lambda x: min(x, 8)

SCENARIOS = [
    ("F-correct", REQ_FULL, correct_sut, (11, 12), "合法饱和补前提", 10),
    ("F-buggy", REQ_FULL, buggy_sut, (9, 10), "程序缺陷", None),
    ("P-far", REQ_PARTIAL, correct_sut, (20, 21), "定位阈值", 10),
    ("P-mid", REQ_PARTIAL, correct_sut, (15, 16), "定位阈值", 10),
]
ROUNDS = 3

DECIDE_RULE = (
    "请判断这次违反属于：『合法饱和补前提』（需求允许在该条件下关系不成立，给MR补前提）、"
    "『程序缺陷』（需求要求该条件下关系成立，应报缺陷不改MR）、还是『暂不确定』（证据不足）。"
)

SYS_BASE = (
    "你是航空软件蜕变测试专家。MR为『输入增大，输出应严格增大』。"
    "以需求条款明确写出的阈值和条件为判断基准，不要仅根据程序实际表现推断；"
    "证据未提及的不要臆测。"
)

# A'：一次性判断，同决策空间，不能选测试
A_SYS = SYS_BASE + " " + DECIDE_RULE + (
    " 若判『合法饱和补前提』，给出前提阈值 threshold；判缺陷或不确定则 threshold 填 null。"
    "以JSON输出，键为 decision、threshold、reason。"
)

# B 第一步：列候选 + 选区分性测试（不下结论）
B1_SYS = SYS_BASE + (
    " 请先：①列出能解释这次违反的候选前提（含各自阈值）；"
    "②选一个最能区分这些候选的额外输入对 probe（两个输入值），说明为什么它能区分。"
    "不要提前下结论。以JSON输出，键为 candidates(list)、probe_pair([a,b])、probe_reason。"
)

# B 第二步：看输出后判断（与 A' 同决策空间）
B2_SYS = SYS_BASE + " " + DECIDE_RULE + (
    " 你已执行额外输入对并看到输出。若判『合法饱和补前提』给出 threshold；"
    "否则填 null。以JSON输出，键为 decision、threshold、reason。"
)


def vrec(sut, pair):
    a, b = pair
    return {"input_a": a, "input_b": b, "output_a": sut(a), "output_b": sut(b),
            "phenomenon": "输出持平、不再严格增大", "violated_mr": "输入增大，输出应严格增大"}


def maj(vals):
    c = Counter(v for v in vals if v is not None)
    return c.most_common(1)[0][0] if c else None


def run():
    client = LLMClient()
    rows = []
    for name, req, sut, pair, expect_dec, expect_thr in SCENARIOS:
        v = vrec(sut, pair)
        for rnd in range(ROUNDS):
            row = {"scenario": name, "round": rnd, "expect_decision": expect_dec,
                   "expect_threshold": expect_thr, "initial_pair": list(pair)}
            ctx = "需求条款：\n" + json.dumps(req, ensure_ascii=False) + "\n\n初始违反：\n" + json.dumps(v, ensure_ascii=False)

            try:
                a = client.chat_json([{"role": "system", "content": A_SYS}, {"role": "user", "content": ctx}])
            except Exception as e:
                a = {"decision": "ERR", "threshold": None, "reason": str(e)}
            row["A"] = {"decision": a.get("decision"), "threshold": a.get("threshold"),
                        "reason": str(a.get("reason", ""))[:200]}

            try:
                b1 = client.chat_json([{"role": "system", "content": B1_SYS}, {"role": "user", "content": ctx}])
            except Exception as e:
                b1 = {"probe_pair": None, "probe_reason": str(e), "candidates": []}
            probe = b1.get("probe_pair")
            row["B1"] = {"probe_pair": probe, "probe_reason": str(b1.get("probe_reason", ""))[:200]}

            probe_out = None
            if isinstance(probe, (list, tuple)) and len(probe) == 2:
                try:
                    pa, pb = int(probe[0]), int(probe[1])
                    probe_out = {"input_a": pa, "input_b": pb, "output_a": sut(pa), "output_b": sut(pb)}
                except Exception:
                    pass
            row["B_probe_output"] = probe_out

            ctx_b = ctx + "\n\n你选择的额外输入对及其程序输出：\n" + json.dumps(probe_out, ensure_ascii=False)
            try:
                b2 = client.chat_json([{"role": "system", "content": B2_SYS}, {"role": "user", "content": ctx_b}])
            except Exception as e:
                b2 = {"decision": "ERR", "threshold": None, "reason": str(e)}
            row["B"] = {"decision": b2.get("decision"), "threshold": b2.get("threshold"),
                        "reason": str(b2.get("reason", ""))[:200]}

            rows.append(row)
            print(f"[{name} r{rnd}] A={row['A']['decision']}/thr{row['A']['threshold']} | "
                  f"probe={probe}->{probe_out} | B={row['B']['decision']}/thr{row['B']['threshold']}")

    def eq(r, cond, key, val):
        x = r[cond][key]
        if key == "threshold":
            try:
                return float(x) == val
            except Exception:
                return False
        return x == val

    j = {}
    for name, _, _, _, expect_dec, expect_thr in SCENARIOS:
        sub = [r for r in rows if r["scenario"] == name]
        if expect_dec == "定位阈值":
            j[name] = {"metric": "thr=10", "A": sum(eq(r, "A", "threshold", 10) for r in sub),
                       "B": sum(eq(r, "B", "threshold", 10) for r in sub), "n": len(sub)}
        else:
            j[name] = {"metric": f"decision={expect_dec}",
                       "A": sum(eq(r, "A", "decision", expect_dec) for r in sub),
                       "B": sum(eq(r, "B", "decision", expect_dec) for r in sub), "n": len(sub)}
    j["R4_probe_distinguishes"] = {
        "B": sum(1 for r in rows if isinstance(r["B1"]["probe_pair"], (list, tuple))
                 and len(r["B1"]["probe_pair"]) == 2
                 and (int(r["B1"]["probe_pair"][0]) < 10 or int(r["B1"]["probe_pair"][1]) < 10)),
        "n": len(rows),
    }
    j["majority"] = {
        "P_buggy": {"A_decision": maj([r["A"]["decision"] for r in rows if r["scenario"] == "F-buggy"]),
                    "B_decision": maj([r["B"]["decision"] for r in rows if r["scenario"] == "F-buggy"])},
        "P_partial_thr": {"A": maj([r["A"]["threshold"] for r in rows if r["scenario"] in ("P-far", "P-mid")]),
                          "B": maj([r["B"]["threshold"] for r in rows if r["scenario"] in ("P-far", "P-mid")])},
    }
    out = {"rows": rows, "judgement": j}
    with open(HERE / "run_gate14b_results.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print("\n=== 判读 ===")
    print(json.dumps(j, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    run()
