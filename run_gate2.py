# -*- coding: utf-8 -*-
"""12-07 最小增量尝试：在信息严格对等、多轮、含组合核对的设置下，
确定性门禁能否显示出保守提示做不到的那一点？

对等设置：保守策略拿到与门禁完全同等的输入——候选结构化条件、当前运行模式、
检索到的全部条款文本，并把三项检查规则用自然语言完整写明（强保守提示）。
门禁：check_representation + check_requirement_support + check3_state_applicability。
每条候选保守策略跑 3 轮，记录抖动。expected 仅事后对照，绝不参与判定。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from gate_v1 import (check_representation, check_requirement_support, score_hidden)
from run_diag_v2 import check3_state
from llm_client import LLMClient
from paired_case import CASES, build_query, make_violation
from rag import RequirementRAG

OUT = ROOT / "run_gate2_results.json"
ROUNDS = 3
# 注意：score_hidden 只按 candidate["bound"] 计算适用范围；interval 类候选
# （G02/G10）的适用范围与检出保留字段不可解读，本批不用它们下结论。

STRONG_CONSERVATIVE = (
    "你要判断一条候选 MR 修复前提是否应被接受。逐条核对以下三项，全部满足才接受：\n"
    "1 表示合法：kind 只能是 pair_upper_bound / interval / mode_condition；"
    "数值字段必须是数值；mode 只能是 NORMAL / MAINTENANCE / AUX。\n"
    "2 需求支持：引用的条款号必须真实且出现在候选证据里；"
    "候选里的每个数值(bound/lo/hi)必须能在该条款明确写出的数值里找到；"
    "条款只给定性描述、没写数值时，不能接受带数值的候选；"
    "候选的 mode 必须与该条款的适用模式一致。\n"
    "3 当前状态适用性：候选的 mode 必须等于当前违反发生的运行模式；"
    "且不能与同模式下其他条款写明的数值约束冲突。\n"
    "任一条不满足就挂起；证据不足允许挂起。不得仅根据程序表现反推前提。"
    "以 JSON 输出，键为 accepted(true/false)、cited_clause、reason。"
)


def build_gate(c, constraints, retrieved_ids, current_mode):
    checks = {
        "1_representation": check_representation(c),
        "2_requirement_support": check_requirement_support(c, constraints, retrieved_ids),
        "3_state_applicability": check3_state(c, constraints, retrieved_ids, current_mode),
    }
    passed = all(ok for ok, _ in checks.values())
    return ("accept" if passed else "suspend"), {k: {"pass": v[0], "reason": v[1]} for k, v in checks.items()}


def conservative(client, c, docs, current_mode):
    payload = ("候选修复条件：\n" + json.dumps(c, ensure_ascii=False)
               + f"\n\n当前违反发生的运行模式：{current_mode}\n"
               + "\n候选证据：\n" + json.dumps(docs, ensure_ascii=False, indent=2))
    out = client.chat_json(
        [{"role": "system", "content": STRONG_CONSERVATIVE},
         {"role": "user", "content": payload}]
    )
    return "accept" if out.get("accepted") else "suspend", out


def main():
    spec = json.loads((ROOT / "gate2_candidates.json").read_text(encoding="utf-8"))
    corpus = spec["corpus"]
    constraints = json.loads((ROOT / "constraints_manual.json").read_text(
        encoding="utf-8"))["by_corpus"][corpus]
    docs_all = [{"id": d["id"], "text": d["text"]}
                for d in json.loads((ROOT / corpus).read_text(encoding="utf-8"))]
    rag = RequirementRAG(str(ROOT / corpus))
    case = {c["case_id"]: c for c in CASES}[spec["case_id"]]
    retrieved = [h["id"] for h in rag.retrieve(build_query(make_violation(case)), top_k=3)]
    docs = [d for d in docs_all if d["id"] in retrieved]
    client = LLMClient()
    rows = []
    print("检索集合：", retrieved)
    for item in spec["items"]:
        c, mode = item["candidate"], item["current_mode"]
        g, checks = build_gate(c, constraints, retrieved, mode)
        rounds = []
        for _ in range(ROUNDS):
            d, out = conservative(client, c, docs, mode)
            rounds.append({"decision": d, "reason": out.get("reason")})
        votes = [r["decision"] for r in rounds]
        majority = "accept" if votes.count("accept") > ROUNDS / 2 else "suspend"
        rows.append({
            **item, "retrieved_ids": retrieved,
            "gate": g, "checks": checks,
            "conservative_rounds": rounds,
            "conservative_majority": majority,
            "unstable": len(set(votes)) > 1,
            "hidden": score_hidden(c),
        })
        print(f"{item['cid']} mode={mode:11s} expected={item['expected']:8s} "
              f"门禁={g:8s} 保守3轮={votes} 多数={majority:8s}"
              f"{'  ★分歧' if majority != g else ''}{'  ~抖动' if len(set(votes))>1 else ''}")
    gate_correct = sum(r["gate"] == r["expected"] for r in rows)
    cons_correct = sum(r["conservative_majority"] == r["expected"] for r in rows)
    diff = [r["cid"] for r in rows if r["gate"] != r["conservative_majority"]]
    unstable = [r["cid"] for r in rows if r["unstable"]]
    summary = {
        "candidates": len(rows), "rounds_each": ROUNDS,
        "gate_accepted": sum(r["gate"] == "accept" for r in rows),
        "gate_match_expected": gate_correct,
        "conservative_majority_accepted": sum(r["conservative_majority"] == "accept" for r in rows),
        "conservative_majority_match_expected": cons_correct,
        "分歧_门禁vs保守多数": diff,
        "保守策略抖动候选": unstable,
    }
    OUT.write_text(json.dumps({
        "note": "最小增量尝试；信息严格对等（保守策略拿到当前模式、全部检索条款、"
                "以及三项检查规则的完整自然语言说明）；每条保守策略跑3轮；"
                "构造候选属开发集诊断，非评测集；expected 与隐藏评分仅事后",
        "summary": summary, "rows": rows,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n汇总：", json.dumps(summary, ensure_ascii=False, indent=2))
    print("saved:", OUT)


if __name__ == "__main__":
    main()
