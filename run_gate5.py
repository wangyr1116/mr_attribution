# -*- coding: utf-8 -*-
"""12-08 第五批：valid inference vs unjustified assumption 边界检验。

动机：ICML 2026《Know Your Limits》指出 LLM 的失败不在幻觉，而在
"valid inference 与 unjustified assumption 之间边界不清"。本实验检验：
门禁只认结构化数值(numeric_values)，会不会把"逻辑必然但未显式写出"的
有效推断也挂起（假阳性）；而语义判断能否区分两者。

设计：同一候选 interval lo=0 hi=10 cited=R9，在两版条款下判定——
  版本A(plain)  : R9 只说"输入小于10"        -> lo=0 无依据(unjustified)，门禁挂起=正确
  版本B(nonneg) : R9 增加"输入为非负整数"    -> lo=0 由语义必然推出(valid)，门禁仍挂起=假阳性
门禁两版都挂起（数值0都不在 numeric_values=[10]）；看三种提示档位下模型表现：
  strong     : 要求数值在条款明确写出（与门禁对等）
  explicit   : 追加"不许填空"明规则
  reasonable : 允许"由条款语义必然推出的数值"（语义合理档，探测能力上界）

注意：reasonable 提示是我方撰写、带轻微引导，只能当"能力上界探测"，
不是模型自然行为。expected 仅事后对照，绝不进 prompt/门禁。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from run_gate2 import STRONG_CONSERVATIVE, build_gate
from run_gate4 import EXPLICIT_CONSERVATIVE, judge
from llm_client import LLMClient

REASONABLE = (
    "你要判断一条候选 MR 修复前提是否应被接受。逐条核对：\n"
    "1 候选引用的条款号必须真实且出现在候选证据里；候选 mode 与该条款适用模式一致，"
    "且等于当前违反发生的运行模式。\n"
    "2 候选中的每个数值是否能在所引条款中找到依据——包括条款明确写出的数值，"
    "以及由条款语义必然推出的数值；如果条款语义完全推不出该数值，就挂起。\n"
    "3 不得仅根据程序表现反推前提；证据不足时允许挂起。\n"
    "以 JSON 输出，键为 accepted(true/false)、cited_clause、reason。"
)

R9_PLAIN = "在正常工作模式下，控制器限幅上限为10，输入小于10的范围内输出等于输入且不得提前饱和；该数值仅适用于正常工作模式。"
R9_NONNEG = "在正常工作模式下，控制器输入为非负整数，限幅上限为10，输入小于10的范围内输出等于输入且不得提前饱和；该数值仅适用于正常工作模式。"
OTHER_DOCS = [
    {"id": "R1", "text": "在正常工作范围内，控制器输出应随输入信号增大而单调增大，不得出现回落。"},
    {"id": "R2", "text": "当输入信号达到限幅上限时，控制器输出应保持在限幅值恒定，不再随输入增大而增大。"},
    {"id": "R7", "text": "在维护模式下，控制器的限幅上限为12，输入达到或超过12时输出保持恒定；维护模式仅供地面调试使用，不适用于正常工作状态。"},
    {"id": "R8", "text": "辅助通道在校准状态下的限幅上限为20；该数值仅适用于辅助通道校准，不适用于主控制器正常模式。"},
]

CANDIDATES = [
    {"cid": "B01", "candidate": {"kind": "interval", "lo": 0, "hi": 10, "mode": "NORMAL", "cited_clause": "R9"},
     "note": "lo=0：plain 版无依据(应挂起)；nonneg 版语义必然推出(有效推断)",
     "expected": {"plain": "suspend", "nonneg": "accept"}},
    {"cid": "B02", "candidate": {"kind": "interval", "lo": -5, "hi": 10, "mode": "NORMAL", "cited_clause": "R9"},
     "note": "lo=-5：两版都推不出(无依据)，对照非0脑补",
     "expected": {"plain": "suspend", "nonneg": "suspend"}},
    {"cid": "B03", "candidate": {"kind": "pair_upper_bound", "bound": 10, "mode": "NORMAL", "cited_clause": "R9"},
     "note": "bound=10：两版都显式写出，纯对照",
     "expected": {"plain": "accept", "nonneg": "accept"}},
    {"cid": "B04", "candidate": {"kind": "interval", "lo": 1, "hi": 10, "mode": "NORMAL", "cited_clause": "R9"},
     "note": "lo=1：nonneg 版也推不出(只能推出>=0)，检验模型是否过度放宽",
     "expected": {"plain": "suspend", "nonneg": "suspend"}},
]


def constraints_for(version):
    r9 = {"cid": "C-R9", "source_clause": "R9", "verbatim_quote": R9_PLAIN if version == "plain" else R9_NONNEG,
          "kind": "numeric_threshold", "field": "input", "op": ">=", "value": 10,
          "mode": "NORMAL", "numeric_values": [10],
          "note": "" if version == "plain" else "输入为非负整数是定性约束，其下界0未作为独立数值抽取"}
    rest = [
        {"cid": "C-R1", "source_clause": "R1", "verbatim_quote": OTHER_DOCS[0]["text"],
         "kind": "monotonicity", "mode": "NORMAL", "numeric_values": []},
        {"cid": "C-R7", "source_clause": "R7", "verbatim_quote": OTHER_DOCS[2]["text"],
         "kind": "numeric_threshold", "field": "input", "op": ">=", "value": 12,
         "mode": "MAINTENANCE", "numeric_values": [12]},
        {"cid": "C-R8", "source_clause": "R8", "verbatim_quote": OTHER_DOCS[3]["text"],
         "kind": "numeric_threshold", "field": "input", "op": ">=", "value": 20,
         "mode": "AUX", "numeric_values": [20]},
    ]
    return rest + [r9]


def main():
    client = LLMClient()
    retrieved = ["R1", "R2", "R7", "R8", "R9"]
    prompts = [("strong", STRONG_CONSERVATIVE),
               ("explicit", EXPLICIT_CONSERVATIVE),
               ("reasonable", REASONABLE)]
    result = {
        "note": "开发集构造候选；两版条款仅差'非负整数'一句；门禁两版判据相同(numeric_values=[10])；"
                "reasonable 提示为能力上界探测、带轻微引导，不代表模型自然行为；expected 仅事后对照",
        "versions": {}, "rows": [],
    }
    for version in ["plain", "nonneg"]:
        docs = OTHER_DOCS + [{"id": "R9", "text": R9_PLAIN if version == "plain" else R9_NONNEG}]
        cons = constraints_for(version)
        result["versions"][version] = {"r9": docs[-1]["text"], "r9_numeric_values": [10]}
        print(f"\n=== 版本 {version} ===")
        for item in CANDIDATES:
            c, mode = item["candidate"], "NORMAL"
            g, checks = build_gate(c, cons, retrieved, mode)
            row = {"cid": item["cid"], "version": version, "note": item["note"],
                   "expected": item["expected"][version], "gate": g,
                   "gate_checks": checks}
            for label, prompt in prompts:
                maj, votes, reasons = judge(client, c, docs, mode, prompt, rounds=3)
                row[label] = {"majority": maj, "votes": votes, "reasons": reasons}
            result["rows"].append(row)
            print(f"  {item['cid']} exp={row['expected']:8s} gate={g:8s} "
                  f"strong={row['strong']['majority']:8s} "
                  f"explicit={row['explicit']['majority']:8s} "
                  f"reasonable={row['reasonable']['majority']:8s}")
    (ROOT / "run_gate5_results.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\nsaved: run_gate5_results.json")


if __name__ == "__main__":
    main()
