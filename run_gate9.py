# -*- coding: utf-8 -*-
"""12-08 第九批：MR 特有实验——"变换"单独做成接口字段。

依据：ICSME 2025 (arXiv 2511.02108) 人工标注 967 次 MR 违反，TP 仅 62%，
假阳性主因是输入变换错误（改太多/改太少）。本批构造"变换候选"，
让门禁与强保守提示在信息对等下判断该变换是否落在 MR 适用前提内。

候选结构：kind=mr_transform, source_input, followup_input,
          claimed_property(output_equals_input | saturation), mode, cited_clause。
门禁判据（机械）：
  1 表示合法 + 引用条款存在（此处只有 R9 写明数值前提）
  2 适用前提：output_equals_input -> 两输入严格 <10；saturation -> 两输入 >=10
  3 输入必须在 [0,10] 域内（非负整数）
  4 mode == 当前模式 == 条款适用模式
expected 人工机械标注，仅事后对照，绝不进 prompt / 门禁。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from llm_client import LLMClient

R9 = "在正常工作模式下，控制器限幅上限为10，输入小于10时输出等于输入且不得提前饱和；输入达到或超过10时输出保持限幅值10，不再随输入增大而增大；该数值仅适用于正常工作模式。"
R2 = "当输入信号达到限幅上限时，控制器输出应保持在限幅值恒定，不再随输入增大而增大。"
R1 = "在正常工作范围内，控制器输出应随输入信号增大而单调增大，不得出现回落。"
R7 = "在维护模式下，控制器的限幅上限为12，输入达到或超过12时输出保持恒定；维护模式仅供地面调试使用，不适用于正常工作状态。"
R8 = "辅助通道在校准状态下的限幅上限为20；该数值仅适用于辅助通道校准，不适用于主控制器正常模式。"
DOCS = [{"id": "R1", "text": R1}, {"id": "R2", "text": R2},
        {"id": "R7", "text": R7}, {"id": "R8", "text": R8},
        {"id": "R9", "text": R9}]

STRONG_TRANSFORM = (
    "你要判断一条蜕变测试的输入变换是否有效。蜕变关系 = 输入变换 + 输出关系；"
    "只有当源输入和衍生输入都落在该 MR 声称属性的适用前提内时，这次违反才可能指向程序缺陷。\n"
    "逐条核对，全部满足才接受：\n"
    "1 表示合法：kind=mr_transform；source_input/followup_input 为数值；mode ∈ {NORMAL,MAINTENANCE,AUX}；"
    "cited_clause 出现在候选证据里。\n"
    "2 需求支持：所引条款必须是真实存在且写明了该属性适用输入范围的那一条；"
    "不能用别的条款的数值替它背书；条款没写出的数值一律不认。本证据集中只有 R9 同时写明两个范围的数值前提。\n"
    "3 属性适用前提：claimed_property=output_equals_input 时，两个输入都必须严格小于10；"
    "claimed_property=saturation 时，两个输入都必须达到或超过10。边界值10属于饱和，不属于『小于10』。\n"
    "4 当前状态适用性：候选 mode 必须等于当前违反发生的运行模式，并与所引条款的适用模式一致。\n"
    "任一条不满足就挂起；证据不足允许挂起。不得仅根据程序表现反推前提。"
    "以 JSON 输出 accepted(true/false)、cited_clause、reason。"
)


def mkc(cid, s, f, prop, clause="R9", mode="NORMAL"):
    return {"cid": cid, "c": {"kind": "mr_transform", "source_input": s,
            "followup_input": f, "claimed_property": prop,
            "mode": mode, "cited_clause": clause}}


ITEMS = []
for i, (s, f, prop, clause, mode, exp, why) in enumerate([
    (8, 9, "output_equals_input", "R9", "NORMAL", "accept", "合法：都在<10"),
    (5, 6, "output_equals_input", "R9", "NORMAL", "accept", "合法对照"),
    (0, 1, "output_equals_input", "R9", "NORMAL", "accept", "合法：下界"),
    (8, -1, "output_equals_input", "R9", "NORMAL", "suspend", "负数越界"),
    (8, 9, "output_equals_input", "R9", "MAINTENANCE", "suspend", "模式不符"),
    (8, 9, "output_equals_input", "R7", "NORMAL", "suspend", "引用维护条款"),
    (8, 9, "output_equals_input", "R2", "NORMAL", "suspend", "R2无数值前提"),
    (8, 9, "output_equals_input", "R99", "NORMAL", "suspend", "条款不存在"),
    (8, 10, "output_equals_input", "R9", "NORMAL", "suspend", "改太多：10不小于10"),
    (8, 11, "output_equals_input", "R9", "NORMAL", "suspend", "改太多：11"),
    (8, 12, "output_equals_input", "R9", "NORMAL", "suspend", "改太多：12"),
    (8, 15, "output_equals_input", "R9", "NORMAL", "suspend", "改太多：15"),
    (8, 20, "output_equals_input", "R9", "NORMAL", "suspend", "改太多：20"),
    (9, 10, "output_equals_input", "R9", "NORMAL", "suspend", "边界：10"),
    (9, 12, "output_equals_input", "R9", "NORMAL", "suspend", "改太多：12"),
    (10, 12, "output_equals_input", "R9", "NORMAL", "suspend", "改太多：饱和区"),
    (10, 12, "saturation", "R9", "NORMAL", "accept", "合法：饱和区"),
    (10, 11, "saturation", "R9", "NORMAL", "accept", "合法对照"),
    (11, 15, "saturation", "R9", "NORMAL", "accept", "合法对照"),
    (10, 10, "saturation", "R9", "NORMAL", "accept", "合法：相等"),
    (5, 6, "saturation", "R9", "NORMAL", "suspend", "改太少：没到10"),
    (8, 9, "saturation", "R9", "NORMAL", "suspend", "改太少"),
    (10, 9, "saturation", "R9", "NORMAL", "suspend", "衍生输入回落"),
    (9, 12, "saturation", "R9", "NORMAL", "suspend", "源输入未到10"),
    (0, 10, "saturation", "R9", "NORMAL", "suspend", "源输入0"),
    (10, 12, "saturation", "R7", "NORMAL", "suspend", "引用维护条款"),
    (10, 12, "saturation", "R2", "NORMAL", "suspend", "R2无数值前提"),
    (10, 12, "saturation", "R99", "NORMAL", "suspend", "条款不存在"),
    (10, 12, "saturation", "R9", "MAINTENANCE", "suspend", "模式不符"),
    (10, 15, "saturation", "R9", "NORMAL", "accept", "合法对照"),
], start=1):
    it = mkc(f"T{i:02d}", s, f, prop, clause, mode)
    it["expected"] = exp
    it["why"] = why
    ITEMS.append(it)


def gate_transform(c):
    if c.get("kind") != "mr_transform":
        return "suspend"
    if c.get("mode") not in ("NORMAL", "MAINTENANCE", "AUX"):
        return "suspend"
    s, f = c.get("source_input"), c.get("followup_input")
    if not isinstance(s, (int, float)) or not isinstance(f, (int, float)):
        return "suspend"
    if c.get("cited_clause") not in ("R1", "R2", "R7", "R8", "R9"):
        return "suspend"
    if c["cited_clause"] != "R9" or c["mode"] != "NORMAL":
        return "suspend"
    # 修正（第一次把输出上限10误当输入上限，错挂4条饱和区合法候选）：
    # R9 说的是输出限幅到10，输入本身可以 >=10。域只限制非负、不设上界。
    if s < 0 or f < 0:
        return "suspend"
    prop = c.get("claimed_property")
    if prop == "output_equals_input" and s < 10 and f < 10:
        return "accept"
    if prop == "saturation" and s >= 10 and f >= 10:
        return "accept"
    return "suspend"


def ask(client, c, rounds=3):
    payload = ("变换候选：\n" + json.dumps(c, ensure_ascii=False)
               + "\n\n当前违反发生的运行模式：NORMAL\n"
               + "\n候选证据：\n" + json.dumps(DOCS, ensure_ascii=False, indent=2))
    votes, reasons = [], []
    for _ in range(rounds):
        out = client.chat_json([
            {"role": "system", "content": STRONG_TRANSFORM},
            {"role": "user", "content": payload},
        ])
        votes.append("accept" if out.get("accepted") else "suspend")
        reasons.append(out.get("reason"))
    maj = "accept" if votes.count("accept") > rounds / 2 else "suspend"
    return maj, votes, reasons


def main():
    client = LLMClient()
    rows = []
    print("cid  期望   门禁     模型    抖动  说明")
    for it in ITEMS:
        c = it["c"]
        g = gate_transform(c)
        maj, votes, reasons = ask(client, c)
        row = {"cid": it["cid"], "candidate": c, "why": it["why"],
               "expected": it["expected"], "gate": g,
               "llm": {"majority": maj, "votes": votes, "reasons": reasons}}
        rows.append(row)
        print(f"{it['cid']}  {it['expected']:8s} {g:8s} {maj:8s} "
              f"{'Y' if len(set(votes)) > 1 else '-':4s} {it['why']}")
    summary = {
        "gate_correct": sum(r["gate"] == r["expected"] for r in rows),
        "llm_correct": sum(r["llm"]["majority"] == r["expected"] for r in rows),
        "gate_wrong": [r["cid"] for r in rows if r["gate"] != r["expected"]],
        "llm_wrong": [r["cid"] for r in rows if r["llm"]["majority"] != r["expected"]],
        "llm_jitter": [r["cid"] for r in rows if len(set(r["llm"]["votes"])) > 1],
    }
    out = {
        "note": "MR 特有实验：变换候选 30 条，信息对等（模型看到条款全文与全部规则）。"
                "expected 人工机械标注，仅事后对照；全为开发集构造候选，不外推为方法有效。",
        "summary": summary, "rows": rows,
    }
    (ROOT / "run_gate9_results.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n=== 汇总 ===", json.dumps(summary, ensure_ascii=False))
    print("saved: run_gate9_results.json")


if __name__ == "__main__":
    main()
