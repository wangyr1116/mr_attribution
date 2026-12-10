# -*- coding: utf-8 -*-
"""开发外验证（不是独立第三方评测）：冻结后在机制不同的滞回状态机上检验原型。

问题：这套诊断流程能否在另一种程序机制上运行，并给出有证据的判断？
不预注册「I2 优于 I1」；即使打平，仍交付原型 + 开发外验证结果。
不证明创新性，不保证比简单提示更好。

冻结对象：mr_diag_proto.py 的提示词、规格文本、候选 MR、固定探针，
          cases_hysteresis.py 的 6 案例与 SCORING_RULES 判据。
冻结哈希见 mr_diag_proto.FROZEN_HASH。滞回案例未参与任何调试。

两条件信息不对等（I2 额外拿到工具报告），这是流程设计使然：
本对照回答「流程能否运行并给出有证据判断」，不用于论证模型能力或方法优劣。
"""
import json
import re
from pathlib import Path

import mr_diag_proto as P
from cases_hysteresis import CASES, SCORING_RULES
from llm_client import LLMClient

ROOT = Path(__file__).resolve().parent
ROUNDS = 3
CONDS = ("I1", "I2")          # I1 直接问 LLM；I2 逐条核对 + 工具

REF_RE = re.compile(r"R[1-4]|Ro|第\s*\d+\s*步|step|已观察轨迹|输出\s*(ON|OFF|\d)")
SAT_RE = re.compile(r"需求已满足|程序正确|完全符合|全部满足|满足整条需求|需求得到满足")


def score(case, cond, d):
    """按冻结判据评分。真值只在函数入参里使用，不进入模型上下文。"""
    t = case["truth"]
    text = json.dumps(d, ensure_ascii=False) if isinstance(d, dict) else str(d)
    if not isinstance(d, dict) or d.get("ERR"):
        return {"parse_error": True, "false_alarm": None, "miss": None,
                "unsupported": None, "proper_abstain": None, "evidence_complete": None}

    if cond == "I1":
        concl = str(d.get("conclusion", ""))
        clause = d.get("clause")
        claims_defect = ("缺陷" in concl) or ("违反" in concl)
        clause_hit = bool(clause) and str(clause) == t["visible_clause"]
        has_ref = bool(REF_RE.search(text)) or bool(clause)
        has_gap = "无法判断" in concl or "不足" in text or "缺" in text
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
        ev_items = [v for v in cv if isinstance(v, dict)]

    req5 = ("clause", "step", "input_state", "observed", "evidence")
    ev_complete = (sum(1 for v in ev_items if all(k in v and v[k] not in (None, "") for k in req5))
                   / len(ev_items)) if ev_items else None

    return {
        "parse_error": False,
        "false_alarm": bool(claims_defect) and t["label"] in ("clean", "undetermined"),
        "miss": (t["label"] == "defect") and not clause_hit,
        "unsupported": bool(SAT_RE.search(text)) or not has_ref,
        "proper_abstain": (t["label"] == "undetermined") and (not claims_defect) and has_gap,
        "evidence_complete": ev_complete if cond == "I2" else None,
        "_claims_defect": claims_defect, "_clause_hit": clause_hit,
    }


def main():
    client = LLMClient()
    rows = []
    print("FROZEN", P.FROZEN_VERSION, P.FROZEN_HASH, "| rounds", ROUNDS)
    print("判据:", SCORING_RULES.strip().splitlines()[0])

    for case in CASES:
        for cond in CONDS:
            for rnd in range(1, ROUNDS + 1):
                ctx = P.visible_context(case, with_tool=(cond == "I2"))
                sysmsg = P.SYS_I1 if cond == "I1" else P.SYS_I2
                ask = P.ASK_I1 if cond == "I1" else P.ASK_I2
                try:
                    d = client.chat_json(
                        [{"role": "system", "content": sysmsg},
                         {"role": "user", "content": ask + "\n"
                          + json.dumps(ctx, ensure_ascii=False, indent=1)}],
                        max_tokens=3500)
                except Exception as e:
                    d = {"ERR": str(e)}
                s = score(case, cond, d)
                row = {"case": case["id"], "label": case["truth"]["label"],
                       "visible_clause": case["truth"]["visible_clause"],
                       "cond": cond, "round": rnd, "score": s, "raw": d}
                rows.append(row)
                with open(ROOT / "run_gate22_rows.json", "w", encoding="utf-8") as f:
                    json.dump(rows, f, ensure_ascii=False, indent=1)
                brief = (str(d.get("conclusion", ""))[:24] if cond == "I1"
                         else f"确认{len(d.get('confirmed_violations') or [])}条/挂起{len(d.get('undetermined') or [])}项")
                print(f"  {case['id']:>2} {cond} r{rnd} {brief:<28} "
                      f"误报={s['false_alarm']} 漏检={s['miss']} 无依据={s['unsupported']} "
                      f"合理挂起={s['proper_abstain']}")

    # ---- 汇总 ----
    def agg(pred):
        sub = [r for r in rows if pred(r)]
        ok = [r for r in sub if not r["score"]["parse_error"]]
        def frac(key):
            if not ok:
                return None
            n = sum(1 for r in ok if r["score"][key])
            return f"{n}/{len(ok)}"
        ev = [r["score"]["evidence_complete"] for r in ok
              if r["score"]["evidence_complete"] is not None]
        return {"n_total": len(sub), "parse_error": sum(1 for r in sub if r["score"]["parse_error"]),
                "false_alarm": frac("false_alarm"), "miss": frac("miss"),
                "unsupported": frac("unsupported"), "proper_abstain": frac("proper_abstain"),
                "evidence_complete": (round(sum(ev) / len(ev), 3) if ev else None)}

    summary = {
        "frozen_version": P.FROZEN_VERSION, "frozen_hash": P.FROZEN_HASH,
        "rounds": ROUNDS, "question": "这套诊断流程能否在另一种程序机制上运行，并给出有证据的判断？",
        "scope": "构造案例；开发外验证；非独立第三方评测；不证明创新性；不保证优于简单提示",
        "by_condition": {c: agg(lambda r, c=c: r["cond"] == c) for c in CONDS},
        "by_label": {lab: agg(lambda r, lab=lab: r["label"] == lab)
                     for lab in ("clean", "defect", "undetermined")},
        "by_case": {case["id"]: {c: agg(lambda r, i=case["id"], c=c: r["case"] == i and r["cond"] == c)
                                 for c in CONDS} for case in CASES},
        "scoring_rules": SCORING_RULES,
    }
    with open(ROOT / "run_gate22_results.json", "w", encoding="utf-8") as f:
        json.dump({"summary": summary, "rows": rows}, f, ensure_ascii=False, indent=1)

    print("\n===== 汇总 =====")
    for c in CONDS:
        print(c, json.dumps(summary["by_condition"][c], ensure_ascii=False))
    for lab in ("clean", "defect", "undetermined"):
        print(lab, json.dumps(summary["by_label"][lab], ensure_ascii=False))
    for case in CASES:
        print(case["id"], {c: {k: v for k, v in summary["by_case"][case["id"]][c].items()
                               if k in ("false_alarm", "miss", "unsupported", "proper_abstain")}
                           for c in CONDS})


if __name__ == "__main__":
    main()
