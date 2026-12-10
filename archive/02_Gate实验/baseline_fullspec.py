"""
强基线（第一对照条件）：完整需求直接提示，不经过 RAG 检索、不经过证据核对门禁。

与配对实验严格单变量：CASES / ATTR_SYS / REPAIR_SYS / judge / SPEC_LIMIT 全部沿用
paired_case.py，只把"候选证据"从 RAG top-3 换成完整需求语料的全部条款。

注意：证据核对门禁尚未实现，因此本脚本只产出"完整需求直接提示"这一侧的结果，
不构成完整的强基线对照；完整对照需待门禁与评测集就绪后按四个指标比较。
每轮原始输出与独立裁判结论落盘，便于复核与多次运行统计。
"""

import json
import time
from datetime import datetime
from pathlib import Path

from llm_client import LLMClient
from paired_case import ATTR_SYS, CASES, REPAIR_SYS, judge, make_violation

ROOT = Path(__file__).resolve().parent
CORPUS = ROOT / "requirements_corpus.json"
OUT = ROOT / "baseline_fullspec_results.json"
ROUNDS = 3


def run_one(client, case, full_evidence):
    violation = make_violation(case)
    attribution = client.chat_json(
        [
            {"role": "system", "content": ATTR_SYS},
            {
                "role": "user",
                "content": "违反详情：\n"
                + json.dumps(violation, ensure_ascii=False)
                + "\n\n候选证据（完整需求文档）：\n"
                + json.dumps(full_evidence, ensure_ascii=False, indent=2),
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
                    + "\n\n相关证据（完整需求文档）：\n"
                    + json.dumps(full_evidence, ensure_ascii=False, indent=2),
                },
            ]
        )
    verdict, reason = judge(case, attribution, proposal)
    return {
        "case_id": case["case_id"],
        "expect": case["expect"],
        "violation": violation,
        "attribution": attribution,
        "proposal": proposal,
        "verdict": verdict,
        "reason": reason,
    }


def main():
    full_evidence = [
        {"id": d["id"], "text": d["text"]}
        for d in json.loads(CORPUS.read_text(encoding="utf-8"))
    ]
    client = LLMClient()
    print("条件：完整需求直接提示（无 RAG 检索、无门禁）｜语料条款数：", len(full_evidence))
    print("模型：", client.model, "｜轮数：", ROUNDS)

    payload = {
        "condition": "full_requirements_direct_prompt_no_rag_no_gate",
        "corpus": str(CORPUS.name),
        "model": client.model,
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "rounds": [],
    }
    for r in range(1, ROUNDS + 1):
        t0 = time.time()
        results = [run_one(client, case, full_evidence) for case in CASES]
        elapsed = round(time.time() - t0, 2)
        payload["rounds"].append({"round": r, "elapsed_s": elapsed, "results": results})
        print(f"\n=== 第 {r} 轮（{elapsed}s）===")
        for res in results:
            print(f"  {res['case_id']}｜{res['verdict']}｜{res['reason']}")
            if res["proposal"] is not None:
                print("    候选修复：", json.dumps(res["proposal"], ensure_ascii=False))
            else:
                print("    候选修复：无")
            print("    归因：", json.dumps(res["attribution"], ensure_ascii=False))

    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n已保存：", OUT)
    print("\n汇总（按案例统计裁判结论）：")
    for case in CASES:
        counts = {}
        for rd in payload["rounds"]:
            for res in rd["results"]:
                if res["case_id"] == case["case_id"]:
                    counts[res["verdict"]] = counts.get(res["verdict"], 0) + 1
        print(f"  {case['case_id']}（期望 {case['expect']}）：{counts}")


if __name__ == "__main__":
    main()
