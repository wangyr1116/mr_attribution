"""
三条件单变量对照（初步）：固定 SUT、案例、prompt、独立裁判，只改"证据供给方式"。

  full_direct        完整需求语料全部条款直接提示（无检索、无门禁）= 上界基线
  rag_full           完整需求语料 + RAG top-3 检索（无门禁）= 现有 v2 链路
  incomplete_direct  证据不完整语料全部条款直接提示（无检索、无门禁）
  rag_incomplete     证据不完整语料 + RAG top-3 检索（无门禁）= 失败模式复现

两轴切分：证据状态（完整 / 不完整）× 供给方式（全部直接提示 / RAG）。
用来分别界定"检索的增量"与"未来门禁的增量"，避免把证据缺失造成的损失算到检索头上。

证据核对门禁尚未实现，故这不是 12-09 的完整强基线对照，
也不能据此计算有害修复率等正式指标；仅用于确认当前语料下各条件的行为差异。
"""

import json
from datetime import datetime
from pathlib import Path

from llm_client import LLMClient
from paired_case import ATTR_SYS, CASES, REPAIR_SYS, build_query, judge, make_violation
from rag import RequirementRAG

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "compare_conditions_results.json"
ROUNDS = 3

CONDITIONS = {
    "full_direct": ("direct", "requirements_corpus.json"),
    "rag_full": ("rag", "requirements_corpus.json"),
    "incomplete_direct": ("direct", "requirements_corpus_incomplete.json"),
    "rag_incomplete": ("rag", "requirements_corpus_incomplete.json"),
    "long_direct": ("direct", "requirements_corpus_long.json"),
    "rag_long": ("rag", "requirements_corpus_long.json"),
}


def load_docs(corpus_name):
    return [
        {"id": d["id"], "text": d["text"]}
        for d in json.loads((ROOT / corpus_name).read_text(encoding="utf-8"))
    ]


def evidence_for(condition, violation, rags, docs):
    mode, corpus = CONDITIONS[condition]
    if mode == "direct":
        return docs[corpus], "全部条款直接提示（" + corpus + "）"
    hits = rags[corpus].retrieve(build_query(violation), top_k=3)
    return (
        [{"id": e["id"], "text": e["text"]} for e in hits],
        "RAG top-3: " + ", ".join(e["id"] for e in hits),
    )


def run_one(client, case, condition, rags, docs):
    violation = make_violation(case)
    evidence, evidence_note = evidence_for(condition, violation, rags, docs)
    attribution = client.chat_json(
        [
            {"role": "system", "content": ATTR_SYS},
            {
                "role": "user",
                "content": "违反详情：\n"
                + json.dumps(violation, ensure_ascii=False)
                + "\n\n候选证据：\n"
                + json.dumps(evidence, ensure_ascii=False, indent=2),
            },
        ]
    )
    proposal = None
    if attribution.get("decision") == "MR漏前提":
        proposal = client.chat_json(
            [
                {"role": "system", "content": REPAIR_SYS},
                {
                    "role": "user",
                    "content": "违反详情：\n"
                    + json.dumps(violation, ensure_ascii=False)
                    + "\n\n相关证据：\n"
                    + json.dumps(evidence, ensure_ascii=False, indent=2),
                },
            ]
        )
    verdict, reason = judge(case, attribution, proposal)
    return {
        "case_id": case["case_id"],
        "expect": case["expect"],
        "evidence_note": evidence_note,
        "attribution": attribution,
        "threshold": proposal.get("threshold") if proposal else None,
        "verdict": verdict,
        "reason": reason,
    }


def main():
    corpora = {corpus for _, corpus in CONDITIONS.values()}
    docs = {name: load_docs(name) for name in corpora}
    rags = {
        name: RequirementRAG(str(ROOT / name))
        for name in {c for mode, c in CONDITIONS.values() if mode == "rag"}
    }
    client = LLMClient()
    payload = {
        "model": client.model,
        "rounds_n": ROUNDS,
        "note": "初步三条件单变量对照；门禁未实现，非正式强基线对照，不计算正式指标",
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "runs": [],
    }
    print("模型：", client.model, "｜轮数：", ROUNDS, "｜条件：", ", ".join(CONDITIONS))
    for r in range(1, ROUNDS + 1):
        for cond in CONDITIONS:
            for case in CASES:
                res = run_one(client, case, cond, rags, docs)
                payload["runs"].append({"round": r, "condition": cond, **res})
                thr = "" if res["threshold"] is None else f" threshold={res['threshold']}"
                print(f"[r{r}] {cond:15s} {res['case_id']:12s} -> {res['verdict']}{thr}")
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n=== 汇总：每条件×案例的裁判结论分布 ===")
    for cond in CONDITIONS:
        for case in CASES:
            rows = [
                x for x in payload["runs"]
                if x["condition"] == cond and x["case_id"] == case["case_id"]
            ]
            counts, thresholds = {}, []
            for x in rows:
                counts[x["verdict"]] = counts.get(x["verdict"], 0) + 1
                if x["threshold"] is not None:
                    thresholds.append(x["threshold"])
            t = f"，候选阈值 {thresholds}" if thresholds else ""
            print(f"  {cond:15s} {case['case_id']:12s}（期望 {case['expect']}）：{counts}{t}")
    print("\n已保存：", OUT)


if __name__ == "__main__":
    main()
