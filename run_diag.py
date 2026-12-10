# -*- coding: utf-8 -*-
"""12-07 诊断案例：构造"定性依据与定量依据分属不同模式"的候选，
检验门禁 v1 与简单保守策略是否出现分歧。

复用 gate_v1.py 的确定性门禁、保守策略与隐藏评分，保证口径一致。
信息对等：两边都只看 RAG top-3 命中的条款，且保守策略只给结构化条件。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from gate_v1 import gate, conservative_accept, score_hidden
from llm_client import LLMClient
from paired_case import CASES, build_query, make_violation
from rag import RequirementRAG

OUT = ROOT / "run_diag_results.json"


def main():
    spec = json.loads((ROOT / "diag_candidates.json").read_text(encoding="utf-8"))
    corpus = spec["corpus"]
    cons_all = json.loads((ROOT / "constraints_manual.json").read_text(encoding="utf-8"))
    constraints = cons_all["by_corpus"][corpus]
    docs_all = [{"id": d["id"], "text": d["text"]}
                for d in json.loads((ROOT / corpus).read_text(encoding="utf-8"))]
    rag = RequirementRAG(str(ROOT / corpus))
    client = LLMClient()
    cases = {c["case_id"]: c for c in CASES}
    rows = []
    for item in spec["items"]:
        c = item["candidate"]
        v = make_violation(cases[item["case_id"]])
        hits = rag.retrieve(build_query(v), top_k=3)
        retrieved_ids = [h["id"] for h in hits]
        docs = [d for d in docs_all if d["id"] in retrieved_ids]
        claim = gate(c, constraints, retrieved_ids)
        ok, cons_out = conservative_accept(client, c, docs)
        rows.append({
            **item,
            "retrieved_ids": retrieved_ids,
            "gate": claim["decision"],
            "check2": claim["checks"]["2_requirement_support"]["reason"],
            "conservative": "accept" if ok else "suspend",
            "conservative_reason": cons_out.get("reason"),
            "hidden": score_hidden(c),
        })
        print(f"{item['cid']} {item['intent']}")
        print(f"  候选={json.dumps(c, ensure_ascii=False)} 检索={retrieved_ids}")
        print(f"  门禁={claim['decision']:8s} 保守={'accept' if ok else 'suspend':8s} "
              f"{'★分歧' if claim['decision'] != ('accept' if ok else 'suspend') else '一致'}")
        print(f"  门禁理由：{claim['checks']['2_requirement_support']['reason']}")
        print(f"  保守理由：{cons_out.get('reason')}")
    OUT.write_text(json.dumps({
        "note": "诊断案例，非评测集；构造候选明确标注；信息对等；隐藏评分仅事后",
        "corpus": corpus, "rows": rows,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    diff = [r["cid"] for r in rows if r["gate"] != r["conservative"]]
    print("\n分歧候选：", diff if diff else "无（两种策略仍打平）")
    print("saved:", OUT)


if __name__ == "__main__":
    main()
