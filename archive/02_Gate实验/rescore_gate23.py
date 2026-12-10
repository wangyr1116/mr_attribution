# -*- coding: utf-8 -*-
"""第二十三批【汇报口径】修正：clause 归一化 + 语义判「是否声明违反」。

背景：run_gate23_baselines.py 直接复用 review_gate22.evaluate 的机械判据，
其中 clause_hit 要求 clause 全字等于 "R1"/"R3"。B1 把 clause 写成
"R3（滞回保持）"、"R1（上阈值）：温度 >= 25 时…"，导致：
  - 明明报出了正确违反点，却被判「漏检 6/6」
  - 证据点全被判「0/49 匹配工具违反点」
这是评分器文本匹配过严的假象（第四批以来第四次同类问题），不是模型错误。

同时 B1 把「一致 / 符合 / 未发现违反」的步也列进 confirmed_violations，
使「cv 非空即报缺陷」的机械判据虚高。本文件按两条透明规则重判：
  R1 clause 归一化：正则提取 R[1-4] / Ro
  R2 声明违反判定：evidence 文本的否定语境优先 + 强违反词

不调用模型、不改动任何提示词/规格/案例/冻结产物。
输出 run_gate23_final.json；机械口径 run_gate23_results.json 原样保留作审计。
"""
import json
import re
from pathlib import Path

import mr_diag_proto as P
from cases_hysteresis import CASES
from review_gate22 import evaluate, tool_points
from ablate_gate22 import b2_report

ROOT = Path(__file__).resolve().parent
CASES_BY_ID = {c["id"]: c for c in CASES}
CLAUSE_RE = re.compile(r"R[1-4]|Ro")

NEG_STRONG = ("未发现违反", "未违反", "不违反", "无违反", "未见违反")
NEG_SOFT = ("一致", "符合", "满足", "正确", "无违规")
POS_STRONG = ("违反", "不一致", "但观察", "实际却", "实际为", "不符", "应为", "必须为")


def norm_clause(s):
    m = CLAUSE_RE.findall(str(s))
    return m[0] if m else None


def declares_violation(v):
    """该条是否在声明『违反』。否定语境优先；有歧义时要求强违反词。"""
    ev = (str(v.get("evidence", "")) + " " + str(v.get("why", "")) + " "
          + str(v.get("missing", "")))
    if any(k in ev for k in NEG_STRONG):
        return False
    if any(k in ev for k in NEG_SOFT):
        return any(k in ev for k in ("违反", "不一致", "但观察", "实际却", "实际为"))
    return any(k in ev for k in POS_STRONG)


def load_all_ev():
    new = json.loads((ROOT / "run_gate23_rows.json").read_text(encoding="utf-8"))
    old = json.loads((ROOT / "run_gate22_rows.json").read_text(encoding="utf-8"))
    groups = [
        ("I1", [r for r in old if r["cond"] == "I1"], "simple"),
        ("B0", [r for r in new if r["cond"] == "B0"], "simple"),
        ("B1", [r for r in new if r["cond"] == "B1"], "structured"),
        ("I2", [r for r in old if r["cond"] == "I2"], "structured"),
        ("B2", [{"case": c["id"], "round": rnd, "raw": b2_report(c)}
                for c in CASES for rnd in (1, 2, 3)], "structured"),
    ]
    out = []
    for tag, rows, fmt in groups:
        for r in rows:
            pseudo = {"case": r["case"], "round": r["round"],
                      "cond": "I1" if fmt == "simple" else "I2", "raw": r["raw"]}
            e = evaluate(pseudo)
            e["cond"], e["format"] = tag, fmt
            e["raw"] = r["raw"]
            out.append(e)
    return out


def rejudge(e):
    """在机械判据基础上，用归一化口径覆盖四个字段。"""
    d = e["raw"]
    out = dict(e)
    if e["parse_error"] or not isinstance(d, dict):
        return out
    t = CASES_BY_ID[e["case"]]["truth"]

    if e["format"] == "simple":
        concl = str(d.get("conclusion", ""))
        out["claims_defect"] = ("缺陷" in concl or "违反" in concl) and "未发现" not in concl
        out["clause_hit"] = bool(norm_clause(d.get("clause"))) and \
            norm_clause(d.get("clause")) == t["visible_clause"]
        out["cv_real"] = []
        out["cv_misuse"] = None
    else:
        cv = [v for v in (d.get("confirmed_violations") or []) if isinstance(v, dict)]
        real = [v for v in cv if declares_violation(v)]
        out["cv_real"] = real
        out["cv_misuse"] = len(cv) - len(real)
        out["claims_defect"] = len(real) > 0
        out["clause_hit"] = any(norm_clause(v.get("clause")) == t["visible_clause"]
                                for v in real)
        pts, _ = tool_points(e["case"])
        out["cv_matched"] = sum(1 for v in real
                               if norm_clause(v.get("clause")) != "Ro"
                               and (str(norm_clause(v.get("clause"))), str(v.get("step"))) in pts)
        out["cv_single"] = len([v for v in real if norm_clause(v.get("clause")) != "Ro"])

    out["false_alarm"] = out["claims_defect"] and t["label"] in ("clean", "undetermined")
    out["miss"] = (t["label"] == "defect") and not out["clause_hit"]
    return out


def main():
    ev = [rejudge(e) for e in load_all_ev()]
    order = ("I1", "B0", "B1", "I2", "B2")

    def frac(c, key, pred=lambda e: True):
        sub = [e for e in ev if e["cond"] == c and pred(e) and not e["parse_error"]
               and e.get(key) is not None]
        return f"{sum(1 for e in sub if e[key])}/{len(sub)}" if sub else None

    table = {}
    for c in order:
        sub = [e for e in ev if e["cond"] == c and not e["parse_error"]]
        structured = [e for e in sub if e["format"] == "structured"]
        tot = sum(e.get("cv_single", 0) for e in structured)
        mat = sum(e.get("cv_matched", 0) for e in structured)
        misuse = sum((e.get("cv_misuse") or 0) for e in structured)
        allcv = sum(len(e["raw"].get("confirmed_violations") or [])
                    for e in structured if isinstance(e["raw"], dict))
        table[c] = {
            "响应数": len(sub) + sum(1 for e in ev if e["cond"] == c and e["parse_error"]),
            "错误报缺陷(归一化)": frac(c, "false_alarm", lambda e: e["label"] in ("clean", "undetermined")),
            "漏检(D1+D2 共6次, 归一化)": frac(c, "miss", lambda e: e["label"] == "defect"),
            "无依据结论": frac(c, "unsupported"),
            "指出具体信息缺口": frac(c, "gap_mentioned", lambda e: e["label"] == "undetermined"),
            "按协议报告范围与动作": frac(c, "protocol_fields"),
            "五字段齐全率": (round(sum(e["evidence_complete"] for e in sub
                                       if e["evidence_complete"] is not None)
                                  / max(1, sum(1 for e in sub if e["evidence_complete"] is not None)), 3)
                            if any(e["evidence_complete"] is not None for e in sub) else None),
            "证据内容匹配工具违反点(归一化)": f"{mat}/{tot}" if tot else "不适用",
            "confirmed_violations 条目总数": allcv if allcv else "不适用",
            "其中非违反陈述(字段误用)": ("不适用（确定性模板，cv 全由 verdict=违反 生成）"
                                   if c == "B2" else (misuse if allcv else "不适用")),
        }

    res = {
        "note": ("归一化口径。机械口径见 run_gate23_results.json（因 clause 写法差异失真，"
                 "其『B1 漏检 6/6 / 匹配 0/49』作废，仅保留作审计）。"),
        "rules": {"clause": "正则提取 R[1-4]|Ro，不再全字匹配",
                  "declares_violation": "否定语境（未发现违反/一致/符合…）优先；有歧义时要求强违反词",
                  "scope": "未调用模型；未改任何提示词/规格/案例/冻结产物"},
        "by_condition": table,
        "mechanical_vs_normalized_B1": {
            "机械": "漏检 6/6、误报 3/12、证据匹配 0/49（作废）",
            "归一化": {k: v for k, v in table["B1"].items()},
            "原因": "B1 clause 写成『R3（滞回保持）』等带说明文本，全字匹配失败；"
                    "且把一致的步也放进 confirmed_violations，导致『非空即报缺陷』虚高",
        },
        "key_findings": [
            "五个条件在【误报 0/12、无依据 0/18】上全部打平；漏检仅 I1/B0 各 1/6，"
            "B1/I2/B2 均 0/6。归一化后『工具判定让判断更准』不成立。",
            "B0→B1（同观察、同无工具，仅输出协议不同）：协议字段 0/18→18/18、"
            "五字段 1.000、范围措辞 0/18→18/18。⇒ 输出格式效应只体现在【报告完整度】，"
            "不体现在正确性；这是本轮唯一干净可归因的差异。",
            "B1→I2（同观察、同协议，仅有无工具判定）：正确性打平，"
            "差异是真违反条目覆盖数 14→33 与字段误用 35/49(71.4%)→0/36。⇒ 工具加工的价值是"
            "【核对覆盖更全、字段更干净】，不是『判断更对』。",
            "B1 自行推演的真违反点 14/14 命中工具违反点，说明自行核对在本案例可行；"
            "但 49 条 cv 里有 35 条（71.4%）是『一致/未发现违反』的步，属输出字段误用"
            "——即把逐点核对表整体塞进了 confirmed_violations。",
            "I2 与 B2 在所有指标上仍完全重合 ⇒ 现有指标无法区分 LLM 组织与固定模板，"
            "需报告效用人工评价。",
            "B2 的『字段误用 3 条』是语义规则对模板跨 MR 项（无『违反』字样）的假阴性，"
            "不是模板错误，故标不适用。",
            "B1 未拿到工具覆盖报告，『指出信息缺口 3/6 vs I2 6/6』信息源不同，只描述不比较。",
        ],
        "boundary": ("本轮不证明创新性、不证明真实任务收益、不证明 LLM 或 MR 的额外价值；"
                     "B1 被提示词要求『自行逐点核对』，若允许调用核验工具则结果会变"
                     "（第十九批 run_gate21 已证工具辅助可修复），故不能外推为模型能力上限。"
                     "六案例×三轮仍是六个构造案例。"),
    }
    (ROOT / "run_gate23_final.json").write_text(
        json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")

    print("===== 归一化口径总表 =====")
    for c in order:
        print(f"\n[{c}]")
        for k, v in table[c].items():
            print(f"  {k}: {v}")
    print("\n===== B1 真违反条目样例（确认归一化不是蒙对）=====")
    for e in ev:
        if e["cond"] == "B1" and e.get("cv_real"):
            print(f"  {e['case']} r{e['round']}: "
                  + " | ".join(f"{norm_clause(v.get('clause'))}@第{v.get('step')}步"
                               for v in e["cv_real"][:4]))
            if e["case"] == "D2":
                break


if __name__ == "__main__":
    main()
