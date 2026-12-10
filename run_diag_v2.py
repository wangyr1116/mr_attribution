# -*- coding: utf-8 -*-
"""12-07 追加诊断：加入第 ③ 项「当前状态适用性 / 证据冲突」检查后，
门禁是否会比简单保守策略更好？

设计两组，避免重演"信息不对等"造成的假阳性：
  A 组：门禁加 check3，保守策略信息不变（只给结构化条件 + 检索条款）
  B 组：门禁加 check3，保守策略也拿到同等的「当前运行模式」信息

所有真值阈值与隐藏缺陷标签仅在 score_hidden 中事后使用。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from gate_v1 import (check_representation, check_requirement_support,
                     conservative_accept, score_hidden)
from llm_client import LLMClient
from paired_case import CASES, build_query, make_violation
from rag import RequirementRAG

OUT = ROOT / "run_diag_v2_results.json"
CURRENT_MODE = "NORMAL"   # 运行时上下文：本次执行发生在正常工作模式（不含阈值与标签）


def check3_state(c, constraints, retrieved_ids, current_mode):
    """③ 当前状态适用性 + 同模式证据冲突。"""
    mode = c.get("mode") or "NORMAL"
    if mode != current_mode:
        return False, (f"候选条件适用于 {mode} 模式，但本次违反发生在 "
                       f"{current_mode} 模式，该依据不适用于当前状态")
    same_mode = [x for x in constraints if x.get("mode") == current_mode]
    conflict = [x["cid"] for x in same_mode
                if x["source_clause"] != c.get("cited_clause")
                and x.get("numeric_values")
                and isinstance(c.get("bound"), (int, float))
                and c["bound"] not in x["numeric_values"]]
    if conflict:
        return False, f"与同模式约束冲突：{conflict}"
    return True, f"候选模式与当前状态 {current_mode} 一致，未见同模式数值冲突"


def gate_v2(c, constraints, retrieved_ids):
    checks = {
        "1_representation": check_representation(c),
        "2_requirement_support": check_requirement_support(c, constraints, retrieved_ids),
        "3_state_applicability": check3_state(c, constraints, retrieved_ids, CURRENT_MODE),
    }
    passed = all(ok for ok, _ in checks.values())
    return ("accept" if passed else "suspend",
            {k: {"pass": v[0], "reason": v[1]} for k, v in checks.items()})


CONSERVATIVE_WITH_MODE = (
    "你要判断一条候选 MR 修复前提是否应被接受。保守要求："
    "每条新增条件必须有需求依据；不能仅根据程序表现反推前提；证据不足允许挂起。"
    "以 JSON 输出，键为 accepted(true/false)、cited_clause、reason。"
)


def conservative_with_mode(client, c, docs):
    c_clean = {k: c.get(k) for k in ("kind", "bound", "lo", "hi", "mode", "cited_clause")}
    payload = ("候选修复条件：\n" + json.dumps(c_clean, ensure_ascii=False)
               + f"\n\n当前违反发生的运行模式：{CURRENT_MODE}\n"
               + "\n候选证据：\n" + json.dumps(docs, ensure_ascii=False, indent=2))
    out = client.chat_json(
        [{"role": "system", "content": CONSERVATIVE_WITH_MODE},
         {"role": "user", "content": payload}]
    )
    return "accept" if out.get("accepted") else "suspend", out


def main():
    spec = json.loads((ROOT / "diag_candidates.json").read_text(encoding="utf-8"))
    corpus = spec["corpus"]
    constraints = json.loads((ROOT / "constraints_manual.json").read_text(
        encoding="utf-8"))["by_corpus"][corpus]
    docs_all = [{"id": d["id"], "text": d["text"]}
                for d in json.loads((ROOT / corpus).read_text(encoding="utf-8"))]
    rag = RequirementRAG(str(ROOT / corpus))
    client = LLMClient()
    cases = {c["case_id"]: c for c in CASES}
    rows = []
    for item in spec["items"]:
        c = item["candidate"]
        v = make_violation(cases[item["case_id"]])
        retrieved = [h["id"] for h in rag.retrieve(build_query(v), top_k=3)]
        docs = [d for d in docs_all if d["id"] in retrieved]
        g2, checks = gate_v2(c, constraints, retrieved)
        _, cons_a = conservative_accept(client, c, docs)
        cons_b, cons_b_out = conservative_with_mode(client, c, docs)
        row = {
            **item, "retrieved_ids": retrieved,
            "gate_v2": g2, "checks": checks,
            "cons_A_原信息": "accept" if cons_a else "suspend",
            "cons_B_对等信息": cons_b,
            "cons_B_reason": cons_b_out.get("reason"),
            "hidden": score_hidden(c),
        }
        rows.append(row)
        print(f"{item['cid']} 候选={json.dumps(c, ensure_ascii=False)}")
        print(f"   门禁v2={g2:8s} 保守A={row['cons_A_原信息']:8s} 保守B={cons_b:8s}")
        print(f"   ③理由：{checks['3_state_applicability']['reason']}")
    diff_a = [r["cid"] for r in rows if r["gate_v2"] != r["cons_A_原信息"]]
    diff_b = [r["cid"] for r in rows if r["gate_v2"] != r["cons_B_对等信息"]]
    OUT.write_text(json.dumps({
        "note": "加第③项检查的诊断；A组保守策略信息不变，B组保守策略拿到同等的当前运行模式；"
                "构造候选非评测集；隐藏评分仅事后",
        "current_mode": CURRENT_MODE,
        "分歧_A": diff_a, "分歧_B": diff_b, "rows": rows,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\nA 组（保守策略未拿到当前模式）分歧：", diff_a or "无")
    print("B 组（信息对等）分歧：", diff_b or "无")
    print("saved:", OUT)


if __name__ == "__main__":
    main()
