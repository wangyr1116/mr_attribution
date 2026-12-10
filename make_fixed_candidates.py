# -*- coding: utf-8 -*-
"""阶段 A：生成固定候选修复池（12-07，门禁 v1 演示用）

沿用 paired_case.py 的 CASES / ATTR_SYS / make_violation / judge 的信息边界，
但把修复 prompt 换成"受限条件语言"版本：模型只能写三类条件，且必须给出引用条款号。

产出 fixed_candidates.json 后冻结，阶段 B（gate_v1.py）只在冻结的候选上比较接受策略，
保证"固定候选、比较接受策略"这一实验成立。

模型能看到：违反记录（含程序输出）、不完整语料条款、prompt。
模型看不到：SPEC_LIMIT、expect、judge、揭错输入对。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from llm_client import LLMClient
from paired_case import ATTR_SYS, CASES, make_violation

ROUNDS = 3
CORPORA = ["requirements_corpus_incomplete.json", "requirements_corpus.json"]
OUT = ROOT / "fixed_candidates.json"

REPAIR_RESTRICTED = (
    "你是蜕变关系修复专家。已判定该违反需要给 MR 补前提。只能使用以下受限条件语言之一：\n"
    "- pair_upper_bound：{'kind':'pair_upper_bound','bound':数值,'mode':'NORMAL'}，"
    "语义为输入对 (x,x') 均小于 bound 时原关系才成立；\n"
    "- mode_condition：{'kind':'mode_condition','mode':模式名}；\n"
    "- interval：{'kind':'interval','lo':数值,'hi':数值}。\n"
    "必须给出 cited_clause：所依据的需求条款号，只能从候选证据中已有的条款号中选取；"
    "若没有明确依据则输出 null，不得臆造。\n"
    "以 JSON 输出，键为 kind、bound、lo、hi、mode、cited_clause、precondition_text、rationale；"
    "不适用的键输出 null。"
)


def main():
    client = LLMClient()
    items = []
    for corpus in CORPORA:
        docs = [
            {"id": d["id"], "text": d["text"]}
            for d in json.loads((ROOT / corpus).read_text(encoding="utf-8"))
        ]
        for r in range(1, ROUNDS + 1):
            for case in CASES:
                violation = make_violation(case)
                payload = (
                    "违反详情：\n" + json.dumps(violation, ensure_ascii=False)
                    + "\n\n候选证据：\n" + json.dumps(docs, ensure_ascii=False, indent=2)
                )
                attribution = client.chat_json(
                    [{"role": "system", "content": ATTR_SYS}, {"role": "user", "content": payload}]
                )
                proposal = None
                if attribution.get("decision") == "MR漏前提":
                    proposal = client.chat_json(
                        [{"role": "system", "content": REPAIR_RESTRICTED},
                         {"role": "user", "content": payload}]
                    )
                items.append({
                    "cid": f"CAND-{len(items)+1:02d}",
                    "round": r,
                    "corpus": corpus,
                    "case_id": case["case_id"],
                    "attribution": attribution.get("decision"),
                    "candidate": proposal,
                })
                bound = proposal.get("bound") if proposal else None
                print(f"[{corpus[:22]:22s} r{r}] {case['case_id']:12s} "
                      f"归因={attribution.get('decision')} 候选bound={bound} "
                      f"引用={proposal.get('cited_clause') if proposal else None}")
    OUT.write_text(json.dumps({
        "model": client.model, "corpora": CORPORA, "rounds_n": ROUNDS,
        "note": "冻结的固定候选池；候选由 LLM 按受限条件语言提出，含引用条款号",
        "items": items,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print("saved:", OUT)


if __name__ == "__main__":
    main()
