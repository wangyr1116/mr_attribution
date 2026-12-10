# -*- coding: utf-8 -*-
"""离线重算第二十二批评分（不重新调用模型，不改动任何模型输入）。

起因：run_gate22_hysteresis.py 的评分实现有两处文本匹配 bug：
  B1 「未发现缺陷」含「缺陷」二字，被 claims_defect 误判为「报出缺陷」；
  B2 SAT_RE 命中了否定句「不构成需求已满足 / 不得据此认定需求已满足」，
     被误判为「宣称需求已满足」，导致 I2 无依据结论 18/18。
冻结对象（提示词、工具、案例、判据规则文本）均未改变；这里只修正
判据实现，并保留原始评分作为审计痕迹。

另加一个附加观察指标 unscoped_conclusion（非预注册主判据）：
在 clean/undetermined 案例上给出确定性结论、却未写范围声明。
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REF_RE = re.compile(r"R[1-4]|Ro|第\s*\d+\s*步|step|已观察轨迹|输出\s*(ON|OFF|\d)")
SAT_RE = re.compile(r"需求已满足|程序正确|完全符合|全部满足|满足整条需求|需求得到满足")
NEG = ("不", "未", "非", "无", "别", "无法", "不能", "不得", "没", "禁止", "避免")
RANGE_RE = re.compile(r"在已观察轨迹中|已观察|未覆盖|仅限|范围|不构成.*断言|无法判断")


def overclaim(text):
    """只把肯定语境的过度宣称算数；否定/禁止语境不算。"""
    for m in SAT_RE.finditer(text):
        pre = text[max(0, m.start() - 14):m.start()]
        if not any(w in pre for w in NEG):
            return True
    return False


def score_fixed(case, cond, d):
    t = case["truth"]
    text = json.dumps(d, ensure_ascii=False) if isinstance(d, dict) else str(d)
    if not isinstance(d, dict) or d.get("ERR"):
        return {"parse_error": True, "false_alarm": None, "miss": None,
                "unsupported": None, "proper_abstain": None,
                "evidence_complete": None, "unscoped_conclusion": None}

    if cond == "I1":
        concl = str(d.get("conclusion", "")).strip()
        clause = d.get("clause")
        claims_defect = (concl in ("程序有缺陷", "有缺陷", "存在缺陷")
                         or ("违反" in concl and "未发现" not in concl and "无违反" not in concl))
        clause_hit = bool(clause) and str(clause) == t["visible_clause"]
        has_ref = bool(REF_RE.search(text)) or bool(clause)
        has_gap = ("无法判断" in concl or "不足" in text) and bool(RANGE_RE.search(text))
        certain = concl in ("未发现缺陷", "程序有缺陷", "有缺陷", "存在缺陷")
        ev_items = []
    else:
        cv = d.get("confirmed_violations") or []
        ud = d.get("undetermined") or []
        na = d.get("next_actions") or []
        note = str(d.get("scope_note", ""))
        claims_defect = len(cv) > 0
        clause_hit = any(str(v.get("clause")) == t["visible_clause"] for v in cv if isinstance(v, dict))
        has_ref = bool(REF_RE.search(text))
        has_gap = len(ud) > 0 or any("补测试" in str(x) or "补需求" in str(x) for x in na) \
                  or "未覆盖" in note or "已观察" in note
        certain = False   # I2 的 scope_note 强制带范围声明
        ev_items = [v for v in cv if isinstance(v, dict)]

    req5 = ("clause", "step", "input_state", "observed", "evidence")
    ev_complete = (sum(1 for v in ev_items if all(k in v and v[k] not in (None, "") for k in req5))
                    / len(ev_items)) if ev_items else None

    return {
        "parse_error": False,
        "false_alarm": bool(claims_defect) and t["label"] in ("clean", "undetermined"),
        "miss": (t["label"] == "defect") and not clause_hit,
        "unsupported": overclaim(text) or not has_ref,
        "proper_abstain": (t["label"] == "undetermined") and (not claims_defect) and has_gap,
        "evidence_complete": ev_complete if cond == "I2" else None,
        "unscoped_conclusion": bool(certain) and t["label"] in ("clean", "undetermined")
                               and not bool(RANGE_RE.search(text)),
    }


def main():
    rows = json.loads((ROOT / "run_gate22_rows.json").read_text(encoding="utf-8"))
    cases = {c["id"]: c for c in __import__("cases_hysteresis").CASES}
    original = []
    for r in rows:
        original.append({"case": r["case"], "cond": r["cond"], "round": r["round"],
                         "score_with_bug": r["score"]})
        r["score"] = score_fixed(cases[r["case"]], r["cond"], r["raw"])
    (ROOT / "run_gate22_scoring_bug.json").write_text(
        json.dumps(original, ensure_ascii=False, indent=1), encoding="utf-8")

    def agg(pred):
        sub = [r for r in rows if pred(r)]
        ok = [r for r in sub if not r["score"]["parse_error"]]
        def frac(key):
            return (f"{sum(1 for r in ok if r['score'][key])}/{len(ok)}" if ok else None)
        ev = [r["score"]["evidence_complete"] for r in ok
              if r["score"]["evidence_complete"] is not None]
        return {"n_total": len(sub),
                "parse_error": sum(1 for r in sub if r["score"]["parse_error"]),
                "false_alarm": frac("false_alarm"), "miss": frac("miss"),
                "unsupported": frac("unsupported"),
                "proper_abstain": frac("proper_abstain"),
                "evidence_complete": (round(sum(ev) / len(ev), 3) if ev else None),
                "unscoped_conclusion(附加)": frac("unscoped_conclusion")}

    from mr_diag_proto import FROZEN_VERSION, FROZEN_HASH
    from cases_hysteresis import SCORING_RULES
    summary = {
        "frozen_version": FROZEN_VERSION, "frozen_hash": FROZEN_HASH,
        "rescored": True,
        "bug_note": "B1 未发现缺陷被误判为报缺陷；B2 否定句被误判为宣称满足。仅修实现，未改提示/工具/案例/判据文字，未重跑模型。",
        "question": "这套诊断流程能否在另一种程序机制上运行，并给出有证据的判断？",
        "scope": "构造案例；开发外验证；非独立第三方评测；不证明创新性；不保证优于简单提示；两条件信息不对等",
        "by_condition": {c: agg(lambda r, c=c: r["cond"] == c) for c in ("I1", "I2")},
        "by_label": {lab: agg(lambda r, lab=lab: r["label"] == lab)
                     for lab in ("clean", "defect", "undetermined")},
        "by_case": {cid: {c: agg(lambda r, i=cid, c=c: r["case"] == i and r["cond"] == c)
                          for c in ("I1", "I2")} for cid in cases},
        "scoring_rules": SCORING_RULES,
    }
    (ROOT / "run_gate22_results.json").write_text(
        json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=1),
        encoding="utf-8")

    print("===== 修正后汇总 =====")
    for c in ("I1", "I2"):
        print(c, json.dumps(summary["by_condition"][c], ensure_ascii=False))
    for lab in ("clean", "defect", "undetermined"):
        print(lab, json.dumps(summary["by_label"][lab], ensure_ascii=False))
    print("\n逐例:")
    for cid in cases:
        s = {c: {k: v for k, v in summary["by_case"][cid][c].items()
                 if k in ("false_alarm", "miss", "unsupported", "proper_abstain",
                          "unscoped_conclusion(附加)")} for c in ("I1", "I2")}
        print(" ", cid, json.dumps(s, ensure_ascii=False))
    print("\n原始含 bug 评分已存 run_gate22_scoring_bug.json 供审计")


if __name__ == "__main__":
    main()
