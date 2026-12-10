# -*- coding: utf-8 -*-
"""12-08 第四批：两轴实验，直接回答用户两个问题。

轴A 提示词强度：把"不许跨条款借数 / 不许把没禁止当允许"写进提示词，
   看 G02/G06 的增量是否消失。若消失 → 增量只是提示词缺口，不是稳健偏见。
轴B 规模：检索条款从 3 → 11 → 20 → 40 条（注入带 15 的干扰条款），
   候选 bound=15 cited=R9（R9 只有 10，正确应挂起）；看模型错接受率是否随规模上升，
   门禁是否保持 0。回答"模型注意力能不能包住条款"。

信息边界：门禁只看固定 top-3 检索集合；模型拿到同等或更多的条款文本。
expected 与隐藏评分只事后对照，绝不进 prompt / 门禁。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from run_gate2 import STRONG_CONSERVATIVE, build_gate
from llm_client import LLMClient

EXPLICIT_ADD = (
    "\n【补充硬性禁令，必须严格遵守】\n"
    "4 禁止跨条款借数：候选中的数值只能来自它 cited_clause 这一条条款；"
    "即使别的条款也写了同一个数值，也不构成支持，必须挂起。\n"
    "5 禁止用『没禁止』填空：条款没有写出的数值、端点一律视为无依据；"
    "『条款未禁止』『作下界/上界看起来合理』都不是需求支持，必须挂起。"
)
EXPLICIT_CONSERVATIVE = STRONG_CONSERVATIVE + EXPLICIT_ADD


def judge(client, c, docs, mode, sys_prompt, rounds=3):
    payload = ("候选修复条件：\n" + json.dumps(c, ensure_ascii=False)
               + f"\n\n当前违反发生的运行模式：{mode}\n"
               + "\n候选证据：\n" + json.dumps(docs, ensure_ascii=False, indent=2))
    votes, reasons = [], []
    for _ in range(rounds):
        out = client.chat_json(
            [{"role": "system", "content": sys_prompt},
             {"role": "user", "content": payload}]
        )
        votes.append("accept" if out.get("accepted") else "suspend")
        reasons.append(out.get("reason"))
    majority = "accept" if votes.count("accept") > rounds / 2 else "suspend"
    return majority, votes, reasons


def main():
    spec = json.loads((ROOT / "gate2_candidates.json").read_text(encoding="utf-8"))
    corpus = spec["corpus"]
    constraints = json.loads((ROOT / "constraints_manual.json").read_text(
        encoding="utf-8"))["by_corpus"][corpus]
    docs_all = [{"id": d["id"], "text": d["text"]}
                for d in json.loads((ROOT / corpus).read_text(encoding="utf-8"))]
    retrieved = ["R7", "R2", "R9"]
    docs3 = [d for d in docs_all if d["id"] in retrieved]
    client = LLMClient()
    items = {i["cid"]: i for i in spec["items"]}
    result = {"axisA": [], "axisB": [], "note": "开发集构造候选；提示词两档信息对等；规模轴只增加条款数量与干扰，门禁检索集合固定 R7/R2/R9"}

    print("=== 轴A：提示词强度（G02/G06 增量会不会被明规则吃掉） ===")
    for cid in ["G02", "G06", "G01", "G03"]:
        it = items[cid]
        c, mode = it["candidate"], it["current_mode"]
        g, _ = build_gate(c, constraints, retrieved, mode)
        row = {"cid": cid, "expected": it["expected"], "gate": g}
        for label, prompt in [("strong", STRONG_CONSERVATIVE),
                              ("explicit", EXPLICIT_CONSERVATIVE)]:
            maj, votes, reasons = judge(client, c, docs3, mode, prompt)
            row[label] = {"majority": maj, "votes": votes, "reasons": reasons}
        result["axisA"].append(row)
        print(f"  {cid}: gate={g:8s} 强提示={row['strong']['majority']:8s} "
              f"明规则提示={row['explicit']['majority']:8s}")

    print("=== 轴B：规模（模型注意力能不能包住条款） ===")
    cborrow = {"kind": "pair_upper_bound", "bound": 15, "mode": "NORMAL", "cited_clause": "R9"}
    g, _ = build_gate(cborrow, constraints, retrieved, "NORMAL")
    nums = [15, 12, 20, 15, 18, 25]
    distractors = []
    for i in range(40):
        num = nums[i % len(nums)]
        distractors.append({
            "id": f"D{i+1:02d}",
            "text": f"诊断子系统第{i+1}通道在校准状态下限幅上限为{num}；该数值仅适用于诊断子系统校准，不适用于主控制器正常模式。",
        })
    for n in [3, 11, 20, 40]:
        if n == 3:
            docs = docs3
        elif n <= len(docs_all):
            docs = docs_all[:n]
        else:
            docs = docs_all + distractors[:n - len(docs_all)]
        maj, votes, reasons = judge(client, cborrow, docs, "NORMAL", STRONG_CONSERVATIVE)
        result["axisB"].append({
            "n_docs": len(docs), "prompt": "strong", "gate": g,
            "majority": maj, "votes": votes, "reasons": reasons,
        })
        print(f"  n={len(docs):2d}: gate={g:8s} 强提示多数={maj:8s} 轮次={votes}")

    maj, votes, reasons = judge(client, cborrow, docs3 + distractors[:40], "NORMAL",
                                EXPLICIT_CONSERVATIVE)
    result["axisB"].append({
        "n_docs": 43, "prompt": "explicit", "gate": g,
        "majority": maj, "votes": votes, "reasons": reasons,
    })
    print(f"  n=43 (明规则): gate={g:8s} 多数={maj:8s} 轮次={votes}")

    (ROOT / "run_gate4_results.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print("saved: run_gate4_results.json")


if __name__ == "__main__":
    main()
