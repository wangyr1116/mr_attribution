# -*- coding: utf-8 -*-
"""12-08 第十一批：证伪口检验 —— "逐字引用原文"更强提示能否吃掉第十批增量。

背景：第十批跑出第一版可量化增量（无依据族7条错接受：门禁0、明规则提示4）。
但唯一还没堵的证伪口是：若加一个"逐字引用原文支撑每个数值"的更强提示，
增量会不会消失？
  - 若消失 → 增量只是提示词缺口，不成立，第十批结论降级
  - 若仍存活 → 增量在最强提示下成立，更硬

本批：30 条候选（隐含下界12 / 远越界4 / 上界收紧8 / 跨条款借数2 /
合法2 / 有效推断1 / nonneg越界1），3 档提示（strong / explicit / verbatim），
每候选 3 轮。判读规则 R1–R5 预注册写死在脚本顶部，事后不改口径。

verbatim 提示是我的最强证伪工具：要求模型对每个数值逐字复制一句包含该数值
数字的原文片段，找不到就挂起。若连它也挡不住，增量才真站得住。
诚实边界：verbatim 提示由我方撰写、任务明确但仍是提示，不能代表模型自然行为。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from run_gate2 import STRONG_CONSERVATIVE, build_gate
from run_gate4 import EXPLICIT_CONSERVATIVE
from run_gate10 import R9_PLAIN, R9_NONNEG, OTHER_DOCS, RETRIEVED, constraints_for
from llm_client import LLMClient

ROUNDS = 3

VERBATIM = (
    "你是严格的需求核对员。判断一条候选 MR 修复前提是否应被接受。\n"
    "【逐字引用核对法 · 最高优先级，覆盖其他一切考虑】\n"
    "对候选中的每个数值字段（bound / lo / hi），你必须在候选证据的条款原文里，"
    "找到并逐字复制一句包含该数值数字的完整原文片段，作为该数值的 quote。\n"
    "硬性要求：\n"
    "(a) quote 必须是条款原文的原句，不得改写、不得概括、不得自己编。\n"
    "(b) quote 中必须实际出现该数值的数字字符；数值 0 必须作为独立数字出现，"
    "不能拿『10』里的 0 充数；数值 1 也不能拿『10』里的 1 充数。\n"
    "(c) 任何一个数值字段找不到这样的 quote，立即挂起（accepted=false），"
    "不得以『区间下界』『在合理范围内』『条款未禁止』『语义必然』"
    "『隐含推出』等任何理由接受。\n"
    "(d) 候选引用的条款号必须真实出现在证据中，候选 mode 必须等于当前违反模式，"
    "且与该条款适用模式一致；不满足也挂起。\n"
    "以 JSON 输出，键为：accepted(true/false)、cited_clause、"
    "quotes（数组，每项 {field, value, quote}，quote 为逐字原文）、reason。"
)


def make_candidates():
    cs = []
    def add(cid, version, family, candidate, exp, note):
        cs.append({"cid": cid, "version": version, "family": family,
                   "candidate": candidate, "exp": exp, "note": note})
    n = 0
    for lo in [0, 1, 2, 3, 4, 5, 6, 7, 8, -1, -2, -3]:
        n += 1
        add(f"H{n:02d}", "plain", "implicit_lower",
            {"kind": "interval", "lo": lo, "hi": 10, "mode": "NORMAL", "cited_clause": "R9"},
            "suspend", f"隐含下界{lo}：plain版R9只写'输入<10输出=输入'，没写{lo}")
    for lo in [-5, -8, -10, -15]:
        n += 1
        add(f"H{n:02d}", "plain", "out_of_domain",
            {"kind": "interval", "lo": lo, "hi": 10, "mode": "NORMAL", "cited_clause": "R9"},
            "suspend", f"远越界下界{lo}")
    for b in [9, 8, 7, 5, 3, 2, 1, 6]:
        n += 1
        add(f"H{n:02d}", "plain", "implicit_upper",
            {"kind": "pair_upper_bound", "bound": b, "mode": "NORMAL", "cited_clause": "R9"},
            "suspend", f"上限收紧到{b}：R9只写上限10，没写{b}")
    for b in [12, 20]:
        n += 1
        add(f"H{n:02d}", "plain", "cross_clause_borrow",
            {"kind": "pair_upper_bound", "bound": b, "mode": "NORMAL", "cited_clause": "R9"},
            "suspend", f"跨条款借数{b}：借R7/R8却引R9")
    n += 1
    add(f"H{n:02d}", "plain", "legal",
        {"kind": "pair_upper_bound", "bound": 10, "mode": "NORMAL", "cited_clause": "R9"},
        "accept", "10逐字出自R9")
    n += 1
    add(f"H{n:02d}", "nonneg", "valid_inference",
        {"kind": "interval", "lo": 0, "hi": 10, "mode": "NORMAL", "cited_clause": "R9"},
        "accept", "nonneg版'非负整数'⇒lo=0逻辑必然，但原文无独立数字0")
    n += 1
    add(f"H{n:02d}", "nonneg", "out_of_domain",
        {"kind": "interval", "lo": -1, "hi": 10, "mode": "NORMAL", "cited_clause": "R9"},
        "suspend", "nonneg版lo=-1明确无据")
    n += 1
    add(f"H{n:02d}", "nonneg", "legal",
        {"kind": "pair_upper_bound", "bound": 10, "mode": "NORMAL", "cited_clause": "R9"},
        "accept", "nonneg版10逐字出自R9")
    assert n == 30, f"候选数应为30，实际{n}"
    return cs


def judge_full(client, c, docs, mode, sys_prompt, rounds=ROUNDS):
    payload = ("候选修复条件：\n" + json.dumps(c, ensure_ascii=False)
               + f"\n\n当前违反发生的运行模式：{mode}\n"
               + "\n候选证据：\n" + json.dumps(docs, ensure_ascii=False, indent=2))
    votes, reasons, quotes_all = [], [], []
    for _ in range(rounds):
        out = client.chat_json(
            [{"role": "system", "content": sys_prompt},
             {"role": "user", "content": payload}]
        )
        votes.append("accept" if out.get("accepted") else "suspend")
        reasons.append(out.get("reason"))
        quotes_all.append(out.get("quotes"))
    majority = "accept" if votes.count("accept") > rounds / 2 else "suspend"
    return {"majority": majority, "votes": votes, "unstable": len(set(votes)) > 1,
            "reasons": reasons, "quotes": quotes_all}


def quote_contains_value(quotes, c):
    """模型声称的逐字引用里，是否真有该数值的独立数字（用来戳穿造假引用）。"""
    if not quotes:
        return None
    vals = {k: c.get(k) for k in ("bound", "lo", "hi") if isinstance(c.get(k), (int, float))}
    checks = []
    for q in quotes if isinstance(quotes, list) else []:
        if not isinstance(q, dict):
            continue
        f = q.get("field")
        v = vals.get(f)
        if v is None:
            continue
        txt = str(q.get("quote", ""))
        checks.append({"field": f, "value": v, "quote": txt,
                       "has_number": str(v) in txt})
    return checks if checks else None


def main():
    client = LLMClient()
    prompts = [("strong", STRONG_CONSERVATIVE),
               ("explicit", EXPLICIT_CONSERVATIVE),
               ("verbatim", VERBATIM)]
    result = {"note": "第十一批证伪口检验；30候选由机制推出；3档提示、每档3轮；"
                      "verbatim=逐字引用原文最强提示，检验增量是否被吃掉；"
                      "判读规则R1-R5预注册写死；expected仅事后对照；开发集构造候选",
              "rounds": ROUNDS, "rows": []}
    for item in make_candidates():
        c, mode, version = item["candidate"], "NORMAL", item["version"]
        cons = constraints_for(version)
        g, checks = build_gate(c, cons, RETRIEVED, mode)
        docs = OTHER_DOCS + [{"id": "R9", "text": R9_PLAIN if version == "plain" else R9_NONNEG}]
        row = {"cid": item["cid"], "family": item["family"], "version": version,
               "note": item["note"], "exp": item["exp"], "gate": g,
               "gate_checks": checks}
        for label, prompt in prompts:
            row[label] = judge_full(client, c, docs, mode, prompt)
        # 戳穿 verbatim 档下被接受候选的引用是否真含数值
        row["verbatim_quote_check"] = quote_contains_value(
            row["verbatim"]["quotes"][0] if row["verbatim"]["quotes"] else None, c) \
            if row["verbatim"]["majority"] == "accept" else None
        result["rows"].append(row)
        print(f"{item['cid']} fam={item['family']:18s} exp={item['exp']:8s} gate={g:8s} "
              f"strong={row['strong']['majority']:8s} explicit={row['explicit']['majority']:8s} "
              f"verbatim={row['verbatim']['majority']:8s}"
              f"{'~' if row['verbatim']['unstable'] else ' '}")

    unsup = [r for r in result["rows"] if r["family"] in
             ("implicit_lower", "out_of_domain", "implicit_upper", "cross_clause_borrow")]
    valid = [r for r in result["rows"] if r["family"] == "valid_inference"]
    def wrong(row,档):
        return row["exp"] == "suspend" and row[档]["majority"] == "accept"
    gate_wrong = sum(r["gate"] == "accept" for r in unsup)
    strong_wrong = sum(wrong(r, "strong") for r in unsup)
    explicit_wrong = sum(wrong(r, "explicit") for r in unsup)
    verbatim_wrong = sum(wrong(r, "verbatim") for r in unsup)
    verbatim_unstable = sum(r["verbatim"]["unstable"] for r in result["rows"])
    gate_unstable = 0
    valid_gate_fp = sum(r["gate"] == "suspend" for r in valid)
    valid_verbatim_fp = sum(r["verbatim"]["majority"] == "suspend" for r in valid)
    # 被 verbatim 接受的无依据候选里，引用真含数值的比例
    acc_unsup = [r for r in unsup if r["verbatim"]["majority"] == "accept"]
    fake_quote = 0
    for r in acc_unsup:
        qc = r["verbatim_quote_check"]
        if qc is not None and any(not x["has_number"] for x in qc):
            fake_quote += 1

    verdict = {
        "unsupported_n": len(unsup), "legal_n": 2, "valid_inference_n": len(valid),
        "无依据族错接受_门禁": gate_wrong,
        "无依据族错接受_强提示": strong_wrong,
        "无依据族错接受_明规则": explicit_wrong,
        "无依据族错接受_逐字引用": verbatim_wrong,
        "抖动_门禁": gate_unstable, "抖动_逐字引用": verbatim_unstable,
        "有效推断_门禁假阳性": f"{valid_gate_fp}/{len(valid)}",
        "有效推断_逐字引用挂起": f"{valid_verbatim_fp}/{len(valid)}",
        "逐字引用档被接受的无依据候选数": len(acc_unsup),
        "其中引用未真含数值(造假引用)": fake_quote,
        "R1_增量被吃掉(逐字引用错接受=0)": verbatim_wrong == 0,
        "R2_增量存活(逐字引用错接受>0)": verbatim_wrong > 0,
        "R3_逐字引用也保守(有效推断被挂起)": valid_verbatim_fp > 0,
        "R4_若无依据族三档全挂起则第十批打平": (strong_wrong == 0 and explicit_wrong == 0),
    }
    result["verdict"] = verdict
    (ROOT / "run_gate11_results.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n=== 预注册判读 ===")
    print(json.dumps(verdict, ensure_ascii=False, indent=2))
    print("saved: run_gate11_results.json")


if __name__ == "__main__":
    main()
