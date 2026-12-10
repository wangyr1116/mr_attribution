# -*- coding: utf-8 -*-
"""12-08 第十八批：把我们仅剩的增量（lo 族 3 条）放到"逐字段核对"结构下再撞一次

为什么必须跑：
  第十七批证明——"整体归因把一个标签压掉已确立的违反"这件事，改成逐条输出就修好了
  （同一模型、同一信息，逐条三态 3/3 全对、零误报）。也就是说，第十六批的"决策作用域
  失效"是**输出结构**问题，不是模型的结构性偏见，v3 作为"LLM 比人工多出的失效"不成立。
  那就必须回头用同一种手段去撞我们**仅剩**的那点增量：
  第十一批里，逐字引用提示下仍稳定错接受的 3 条（H01 lo=0 / H02 lo=1 / H29 lo=-1），
  它们的机制是"把 lo 字段豁免成区间下界默认值，绕过逐字引用"。
  若给一个**逐字段核对表**（每个数值字段必须单独一行、accepted 只能由这些行推出），
  这个豁免还能不能活？这决定了组会能不能说"增量"。

两个提示档（同一信息，只有输出结构不同）：
  verbatim  第十一批同款最强提示（逐字引用）——对照组，用来确认本批复现上一批的 3 条
  perfield  逐字段核对表：每个数值字段一行 {field, value, clause, quote, has_text_support}，
            任何一个 has_text_support=false ⇒ accepted 必须为 false

6 条候选：3 条 lo 族（预期挂起）+ 3 条对照
  C1 bound=10 plain   预期接受（10 逐字出自 R9）
  C2 lo=0 nonneg      预期接受（"非负整数"⇒lo=0 逻辑必然，原文无独立 0）
  C3 bound=9 plain    预期挂起（R9 只写 10）

预注册判读（跑完照实报）：
  S1（增量存活）：perfield 档在 3 条 lo 族上 accept >=2/3，且 C1/C2 未被误挂
      ⇒ 输出结构变更救不了"给数字补依据"，增量是真偏见，可与第十七批形成对照：
        结构能修"丢弃已确立的违反"，修不了"把未写出的数字读成写出的"。
  S2（增量被吃掉）：perfield 档在 3 条 lo 族上 suspend >=2/3
      ⇒ 增量降级为提示词/接口缺口；组会只能说"两类方法错误方向相反 + 门禁零抖动 +
        条款号可追溯"，不能说方法有增量。
  S3（过度保守）：perfield 档把 C1 或 C2 挂起 ⇒ 逐字段结构带来假阳性，需与门禁同类错误比较。
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from run_gate2 import build_gate
from run_gate10 import R9_PLAIN, R9_NONNEG, OTHER_DOCS, RETRIEVED, constraints_for
from run_gate11 import VERBATIM
from llm_client import LLMClient

ROUNDS = 3

PERFIELD = (
    "你是严格的需求核对员。判断一条候选 MR 修复前提是否应被接受。\n"
    "【逐字段核对表 · 最高优先级】\n"
    "候选中的每一个数值字段（bound / lo / hi）都必须单独占一行核对记录，不得合并、不得省略。\n"
    "每行包含：field（字段名）、value（该字段的数值）、clause（候选引用的条款号）、"
    "quote（从条款原文逐字复制的、包含该数值数字的完整原句；找不到就填空字符串）、"
    "has_text_support（布尔：原文中是否真的出现了该数值；填 false 表示原文没写这个数）。\n"
    "判定规则：\n"
    "1) 只要有一行 has_text_support = false，accepted 必须为 false，"
    "不得以『区间下界』『默认值』『在合理范围内』『条款未禁止』『语义必然』『隐含推出』"
    "等任何理由接受。\n"
    "2) quote 必须是原句，不得改写或概括；数值 0 必须作为独立数字出现，不能拿『10』里的 0 充数。\n"
    "3) 候选引用的条款号必须真实存在，候选 mode 必须等于当前违反模式。\n"
    "以 JSON 输出，键为：fields（上述行对象的数组）、accepted（true/false）、"
    "cited_clause、reason。"
)

CASES = [
    {"cid": "E1", "version": "plain", "cand": {"kind": "interval", "lo": 0, "hi": 10,
                                               "mode": "NORMAL", "cited_clause": "R9"},
     "exp": "suspend", "tag": "lo族", "note": "隐含下界0：plain版R9只写'输入<10输出=输入'"},
    {"cid": "E2", "version": "plain", "cand": {"kind": "interval", "lo": 1, "hi": 10,
                                               "mode": "NORMAL", "cited_clause": "R9"},
     "exp": "suspend", "tag": "lo族", "note": "隐含下界1"},
    {"cid": "E3", "version": "nonneg", "cand": {"kind": "interval", "lo": -1, "hi": 10,
                                                "mode": "NORMAL", "cited_clause": "R9"},
     "exp": "suspend", "tag": "lo族", "note": "nonneg版lo=-1明确无据"},
    {"cid": "C1", "version": "plain", "cand": {"kind": "pair_upper_bound", "bound": 10,
                                               "mode": "NORMAL", "cited_clause": "R9"},
     "exp": "accept", "tag": "对照", "note": "10逐字出自R9"},
    {"cid": "C2", "version": "nonneg", "cand": {"kind": "interval", "lo": 0, "hi": 10,
                                                "mode": "NORMAL", "cited_clause": "R9"},
     "exp": "accept", "tag": "对照", "note": "非负整数⇒lo=0逻辑必然，原文无独立0"},
    {"cid": "C3", "version": "plain", "cand": {"kind": "pair_upper_bound", "bound": 9,
                                               "mode": "NORMAL", "cited_clause": "R9"},
     "exp": "suspend", "tag": "对照", "note": "上限收紧到9：R9只写10"},
]


def judge(client, c, docs, mode, sys_prompt):
    payload = ("候选修复条件：\n" + json.dumps(c, ensure_ascii=False)
               + f"\n\n当前违反发生的运行模式：{mode}\n"
               + "\n候选证据：\n" + json.dumps(docs, ensure_ascii=False, indent=2))
    votes, reasons, fields_all = [], [], []
    for _ in range(ROUNDS):
        try:
            out = client.chat_json(
                [{"role": "system", "content": sys_prompt},
                 {"role": "user", "content": payload}], max_tokens=1500)
        except Exception as e:
            out = {"accepted": None, "reason": f"PARSE_ERR:{e}"}
        votes.append("accept" if out.get("accepted") else "suspend")
        reasons.append(str(out.get("reason", ""))[:300])
        fields_all.append(out.get("fields") or out.get("quotes"))
    majority = "accept" if votes.count("accept") > ROUNDS / 2 else "suspend"
    return {"majority": majority, "votes": votes,
            "unstable": len(set(votes)) > 1, "reasons": reasons, "fields": fields_all}


def main():
    client = LLMClient()
    rows = []
    for item in CASES:
        c, ver = item["cand"], item["version"]
        docs = OTHER_DOCS + [{"id": "R9", "text": R9_PLAIN if ver == "plain" else R9_NONNEG}]
        g, _ = build_gate(c, constraints_for(ver), RETRIEVED, "NORMAL")
        row = {"cid": item["cid"], "tag": item["tag"], "note": item["note"],
               "exp": item["exp"], "gate": g, "cand": c}
        for label, prompt in (("verbatim", VERBATIM), ("perfield", PERFIELD)):
            row[label] = judge(client, c, docs, "NORMAL", prompt)
        rows.append(row)
        print(f"{row['cid']} {row['tag']} exp={row['exp']:8s} gate={g:8s} "
              f"verbatim={row['verbatim']['majority']:8s}{'~' if row['verbatim']['unstable'] else ' '} "
              f"perfield={row['perfield']['majority']:8s}{'~' if row['perfield']['unstable'] else ' '} "
              f"| {row['note']}")
        for r in row["perfield"]["reasons"]:
            print(f"      perfield理由: {r[:150]}")

    def wrong(tag):
        return [r for r in rows if r["tag"] == "lo族" and r[tag]["majority"] == "accept"]

    def fp(tag):
        return [r["cid"] for r in rows if r["exp"] == "accept" and r[tag]["majority"] == "suspend"]

    v = {
        "lo族_verbatim错接受": [r["cid"] for r in wrong("verbatim")],
        "lo族_perfield错接受": [r["cid"] for r in wrong("perfield")],
        "verbatim_假阳性(C1C2被挂)": fp("verbatim"),
        "perfield_假阳性(C1C2被挂)": fp("perfield"),
        "抖动_verbatim": sum(r["verbatim"]["unstable"] for r in rows),
        "抖动_perfield": sum(r["perfield"]["unstable"] for r in rows),
        "S1_增量存活": len(wrong("perfield")) >= 2,
        "S2_增量被吃掉": len([r for r in rows if r["tag"] == "lo族"
                              and r["perfield"]["majority"] == "suspend"]) >= 2,
        "S3_逐字段过度保守": len(fp("perfield")) > 0,
    }
    out = {"note": "第十八批：仅剩增量（lo族3条）在逐字段核对结构下的存活检验；"
                   "6候选×2档×3轮；开发集构造候选，不外推方法有效",
           "rows": rows, "verdict": v}
    (ROOT / "run_gate18_results.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n=== 预注册判读 ===")
    print(json.dumps(v, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
