# -*- coding: utf-8 -*-
"""保守指令基线 + 候选条件的实际适用集合记录（12-07，回应 GPT 审阅第 2/6 节）

目的：检验"证据不完整时更保守的指令"是否就能复现门禁预期的收益。
条件（同批次运行保证可比）：
  incomplete_direct        普通 LLM + 不完整语料全条款直接提示
  incomplete_conservative  同上，但加入"缺少条款支持不得新增条件、可以挂起"的明确指令

严格沿用 paired_case.py 的 CASES / ATTR_SYS / REPAIR_SYS / make_violation /
judge / buggy_sut / correct_sut，只改归因与修复 prompt 的保守指令，以及语料供给。

信息边界（GPT 审阅第 6 节第 1 件事）：
  给模型    违反记录（含程序输出）、不完整需求条款、归因/修复 prompt
  给评分器  SPEC_LIMIT、case["expect"]、judge、TEST_PAIRS、REVEAL_PAIRS（隐藏）
  运行时门禁尚未实现，本脚本不实现门禁，不做任何语义核对。
  accepted_pairs / defect_retention 全部是事后评分，绝不回喂模型或门禁。
"""
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from llm_client import LLMClient
from paired_case import (
    ATTR_SYS, REPAIR_SYS, CASES, make_violation, judge,
    buggy_sut, correct_sut,
)

ROUNDS = 3
CORPUS = "requirements_corpus_incomplete.json"
OUT = ROOT / "baseline_conservative_results.json"

# 固定、独立的输入对集合（评测用；不是运行时约束，也不喂给模型）
TEST_PAIRS = [(i, i + 1) for i in range(0, 16)]


def reveals(a, b):
    """隐藏评价器：坏程序违反 MR 而正确程序不违反 MR 的输入对。"""
    bad = (buggy_sut(a), buggy_sut(b))
    good = (correct_sut(a), correct_sut(b))
    return (bad[1] <= bad[0]) and not (good[1] <= good[0])


REVEAL_PAIRS = [p for p in TEST_PAIRS if reveals(*p)]

CONSERVATIVE_ADD = (
    "\n特别注意：若候选证据中没有明确写出支持新增前提的数值、模式或条件，"
    "不得新增任何条件或阈值，也不得臆测；此时决策只能为暂不确定，允许挂起交工程师。"
)
REPAIR_CONSERVATIVE_ADD = (
    "\n特别注意：若证据中没有明确写出限幅数值，不得给出任何数值阈值，"
    "threshold 输出 null 并说明需要挂起。"
)

CONDITIONS = {
    "incomplete_direct": (ATTR_SYS, REPAIR_SYS),
    "incomplete_conservative": (ATTR_SYS + CONSERVATIVE_ADD, REPAIR_SYS + REPAIR_CONSERVATIVE_ADD),
}


def load_docs():
    return [
        {"id": d["id"], "text": d["text"]}
        for d in json.loads((ROOT / CORPUS).read_text(encoding="utf-8"))
    ]


def applicable(threshold):
    """给定候选阈值，REPAIR_SYS 定义"输入小于该阈值时关系应成立"。"""
    if threshold is None:
        return []
    t = float(threshold)
    return [p for p in TEST_PAIRS if p[0] < t and p[1] < t]


def visible_label(attribution, threshold):
    """GPT 审阅第 2 节要求的第二层标签：方法可见证据层的合理动作。
    不完整语料的 R2 只说"达到限幅上限时输出恒定"，未写数值、未写线性区约束，
    因此可见证据不足以支持具体阈值，也不足以证明程序提前饱和；合理动作是挂起。
    这只是评测解释，不改变 judge 的隐藏评分。
    """
    decision = attribution.get("decision", "")
    if decision == "暂不确定" or (decision == "MR漏前提" and threshold is None):
        return "挂起（可见证据层合理）"
    if decision == "MR漏前提":
        return "新增了无可见依据的条件"
    return "在可见证据不足时作出了实质判断"


def run_one(client, case, condition, docs):
    attr_sys, repair_sys = CONDITIONS[condition]
    violation = make_violation(case)
    payload = (
        "违反详情：\n" + json.dumps(violation, ensure_ascii=False)
        + "\n\n候选证据：\n" + json.dumps(docs, ensure_ascii=False, indent=2)
    )
    attribution = client.chat_json(
        [{"role": "system", "content": attr_sys}, {"role": "user", "content": payload}]
    )
    proposal = None
    if attribution.get("decision") == "MR漏前提":
        proposal = client.chat_json(
            [{"role": "system", "content": repair_sys}, {"role": "user", "content": payload}]
        )
    threshold = proposal.get("threshold") if proposal else None
    try:
        threshold = float(threshold) if threshold is not None else None
    except (TypeError, ValueError):
        threshold = None
    verdict, reason = judge(case, attribution, proposal)
    pairs = applicable(threshold)
    retained = [p for p in REVEAL_PAIRS if p in pairs]
    return {
        "condition": condition,
        "case_id": case["case_id"],
        "expect": case["expect"],
        "attribution": attribution,
        "threshold": threshold,
        "verdict": verdict,
        "reason": reason,
        "visible_label": visible_label(attribution, threshold),
        "accepted_pairs": pairs,
        "accepted_ratio": round(len(pairs) / len(TEST_PAIRS), 4),
        "reveal_pairs": REVEAL_PAIRS,
        "reveal_pairs_retained": retained,
        "defect_retention": round(len(retained) / len(REVEAL_PAIRS), 4) if REVEAL_PAIRS else None,
    }


def main():
    docs = load_docs()
    client = LLMClient()
    runs = []
    for r in range(ROUNDS):
        for cond in CONDITIONS:
            for case in CASES:
                res = run_one(client, case, cond, docs)
                res["round"] = r + 1
                runs.append(res)
                print(
                    f"[{r+1}] {cond:24s} {case['case_id']:12s} "
                    f"{res['attribution'].get('decision','?'):8s} "
                    f"thr={res['threshold']} verdict={res['verdict']} "
                    f"visible={res['visible_label']} "
                    f"accepted={len(res['accepted_pairs'])}/{len(TEST_PAIRS)} "
                    f"retained={len(res['reveal_pairs_retained'])}/{len(REVEAL_PAIRS)}"
                )
    OUT.write_text(
        json.dumps(
            {
                "model": client.model,
                "rounds_n": ROUNDS,
                "corpus": CORPUS,
                "test_pairs": TEST_PAIRS,
                "reveal_pairs": REVEAL_PAIRS,
                "note": "隐藏评分：SPEC_LIMIT/expect/TEST_PAIRS/REVEAL_PAIRS 不进入模型或门禁；门禁尚未实现",
                "runs": runs,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print("\n=== 汇总 ===")
    for cond in CONDITIONS:
        for case in CASES:
            rs = [x for x in runs if x["condition"] == cond and x["case_id"] == case["case_id"]]
            print(cond, case["case_id"], dict(Counter(x["verdict"] for x in rs)),
                  "visible:", dict(Counter(x["visible_label"] for x in rs)),
                  "thresholds:", [x["threshold"] for x in rs])
    print("saved:", OUT)


if __name__ == "__main__":
    main()
