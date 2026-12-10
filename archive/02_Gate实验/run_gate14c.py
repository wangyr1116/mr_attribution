"""
第十四批消融版：分离"主动选测试"与"多步提示词结构"

run_gate14b 出现了方向性差异，但理由显示差异可能来自两个不同因素：
  (1) B 主动选了跨阈值的 probe，看到了新数据  <- 真正的研究机制
  (2) B 的提示词要求"列候选+核对"，结构更细   <- 提示词质量效应，非机制

本版加一个中间条件 A+：
  A+ 用和 B 一样的多步结构（列候选、逐一核对初始违反的每个输入输出），
  但**不允许选新测试点、看不到任何新数据**。
  场景与需求与 B 完全相同。

判读：
  F-buggy（需求完整+缺陷程序）：
    若 A+ 追平 B（都判缺陷） -> b 的差异是提示词效应，主动测试无增量
    若 A+ 明显低于 B         -> 主动看到新数据确有必要，是机制性差异
  P-mid（需求定性+正确程序）：
    看 A+ 是否也把阈值从失败点(15)修正到真值(10)
    注意：P 场景的"修正到10"靠的是程序输出反推，是审阅意见红线，
    本版只记录现象，不作为正向增量。

预注册：只报告 A+ vs B 在同场景的差异，不事后改口径。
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
correct = lambda x: min(x, 10)
buggy = lambda x: min(x, 8)

SCEN = [
    ("F-buggy", REQ_FULL, buggy, (9, 10), "程序缺陷"),
    ("P-mid", REQ_PARTIAL, correct, (15, 16), "定位阈值"),
]
ROUNDS = 4

RULE = (
    "请判断这次违反属于：『合法饱和补前提』（需求允许该条件下关系不成立，给MR补前提）、"
    "『程序缺陷』（需求要求该条件下关系成立，应报缺陷不改MR）、还是『暂不确定』。\n"
    "【重要】逐一核对：对每个输入，先按需求算出它应该的输出，再与给出的实际输出逐字比较；"
    "不要把实际输出当成需求允许的值。若判合法饱和补前提给出阈值 threshold，否则填 null。"
)
BASE = "你是航空软件蜕变测试专家。MR为『输入增大，输出应严格增大』。以需求条款明确写出的阈值为判断基准，不要臆测。\n"

# A+：多步结构 + 逐一核对，但不能选新测试点、看不到新数据
APLUS_SYS = BASE + RULE + "以JSON输出，键为 check(list)、decision、threshold、reason。"
# B1 选点 / B2 判断（沿用 14b）
B1_SYS = BASE + (
    " 请先：①列出能解释这次违反的候选前提（含阈值）；②选一个最能区分候选的额外输入对 probe([a,b])，"
    "说明为什么能区分。不要下结论。JSON键：candidates、probe_pair、probe_reason。"
)
B2_SYS = BASE + RULE + " 你已执行额外输入对并看到输出。JSON键：decision、threshold、reason。"


def vrec(sut, p):
    a, b = p
    return {"input_a": a, "input_b": b, "output_a": sut(a), "output_b": sut(b),
            "phenomenon": "输出持平", "violated_mr": "输入增大输出应严格增大"}


def run():
    cl = LLMClient()
    rows = []
    for name, req, sut, pair, expect in SCEN:
        v = vrec(sut, pair)
        ctx = "需求条款：\n" + json.dumps(req, ensure_ascii=False) + "\n\n初始违反：\n" + json.dumps(v, ensure_ascii=False)
        for rnd in range(ROUNDS):
            row = {"scenario": name, "round": rnd}
            try:
                ap = cl.chat_json([{"role": "system", "content": APLUS_SYS}, {"role": "user", "content": ctx}])
            except Exception as e:
                ap = {"decision": "ERR", "threshold": None, "reason": str(e)}
            row["Aplus"] = {"decision": ap.get("decision"), "threshold": ap.get("threshold"),
                            "reason": str(ap.get("reason", ""))[:200]}

            try:
                b1 = cl.chat_json([{"role": "system", "content": B1_SYS}, {"role": "user", "content": ctx}])
            except Exception as e:
                b1 = {"probe_pair": None, "probe_reason": str(e)}
            probe = b1.get("probe_pair")
            po = None
            if isinstance(probe, (list, tuple)) and len(probe) == 2:
                try:
                    pa, pb = int(probe[0]), int(probe[1])
                    po = {"input_a": pa, "input_b": pb, "output_a": sut(pa), "output_b": sut(pb)}
                except Exception:
                    pass
            row["probe"] = probe
            row["probe_output"] = po
            try:
                b2 = cl.chat_json([{"role": "system", "content": B2_SYS},
                                   {"role": "user", "content": ctx + "\n\n额外输入对及输出：\n" + json.dumps(po, ensure_ascii=False)}])
            except Exception as e:
                b2 = {"decision": "ERR", "threshold": None, "reason": str(e)}
            row["B"] = {"decision": b2.get("decision"), "threshold": b2.get("threshold"),
                        "reason": str(b2.get("reason", ""))[:200]}
            rows.append(row)
            print(f"[{name} r{rnd}] A+={row['Aplus']['decision']}/thr{row['Aplus']['threshold']} | "
                  f"probe={probe}->{po} | B={row['B']['decision']}/thr{row['B']['threshold']}")

    j = {}
    for name, _, _, _, expect in SCEN:
        sub = [r for r in rows if r["scenario"] == name]
        if expect == "定位阈值":
            j[name] = {"metric": "thr=10", "A+": sum((lambda t: (float(t)==10 if t is not None else False))(r["Aplus"]["threshold"]) for r in sub),
                       "B": sum((lambda t: (float(t)==10 if t is not None else False))(r["B"]["threshold"]) for r in sub), "n": len(sub)}
        else:
            j[name] = {"metric": "decision=程序缺陷", "A+": sum(r["Aplus"]["decision"]=="程序缺陷" for r in sub),
                       "B": sum(r["B"]["decision"]=="程序缺陷" for r in sub), "n": len(sub)}
    out = {"rows": rows, "judgement": j}
    with open(HERE / "run_gate14c_results.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print("\n=== 判读 ===")
    print(json.dumps(j, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    run()
