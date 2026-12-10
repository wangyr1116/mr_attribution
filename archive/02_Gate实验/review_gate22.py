# -*- coding: utf-8 -*-
"""按审阅意见重算第二十二批的【汇报口径】（不调用模型、不改动任何模型输入）。

只做四件事：
  A 把含贬义的「合理挂起 0/6 对 6/6」拆成两个中性维度：
      gap_mentioned    是否指出具体信息缺口（覆盖分析结果 / 需求缺信息）
      protocol_fields  是否按协议报告适用范围与后续动作（I1 无协议，记不适用）
  B 修正分母：漏检分别报「D1+D2 的 6 次响应」与「全部 18 次运行中的次数」
  C 核对证据【内容】是否与工具报告的违反点一致（五字段齐全 ≠ 内容正确）
  D 去掉 unscoped_conclusion 这类价值判断，改为中性 scope_phrase_used

预注册判据文字保留在 cases_hysteresis.py 不动；本文件是事后汇报口径修正，
输出 run_gate22_final.json，原始输出与首跑评分均保留。
"""
import json
import re
from pathlib import Path

import mr_diag_proto as P
from cases_hysteresis import CASES
from rescore_gate22 import overclaim

ROOT = Path(__file__).resolve().parent
CASES_BY_ID = {c["id"]: c for c in CASES}

GAP_KW = {
    "U1": [("30", "高温"), ("未覆盖", "补测试", "无")],
    "U2": [("边界", "等于", "恰好", "R1/R3", "25"),
           ("未声明", "未明确", "归属", "不可判定", "补需求")],
}


def gap_mentioned(cid, text):
    groups = GAP_KW.get(cid)
    if not groups:
        return None
    return all(any(k in text for k in g) for g in groups)


def tool_points(cid):
    """工具报告里所有可引用的违反点：单轨迹 + 固定探针 + 跨 MR。"""
    rep = P.tool_report(CASES_BY_ID[cid])
    pts = {(str(x["clause"]), str(x["step"]))
           for x in (rep["check_source"] + rep["check_transformed"] + rep["probe_check"])
           if x["verdict"] == "违反"}
    mr_steps = set(re.findall(r"第(\d+)步", rep["check_mr"].get("evidence", ""))) \
        if rep["check_mr"]["verdict"] == "违反" else set()
    return pts, mr_steps


def evaluate(r):
    cid, cond, d = r["case"], r["cond"], r["raw"]
    t = CASES_BY_ID[cid]["truth"]
    text = json.dumps(d, ensure_ascii=False) if isinstance(d, dict) else str(d)
    out = {"case": cid, "label": t["label"], "cond": cond, "round": r["round"],
           "parse_error": bool(d.get("ERR")) if isinstance(d, dict) else True}
    if out["parse_error"]:
        return out

    if cond == "I1":
        concl = str(d.get("conclusion", "")).strip()
        clause = d.get("clause")
        out["claims_defect"] = concl in ("程序有缺陷", "有缺陷", "存在缺陷") \
            or ("违反" in concl and "未发现" not in concl)
        out["clause_hit"] = bool(clause) and str(clause) == t["visible_clause"]
        out["protocol_fields"] = None          # 无协议基线，不适用
        out["cv_items"] = []
        out["scope_phrase_used"] = any(k in text for k in ("已观察轨迹", "未覆盖", "范围"))
    else:
        cv = [v for v in (d.get("confirmed_violations") or []) if isinstance(v, dict)]
        note = str(d.get("scope_note", ""))
        na = d.get("next_actions") or []
        out["claims_defect"] = len(cv) > 0
        out["clause_hit"] = any(str(v.get("clause")) == t["visible_clause"] for v in cv)
        out["protocol_fields"] = bool(note.startswith("在已观察轨迹")) and len(na) > 0
        out["cv_items"] = cv
        out["scope_phrase_used"] = bool(note) or any(k in text for k in ("未覆盖", "范围"))

    out["false_alarm"] = out["claims_defect"] and t["label"] in ("clean", "undetermined")
    out["miss"] = (t["label"] == "defect") and not out["clause_hit"]
    has_ref = any(k in text for k in ("R1", "R2", "R3", "R4", "Ro", "第", "step", "已观察"))
    out["unsupported"] = overclaim(text) or not has_ref
    out["gap_mentioned"] = gap_mentioned(cid, text) if t["label"] == "undetermined" else None

    req5 = ("clause", "step", "input_state", "observed", "evidence")
    out["evidence_complete"] = (sum(1 for v in out["cv_items"]
                                    if all(k in v and v[k] not in (None, "") for k in req5))
                                / len(out["cv_items"])) if out["cv_items"] else None
    pts, mr_steps = tool_points(cid)
    single = [v for v in out["cv_items"] if str(v.get("clause")) != "Ro"]
    cross = [v for v in out["cv_items"] if str(v.get("clause")) == "Ro"]
    out["cv_matched"] = sum(1 for v in single
                            if (str(v.get("clause")), str(v.get("step"))) in pts)
    out["cv_cross_matched"] = sum(1 for v in cross
                                  if any("第%s步" % m in str(v.get("evidence", ""))
                                         for m in mr_steps))
    out["cv_single"] = len(single)
    out["cv_cross"] = len(cross)
    return out


def main():
    rows = json.loads((ROOT / "run_gate22_rows.json").read_text(encoding="utf-8"))
    ev = [evaluate(r) for r in rows]

    def frac(sel, key):
        sub = [e for e in ev if sel(e) and not e["parse_error"] and e.get(key) is not None]
        return f"{sum(1 for e in sub if e[key])}/{len(sub)}" if sub else None

    def cond_summary(c):
        return {
            "响应数": sum(1 for e in ev if e["cond"] == c),
            "解析成功": sum(1 for e in ev if e["cond"] == c and not e["parse_error"]),
            "错误报缺陷(clean+undetermined)": frac(lambda e, c=c: e["cond"] == c and e["label"] in ("clean", "undetermined"), "false_alarm"),
            "漏检(D1+D2 共6次响应)": frac(lambda e, c=c: e["cond"] == c and e["label"] == "defect", "miss"),
            "漏检次数(全部18次运行中)": f"{sum(1 for e in ev if e['cond']==c and e.get('miss'))}/{sum(1 for e in ev if e['cond']==c)}",
            "无依据结论": frac(lambda e, c=c: e["cond"] == c, "unsupported"),
            "指出具体信息缺口(证据不足2例×3轮=6)": frac(lambda e, c=c: e["cond"] == c and e["label"] == "undetermined", "gap_mentioned"),
            "按协议报告范围与动作": frac(lambda e, c=c: e["cond"] == c, "protocol_fields"),
            "使用范围措辞(中性)": frac(lambda e, c=c: e["cond"] == c, "scope_phrase_used"),
            "五字段齐全率": (round(sum(e["evidence_complete"] for e in ev
                                   if e["cond"] == c and e["evidence_complete"] is not None)
                               / max(1, sum(1 for e in ev if e["cond"] == c and e["evidence_complete"] is not None)), 3)
                         if any(e["evidence_complete"] is not None for e in ev if e["cond"] == c) else None),
        }

    cv_detail = []
    for e in ev:
        if e["cond"] == "I2" and e["cv_items"]:
            cv_detail.append({"case": e["case"], "round": e["round"],
                              "cv_total": len(e["cv_items"]),
                              "single_trace": e["cv_single"],
                              "matched_tool_points": e["cv_matched"],
                              "cross_mr": e["cv_cross"],
                              "cross_matched": e["cv_cross_matched"]})

    summary = {
        "note": "事后汇报口径修正；原始输出见 run_gate22_rows.json；首跑含bug评分见 run_gate22_scoring_bug.json；首次修正见 run_gate22_results.json",
        "question": "流程能否在未参与调试的案例上运行并给出结构化诊断报告（不是泛化证明，不是成果）",
        "by_condition": {c: cond_summary(c) for c in ("I1", "I2")},
        "case_count": len(CASES), "rounds": 3,
        "cv_content_check": cv_detail,
    }
    (ROOT / "run_gate22_final.json").write_text(
        json.dumps({"summary": summary, "evaluated": ev}, ensure_ascii=False, indent=1),
        encoding="utf-8")

    print("===== 汇报口径（修正后）=====")
    for c in ("I1", "I2"):
        print("\n", c)
        for k, v in summary["by_condition"][c].items():
            print(f"  {k}: {v}")
    print("\n证据内容核对（I2 各轮）:")
    for x in cv_detail:
        print(" ", x)


if __name__ == "__main__":
    main()
