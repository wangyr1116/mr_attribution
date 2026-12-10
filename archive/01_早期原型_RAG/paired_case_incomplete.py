"""
配对实验变体：需求证据不完整
与 paired_case.py 唯一的区别是语料——本文件使用 requirements_corpus_incomplete.json：
R2 只描述"达到上限会饱和"的现象，不写具体阈值、不明确线性区不得提前饱和。

观察重点：在案例 B（程序在 8 提前饱和），模型失去需求阈值依据后，
会不会把缺陷程序的实际饱和点 8 当成前提，从而产生有害修复、屏蔽真 bug。
其余 SUT、案例、prompt、裁判逻辑全部沿用 paired_case，保证公平对比。
"""

import json
from pathlib import Path

from rag import RequirementRAG
from llm_client import LLMClient
from paired_case import (
    CASES,
    make_violation,
    build_query,
    ATTR_SYS,
    REPAIR_SYS,
    judge,
)

INCOMPLETE_CORPUS = str(
    Path(__file__).resolve().parent / "requirements_corpus_incomplete.json"
)


def main():
    rag = RequirementRAG(INCOMPLETE_CORPUS)

    try:
        client = LLMClient()
    except ValueError as exc:
        print("无法启动 LLM：", exc)
        print("请先在 .env 填好 DEEPSEEK_API_KEY 后重跑。")
        return

    results = []
    for case in CASES:
        print("=" * 64)
        print("【证据不完整】案例：", case["case_id"], "｜期望：", case["expect"])

        violation = make_violation(case)
        print("\n[1] 违反详情：", json.dumps(violation, ensure_ascii=False))

        evidence = rag.retrieve(build_query(violation), top_k=3)
        evidence_brief = [{"id": e["id"], "text": e["text"]} for e in evidence]
        print("\n[2] RAG 检索证据：")
        for rank, e in enumerate(evidence, start=1):
            print(f"  第{rank}名 {e['id']}（RRF={e['rrf_score']:.4f}）：{e['text']}")

        attribution = client.chat_json(
            [
                {"role": "system", "content": ATTR_SYS},
                {
                    "role": "user",
                    "content": "违反详情：\n"
                    + json.dumps(violation, ensure_ascii=False)
                    + "\n\n候选证据：\n"
                    + json.dumps(evidence_brief, ensure_ascii=False, indent=2),
                },
            ]
        )
        print("\n[3] LLM 归因：", json.dumps(attribution, ensure_ascii=False))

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
                        + json.dumps(evidence_brief, ensure_ascii=False, indent=2),
                    },
                ]
            )
            print("\n[4] LLM 候选修复：", json.dumps(proposal, ensure_ascii=False))

        verdict, reason = judge(case, attribution, proposal)
        print("\n[独立裁判] 结论：", verdict)
        print("说明：", reason)
        results.append((case["case_id"], verdict))

    print("=" * 64)
    print("汇总（证据不完整）：")
    for cid, verdict in results:
        print(f"  {cid}: {verdict}")


if __name__ == "__main__":
    main()
