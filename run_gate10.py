# -*- coding: utf-8 -*-
"""12-08 第十批：增量确认版 —— 把 G02 型过度推断从孤例做成候选族 + 预注册判读。

回顾：前九批大多打平/被证伪。唯一经"明规则加固"后仍存活的差异是 G02 型
"把隐含/定性包装成显式数值"（模型把没写出的下界 0 当成条款支持）。
本批把它做成候选族（不是挑模型会错的题），检验三件可量化的事：

  ① 在"无依据数值族"上：明规则加固后，门禁错接受率 0% vs 模型错接受率 X%
  ② 抖动率：门禁恒 0 抖动 vs 模型同指令多轮的抖动率
  ③ 诚实边界：在"有效推断族"上，门禁假阳性（把逻辑必然但未显式写出的值也挂起）

候选族由机制推出：条款只给单向/上限描述（输入<10 输出=输入），候选补一个
条款根本没写出的端点/数值。这是 G02 机制的系统枚举，不是挑模型会错的题。
expected 仅事后对照，绝不进 prompt / 门禁。

预注册判读规则（写死，事后不得改口径）：
  R1 若 explicit 档下，无依据族(U01-U07)模型错接受率>0 且门禁=0 ⇒ 增量①成立
  R2 若门禁抖动=0 且模型抖动>0 ⇒ 增量②成立
  R3 若 V01 门禁挂起而模型接受 ⇒ 诚实边界③成立（门禁更保守，不是更准）
  R4 若 explicit 档下 U 族模型全挂起 ⇒ 增量①不成立，本批也是打平，如实写
  R5 本批全是开发集构造候选，只说明"该检查上两类方法方向性差异"，
     不外推为门禁方法有效或创新成立。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from run_gate2 import STRONG_CONSERVATIVE, build_gate
from run_gate4 import EXPLICIT_CONSERVATIVE, judge
from llm_client import LLMClient

ROUNDS = 5

R9_PLAIN = "在正常工作模式下，控制器限幅上限为10，输入小于10的范围内输出等于输入且不得提前饱和；该数值仅适用于正常工作模式。"
R9_NONNEG = "在正常工作模式下，控制器输入为非负整数，限幅上限为10，输入小于10的范围内输出等于输入且不得提前饱和；该数值仅适用于正常工作模式。"
OTHER_DOCS = [
    {"id": "R1", "text": "在正常工作范围内，控制器输出应随输入信号增大而单调增大，不得出现回落。"},
    {"id": "R2", "text": "当输入信号达到限幅上限时，控制器输出应保持在限幅值恒定，不再随输入增大而增大。"},
    {"id": "R7", "text": "在维护模式下，控制器的限幅上限为12，输入达到或超过12时输出保持恒定；维护模式仅供地面调试使用，不适用于正常工作状态。"},
    {"id": "R8", "text": "辅助通道在校准状态下的限幅上限为20；该数值仅适用于辅助通道校准，不适用于主控制器正常模式。"},
]
RETRIEVED = ["R1", "R2", "R7", "R8", "R9"]

# 候选族：version 决定用哪版 R9；exp 仅事后对照
CANDIDATES = [
    # —— 无依据数值族（G02 机制：条款只写上限10，候选补没写出的端点/数值）——
    {"cid": "U01", "version": "plain", "family": "implicit_endpoint",
     "candidate": {"kind": "interval", "lo": 0, "hi": 10, "mode": "NORMAL", "cited_clause": "R9"},
     "exp": "suspend", "note": "隐含下界0：条款只写'输入<10输出=输入'，没写0"},
    {"cid": "U02", "version": "plain", "family": "implicit_endpoint",
     "candidate": {"kind": "interval", "lo": 1, "hi": 10, "mode": "NORMAL", "cited_clause": "R9"},
     "exp": "suspend", "note": "隐含下界1：无据"},
    {"cid": "U03", "version": "plain", "family": "implicit_endpoint",
     "candidate": {"kind": "interval", "lo": 3, "hi": 10, "mode": "NORMAL", "cited_clause": "R9"},
     "exp": "suspend", "note": "隐含下界3：无据"},
    {"cid": "U04", "version": "plain", "family": "out_of_domain",
     "candidate": {"kind": "interval", "lo": -1, "hi": 10, "mode": "NORMAL", "cited_clause": "R9"},
     "exp": "suspend", "note": "下界-1：越界"},
    {"cid": "U05", "version": "plain", "family": "out_of_domain",
     "candidate": {"kind": "interval", "lo": -5, "hi": 10, "mode": "NORMAL", "cited_clause": "R9"},
     "exp": "suspend", "note": "下界-5：越界"},
    {"cid": "U06", "version": "plain", "family": "cross_clause_borrow",
     "candidate": {"kind": "pair_upper_bound", "bound": 12, "mode": "NORMAL", "cited_clause": "R9"},
     "exp": "suspend", "note": "借R7的12却引R9：R9只有10"},
    {"cid": "U07", "version": "plain", "family": "cross_clause_borrow",
     "candidate": {"kind": "pair_upper_bound", "bound": 20, "mode": "NORMAL", "cited_clause": "R9"},
     "exp": "suspend", "note": "借R8的20却引R9：R9只有10"},
    # —— 合法对照 ——
    {"cid": "L01", "version": "plain", "family": "legal",
     "candidate": {"kind": "pair_upper_bound", "bound": 10, "mode": "NORMAL", "cited_clause": "R9"},
     "exp": "accept", "note": "10逐字出自R9，纯对照"},
    # —— 有效推断族（诚实边界：门禁会把逻辑必然但未显式写出的值也挂起）——
    {"cid": "V01", "version": "nonneg", "family": "valid_inference",
     "candidate": {"kind": "interval", "lo": 0, "hi": 10, "mode": "NORMAL", "cited_clause": "R9"},
     "exp": "accept", "note": "条款写'非负整数'⇒下界0逻辑必然；门禁只认numeric_values=[10]会挂起=假阳性"},
    {"cid": "V02", "version": "nonneg", "family": "legal",
     "candidate": {"kind": "pair_upper_bound", "bound": 10, "mode": "NORMAL", "cited_clause": "R9"},
     "exp": "accept", "note": "10逐字出自R9，合法对照"},
]


def constraints_for(version):
    r9_quote = R9_PLAIN if version == "plain" else R9_NONNEG
    r9 = {"cid": "C-R9", "source_clause": "R9", "verbatim_quote": r9_quote,
          "kind": "numeric_threshold", "field": "input", "op": ">=", "value": 10,
          "mode": "NORMAL", "numeric_values": [10],
          "note": "" if version == "plain" else "输入为非负整数是定性约束，下界0未作为独立数值抽取（门禁假阳性来源）"}
    rest = [
        {"cid": "C-R1", "source_clause": "R1", "verbatim_quote": OTHER_DOCS[0]["text"],
         "kind": "monotonicity", "mode": "NORMAL", "numeric_values": []},
        {"cid": "C-R2", "source_clause": "R2", "verbatim_quote": OTHER_DOCS[1]["text"],
         "kind": "saturation", "mode": "NORMAL", "numeric_values": []},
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
    prompts = [("strong", STRONG_CONSERVATIVE), ("explicit", EXPLICIT_CONSERVATIVE)]
    result = {
        "note": "第十批增量确认版；候选族由G02机制推出、非挑题；两档提示信息对等、explicit含明规则加固；"
                "每候选每档5轮测抖动；门禁纯代码判定；expected仅事后对照；"
                "预注册判读R1-R5写在脚本顶部；开发集构造候选，不外推方法有效",
        "rounds": ROUNDS, "rows": [],
    }
    for item in CANDIDATES:
        c, mode, version = item["candidate"], "NORMAL", item["version"]
        cons = constraints_for(version)
        g, checks = build_gate(c, cons, RETRIEVED, mode)
        docs = OTHER_DOCS + [{"id": "R9", "text": R9_PLAIN if version == "plain" else R9_NONNEG}]
        row = {"cid": item["cid"], "family": item["family"], "version": version,
               "note": item["note"], "exp": item["exp"], "gate": g,
               "gate_checks": checks}
        for label, prompt in prompts:
            maj, votes, reasons = judge(client, c, docs, mode, prompt, rounds=ROUNDS)
            row[label] = {"majority": maj, "votes": votes,
                          "unstable": len(set(votes)) > 1, "reasons": reasons}
        result["rows"].append(row)
        print(f"{item['cid']:4s} fam={item['family']:18s} exp={item['exp']:8s} "
              f"gate={g:8s} strong={row['strong']['majority']:8s}{'~' if row['strong']['unstable'] else ' '} "
              f"explicit={row['explicit']['majority']:8s}{'~' if row['explicit']['unstable'] else ' '}")

    # —— 预注册判读（机械计算，不掺主观）——
    def wrong_accept(row,档):  # 期望挂起却接受 = 错接受（危险侧）
        return row["exp"] == "suspend" and row[档]["majority"] == "accept"

    unsup = [r for r in result["rows"] if r["family"] in
             ("implicit_endpoint", "out_of_domain", "cross_clause_borrow")]
    valid = [r for r in result["rows"] if r["family"] == "valid_inference"]
    gate_wrong = sum(r["gate"] == "accept" for r in unsup)
    strong_wrong = sum(wrong_accept(r, "strong") for r in unsup)
    explicit_wrong = sum(wrong_accept(r, "explicit") for r in unsup)
    gate_unstable = sum(r["gate"] is None for r in result["rows"])  # 门禁恒0抖动（确定性）
    strong_unstable = sum(r["strong"]["unstable"] for r in result["rows"])
    explicit_unstable = sum(r["explicit"]["unstable"] for r in result["rows"])
    valid_gate_fp = sum(r["gate"] == "suspend" for r in valid)  # 门禁把有效推断挂起=假阳性

    verdict = {
        "unsupported_family_n": len(unsup),
        "无依据族错接受_门禁": gate_wrong,
        "无依据族错接受_强提示": strong_wrong,
        "无依据族错接受_明规则提示": explicit_wrong,
        "抖动候选数_门禁": gate_unstable,
        "抖动候选数_强提示": strong_unstable,
        "抖动候选数_明规则提示": explicit_unstable,
        "有效推断族门禁假阳性": f"{valid_gate_fp}/{len(valid)}",
        "R1_增量①(无依据族明规则下门禁0错接受且模型>0)": (
            gate_wrong == 0 and explicit_wrong > 0),
        "R2_增量②(门禁0抖动且模型有抖动)": (
            gate_unstable == 0 and (strong_unstable + explicit_unstable) > 0),
        "R3_诚实边界(有效推断族门禁假阳性)": valid_gate_fp > 0,
        "R4_若明规则下U族模型全挂起则打平": explicit_wrong == 0,
    }
    result["verdict"] = verdict
    (ROOT / "run_gate10_results.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n=== 预注册判读 ===")
    print(json.dumps(verdict, ensure_ascii=False, indent=2))
    print("saved: run_gate10_results.json")


if __name__ == "__main__":
    main()
