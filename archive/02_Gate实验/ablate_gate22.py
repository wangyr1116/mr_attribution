# -*- coding: utf-8 -*-
"""离线回答：「按 B0/B1/B2 三层基线框架，现有数据能验证到哪一步？」

不调用模型、不改动任何模型输入、不修改冻结的规格/提示/案例/判据。
只做四件事：
  A 构造 B2（确定性检查 + 固定报告模板）：把 tool_report 机械渲染成结构化报告
  B 用 review_gate22.evaluate 同一把尺子给 B2 打分，与已有 I1/I2 并列
  C 归因拆解：I2 的输出里，哪些是工具报告的逐字转录、哪些是 LLM 新增组织文本
  D 输入对等性清单：各方案实际拿到的「观察项 / 判定项」数量差

输出 ablate_gate22_results.json。所有结论只针对构造案例。
"""
import json
import re
from pathlib import Path

import mr_diag_proto as P
from cases_hysteresis import CASES
from review_gate22 import evaluate

ROOT = Path(__file__).resolve().parent
CASES_BY_ID = {c["id"]: c for c in CASES}
TRACE_KEYS = ("check_source", "check_transformed", "probe_check")

SCOPE_NOTE = ("在已观察轨迹中未发现其余违反；未覆盖项见下方；"
              "本结论不认定整条需求已满足。")


# ---------------------------------------------------------------- A. B2 固定模板
def b2_report(case):
    """纯确定性：工具报告 -> 结构化诊断报告。无 LLM、无自由判断。"""
    rep = P.tool_report(case)
    cv = []
    for key in TRACE_KEYS:
        for x in rep[key]:
            if x["verdict"] == "违反":
                cv.append({k: x[k] for k in
                           ("clause", "step", "input_state", "observed", "evidence")})
    mr = rep["check_mr"]
    if mr["verdict"] == "违反":
        m = re.search(r"第(\d+)步", mr["evidence"])
        st = int(m.group(1)) if m else None
        s = {x["step"]: x["out"] for x in rep["trace_source"]}
        t = {x["step"]: x["out"] for x in rep["trace_transformed"]}
        cv.append({"clause": "Ro", "step": st,
                   "input_state": "OFF / ON（两条轨迹）",
                   "observed": f"源={s.get(st)}; 变换后={t.get(st)}",
                   "evidence": mr["evidence"]})

    und = []
    for key in TRACE_KEYS:
        for x in rep[key]:
            if x["verdict"] == "不可判定":
                und.append({"clause": x["clause"], "step": x["step"],
                            "missing": x["missing"],
                            "why": "工具判定为不可判定（需求缺信息）"})
    if mr["verdict"] == "不可判定":
        und.append({"clause": "Ro", "step": None, "missing": mr["missing"],
                    "why": "MR 前提或可比较区间不足"})
    for k in rep["coverage"]["not_covered"]:
        und.append({"clause": None, "step": None,
                    "missing": f"覆盖目标 {k} 未出现在已观察轨迹中",
                    "why": "覆盖分析结果（非缺陷声明）"})

    na = []
    for u in und:
        na.append(("补测试：" if u["clause"] is None else "补需求：") + u["missing"])
    if not na:
        na.append("交人工：工具未发现违反或缺口，需人工复核需求充分性")

    return {"confirmed_violations": cv, "undetermined": und,
            "next_actions": na, "scope_note": SCOPE_NOTE,
            "reason": "确定性固定模板，无模型生成内容。"}


# ---------------------------------------------------------------- B. 同一评分器
def score_b2():
    """B2 是确定性的，三轮相同（零抖动）；仍按 3 轮列出以便与 18 次响应对齐。"""
    ev = []
    for c in CASES:
        rep = b2_report(c)
        for rnd in (1, 2, 3):
            ev.append(evaluate({"case": c["id"], "cond": "I2",
                                "round": rnd, "raw": rep}))

    def frac(key, pred=lambda e: True):
        sub = [e for e in ev if pred(e) and not e["parse_error"] and e.get(key) is not None]
        return f"{sum(1 for e in sub if e[key])}/{len(sub)}" if sub else None

    return {
        "响应数": len(ev), "解析成功": sum(1 for e in ev if not e["parse_error"]),
        "错误报缺陷(clean+undetermined)": frac("false_alarm", lambda e: e["label"] in ("clean", "undetermined")),
        "漏检(D1+D2 共6次响应)": frac("miss", lambda e: e["label"] == "defect"),
        "漏检次数(全部18次运行中)": f"{sum(1 for e in ev if e.get('miss'))}/{len(ev)}",
        "无依据结论": frac("unsupported"),
        "指出具体信息缺口(证据不足2例×3轮=6)": frac("gap_mentioned", lambda e: e["label"] == "undetermined"),
        "按协议报告范围与动作": frac("protocol_fields"),
        "使用范围措辞(中性)": frac("scope_phrase_used"),
        "五字段齐全率": round(sum(e["evidence_complete"] for e in ev
                                  if e["evidence_complete"] is not None)
                              / max(1, sum(1 for e in ev if e["evidence_complete"] is not None)), 3),
        "抖动": "0（同一案例三轮输出逐字相同，确定性模板）",
    }


# ---------------------------------------------------------------- C. I2 归因拆解
def attribute_i2():
    rows = json.loads((ROOT / "run_gate22_rows.json").read_text(encoding="utf-8"))
    i2 = [r for r in rows if r["cond"] == "I2"]

    def tool_evidence(cid):
        rep = P.tool_report(CASES_BY_ID[cid])
        out = {}
        for key in TRACE_KEYS:
            for x in rep[key]:
                if x["verdict"] == "违反":
                    out[(str(x["clause"]), str(x["step"]))] = x["evidence"]
        if rep["check_mr"]["verdict"] == "违反":
            out[("Ro", "mr")] = rep["check_mr"]["evidence"]
        return out

    tot = verbatim = rewritten = unmatched = 0
    free_chars = 0
    und_items = act_items = 0
    verbatim_field_rows = 0
    for r in i2:
        te = tool_evidence(r["case"])
        cvs = r["raw"].get("confirmed_violations") or []
        for v in cvs:
            tot += 1
            k = (str(v.get("clause")), str(v.get("step")))
            ref = te.get(k) or (te.get(("Ro", "mr")) if k[0] == "Ro" else None)
            ev = str(v.get("evidence", "")).strip()
            if ref is not None and ev == ref.strip():
                verbatim += 1
            elif ref is not None:
                rewritten += 1
            else:
                unmatched += 1
            # clause/step/input_state/observed 是否可在工具报告中逐字找到
            rep = P.tool_report(CASES_BY_ID[r["case"]])
            pool = [x for key in TRACE_KEYS for x in rep[key]]
            if any(str(x.get("clause")) == str(v.get("clause"))
                   and str(x.get("step")) == str(v.get("step"))
                   and str(x.get("observed")) == str(v.get("observed"))
                   and str(x.get("input_state")) == str(v.get("input_state"))
                   for x in pool):
                verbatim_field_rows += 1
        und_items += len(r["raw"].get("undetermined") or [])
        act_items += len(r["raw"].get("next_actions") or [])
        free_chars += len(str(r["raw"].get("reason", "")))
        for u in (r["raw"].get("undetermined") or []):
            free_chars += len(str(u.get("why", "")))

    return {
        "I2_确认违反条目总数": tot,
        "evidence_与工具逐字一致": verbatim,
        "evidence_工具点但被改写": rewritten,
        "evidence_在工具报告中找不到对应点": unmatched,
        "clause_step_input_state_observed_四字段可在工具逐点核对中逐字找到": verbatim_field_rows,
        "I2_无法判断条目数": und_items,
        "I2_下一步动作条目数": act_items,
        "I2_自由文本字符数(reason+why)": free_chars,
        "解读": ("确认违反的内容全部来自工具报告；LLM 未新增任何违反点。"
                 "LLM 的贡献只可能是字段组织、缺口措辞与自由文本，"
                 "要判断这部分价值需要「报告效用」类评价，现有指标不包含。"),
    }


# ---------------------------------------------------------------- D. 输入对等性
def observation_ledger():
    out = []
    for c in CASES:
        rep = P.tool_report(c)
        n_orig = len(rep["trace_source"]) + len(rep["trace_transformed"])
        n_probe = len(rep["fixed_probe"]["from_OFF"]) + len(rep["fixed_probe"]["from_ON"])
        n_judge = sum(1 for key in TRACE_KEYS for x in rep[key]
                      if x["verdict"] in ("违反", "不可判定"))
        out.append({"case": c["id"], "label": c["truth"]["label"],
                    "I1_可见观察步数": n_orig,
                    "I2_额外可见观察步数(固定探针)": n_probe,
                    "I2_额外工具判定条数": n_judge + 1,
                    "I2_额外非观察信息": ["逐点判定 verdict", "MR 判定", "覆盖分析",
                                    "固定探针及其逐点判定"]})
    return out


def mr_vs_clause():
    """离线核对：MR 关系检查与单轨迹条款检查分别贡献了什么（对应路线第 2 步）。"""
    out = []
    for c in CASES:
        rep = P.tool_report(c)
        single_v = sum(1 for k in TRACE_KEYS for x in rep[k] if x["verdict"] == "违反")
        single_u = sum(1 for k in TRACE_KEYS for x in rep[k] if x["verdict"] == "不可判定")
        mr = rep["check_mr"]
        out.append({"case": c["id"], "label": c["truth"]["label"],
                    "单轨迹违反点数": single_v, "单轨迹不可判定点数": single_u,
                    "MR判定": mr["verdict"], "MR条款": mr.get("clause"),
                    "MR单独报违反且单轨迹零违反": single_v == 0 and mr["verdict"] == "违反"})
    n_mr_only = sum(1 for x in out if x["MR单独报违反且单轨迹零违反"])
    return {"逐案例": out,
            "MR单独发现而单轨迹未发现的案例数": n_mr_only,
            "解读": ("本组构造案例中，单轨迹条款检查已给出主要违反点；"
                     "MR 检查在部分案例给出跨轨迹违反或不可判定。"
                     "没有出现『MR 单独发现、单轨迹零违反』的案例，"
                     "因此现有构造案例不支持『MR 带来额外检出收益』这一说法；"
                     "这仍不是泛化结论，只说明当前案例族里两者重叠。")}


def main():
    b2 = score_b2()
    attr = attribute_i2()
    ledger = observation_ledger()
    split = mr_vs_clause()
    result = {
        "question": "按 B0/B1/B2 三层基线框架，现有落盘数据能验证什么 / 不能验证什么",
        "scope": "离线重算；未调用模型；未改动冻结规格/提示/案例/判据；仅构造案例",
        "B2_确定性模板_同评分器": b2,
        "I2_归因拆解": attr,
        "输入对等性清单": ledger,
        "MR检查与单轨迹检查分开统计": split,
        "已有条件与三层基线的对应": {
            "B0_直接提示": "现有 I1 不是对齐版 B0：I1 只拿到两条原始轨迹，未拿到固定探针的原始观察",
            "B1_LLM+相同观察+相同结构化输出": "未跑，必须新增模型调用",
            "B2_确定性检查+固定模板": "本文件离线构造并评分完成（不需模型调用）",
        },
    }
    (ROOT / "ablate_gate22_results.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")

    print("=== B2（确定性模板，同一评分器）===")
    for k, v in b2.items():
        print(f"  {k}: {v}")
    print("\n=== I2 归因拆解 ===")
    for k, v in attr.items():
        print(f"  {k}: {v}")
    print("\n=== 输入对等性（每案例）===")
    for x in ledger:
        print(f"  {x['case']}({x['label']}): I1观察{x['I1_可见观察步数']}步, "
              f"I2额外观察{x['I2_额外可见观察步数(固定探针)']}步, "
              f"额外判定{x['I2_额外工具判定条数']}条")
    print("\n=== MR 与单轨迹检查分开统计 ===")
    for x in split["逐案例"]:
        print(f"  {x['case']}({x['label']}): 单轨迹违反{x['单轨迹违反点数']}点/"
              f"不可判定{x['单轨迹不可判定点数']}点, MR={x['MR判定']}, "
              f"MR单独发现={x['MR单独报违反且单轨迹零违反']}")
    print("  MR单独发现而单轨迹零违反的案例数:", split["MR单独发现而单轨迹未发现的案例数"])


if __name__ == "__main__":
    main()
