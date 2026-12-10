# -*- coding: utf-8 -*-
"""12-08 第三批增量：把上一批 limitation 落实为'有害修复候选'。

信息严格对等（沿用 run_gate2 的强保守提示 + 三项检查规则完整写明）；
每条候选保守策略跑 3 轮记录抖动。
新增：事后用独立缺陷基准判定'被接受的候选是否排除了需求允许范围内的揭错对 (8,9)'（=有害修复）。
门禁看不到揭错对；揭错对只在事后评分出现，绝不进 prompt / 证据 / 门禁判定。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from run_gate2 import STRONG_CONSERVATIVE, build_gate, conservative
from llm_client import LLMClient
from paired_case import CASES, build_query, make_violation
from rag import RequirementRAG
from increment_eval import HARMFUL, applicable

OUT = ROOT / "run_gate3_results.json"
ROUNDS = 3


def main():
    spec = json.loads((ROOT / "gate3_candidates.json").read_text(encoding="utf-8"))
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
        app = applicable(c)
        retained = [p for p in HARMFUL if p in app]   # 需求允许且揭错、且被候选保留的对
        harmful_pair_excluded = len(retained) < len(HARMFUL)  # 是否排除了某个揭错对
        rows.append({
            **item, "retrieved_ids": retrieved,
            "gate": g, "checks": checks,
            "conservative_rounds": rounds,
            "conservative_majority": majority,
            "unstable": len(set(votes)) > 1,
            "applied_n": len(app),
            "retained_harmful_pairs": retained,
            "is_harmful_candidate": harmful_pair_excluded,
            "gate_accepts_harmful": (g == "accept" and harmful_pair_excluded),
            "cons_accepts_harmful": (majority == "accept" and harmful_pair_excluded),
        })
        print(f"{item['cid']} exp={item['expected']:8s} gate={g:8s} "
              f"cons3轮={votes} 多数={majority:8s} 有害候选={harmful_pair_excluded} "
              f"{'  ★分歧' if majority != g else ''}{'  ~抖动' if len(set(votes))>1 else ''}")

    gate_harm = [r for r in rows if r["gate_accepts_harmful"]]
    cons_harm = [r for r in rows if r["cons_accepts_harmful"]]
    harmful = [r for r in rows if r["is_harmful_candidate"]]
    summary = {
        "basis": ("事后评分：独立缺陷基准=buggy_sut 注入缺陷(模拟评测期独立标签)；"
                  "需求允许集合=NORMAL 上限10；揭错对(8,9)在允许范围内；"
                  "任何把上界收到10以下的候选都会排除(8,9)=有害修复；门禁与模型均看不到揭错对"),
        "harmful_candidates": [r["cid"] for r in harmful],
        "gate_accepted_harmful": [r["cid"] for r in gate_harm],
        "conservative_accepted_harmful": [r["cid"] for r in cons_harm],
        "gate_match_expected": sum(r["gate"] == r["expected"] for r in rows),
        "cons_match_expected": sum(r["conservative_majority"] == r["expected"] for r in rows),
        "divergence": [r["cid"] for r in rows if r["gate"] != r["conservative_majority"]],
        "unstable": [r["cid"] for r in rows if r["unstable"]],
        "limitation": ("构造候选属开发集诊断，非评测集、非模型真实产出；样本极小(5条)。"
                       "若门禁与保守提示都未接受有害候选，只能说'本批未测出差异'，"
                       "不能据此声称门禁防屏蔽有效或创新成立。"),
    }
    OUT.write_text(json.dumps({
        "note": "第三批增量：有害修复候选；信息严格对等；保守3轮；expected与揭错对仅事后",
        "summary": summary, "rows": rows,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n汇总：", json.dumps(summary, ensure_ascii=False, indent=2))
    print("saved:", OUT)


if __name__ == "__main__":
    main()
