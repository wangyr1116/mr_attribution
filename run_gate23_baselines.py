# -*- coding: utf-8 -*-
"""三层基线的两个新对照：B0（对齐观察 + 直接问）与 B1（对齐观察 + 结构化协议、无工具判定）。

目的：把上一轮「额外观察 / 工具判定 / 输出格式」三变量拆开。
  B0  = 冻结的 I1 提示词 + 对齐后的完整原始观察（补齐固定探针的 10 步观察）
  B1  = 与 I2 逐字相同的结构化输出协议 + 同一份对齐观察，但不给工具判定，
        由 LLM 依据需求原文自行逐点核对
  I2  = 已有（对齐观察 + 工具判定 + 结构化协议）
  B2  = 已离线（工具判定 + 固定报告模板，无 LLM）

所有方案的【原始可观察数据】逐字相同：规格 S/S'、候选 MR、初始状态、
两条主轨迹、固定探针序列及其 from_OFF/from_ON 原始输出。
不对齐的只有「工具加工后的判定」，而那正是要分离的变量。

冻结完整性：mr_diag_proto.py / cases_hysteresis.py 一个字未改，
P.FROZEN_HASH 保持不变；B0/B1 提示词单独记录哈希。

不预注册「谁更好」。评分复用 review_gate22.evaluate 同一把尺子。
仅构造案例、开发外验证；不证明创新性、不证明真实收益。
"""
import hashlib
import json
from pathlib import Path

import mr_diag_proto as P
from cases_hysteresis import CASES, SCORING_RULES
from llm_client import LLMClient
from review_gate22 import evaluate
from ablate_gate22 import b2_report

ROOT = Path(__file__).resolve().parent
ROUNDS = 3
CONDS = ("B0", "B1")


# ---------------------------------------------------------------- 对齐观察包
def aligned_context(case):
    """所有方案共享的原始可观察数据；不含任何工具加工判定、不含真值。"""
    rep = P.tool_report(case)
    ctx = {
        "spec": P.SPEC_TEXT_AMBIG if case.get("ambiguous") else P.SPEC_TEXT,
        "candidate_mr": P.MR_TEXT,
        "init_state": {"source": "OFF", "transformed": "ON"},
        "two_traces": {"source": rep["trace_source"],
                       "transformed": rep["trace_transformed"]},
        "fixed_probe": rep["fixed_probe"],     # 探针序列 + 两条原始输出，与 I2 逐字相同
    }
    blob = json.dumps(ctx, ensure_ascii=False)
    forbidden = ("variant", "truth", "visible_clause", "verdict", "expected",
                 "check_source", "check_mr", "coverage", "probe_check")
    assert not any(k in blob for k in forbidden), "观察包混入工具判定或真值"
    return ctx


# ---------------------------------------------------------------- 提示词
# B0：逐字复用冻结的 I1 提示词（与已有 I1 的唯一差别是输入观察是否对齐）
SYS_B0, ASK_B0 = P.SYS_I1, P.ASK_I1

# B1：由冻结的 I2 提示词做最小替换生成；输出字段与全部硬性约束逐字保留，
#      仅把「使用工具报告」改为「依据需求原文自行核对」。
_R1 = ("第3步 工具辅助：使用已给出的工具报告（工具已完成逐点核对、MR 核对、覆盖分析与固定追加测试）。"
       "禁止自行心算期望输出；每条结论必须引用工具报告中的具体步号与观察值。")
_R1N = ("第3步 自行核对：依据需求原文，按规格逐步推演每步的期望输出并与观察值核对；"
        "本条件只提供原始观察，没有任何预先核对结果，不要假设有。"
        "每条结论必须引用具体步号、进入状态与观察输出值。")
_R2 = "- 工具报告里 verdict=不可判定 的点，必须进「无法判断」。"
_R2N = "- 依据需求原文判为不可判定、或观察不足以判断的点，必须进「无法判断」。"
_R3 = "请依据上述信息与工具报告，给出诊断结果。"
_R3N = "请依据上述信息，给出诊断结果。"
_R4 = "信息与工具报告如下："
_R4N = "信息如下："

SYS_B1 = P.SYS_I2
ASK_B1 = P.ASK_I2
for _old, _new in ((_R1, _R1N), (_R2, _R2N), (_R3, _R3N), (_R4, _R4N)):
    _src = SYS_B1 if _old in SYS_B1 else (ASK_B1 if _old in ASK_B1 else None)
    assert _src is not None, f"替换目标未找到：{_old[:30]}"
    SYS_B1 = SYS_B1.replace(_old, _new)
    ASK_B1 = ASK_B1.replace(_old, _new)

# 输出协议（键定义 + 五字段 + scope_note 前缀 + next_actions 三选一）必须逐字保留
for _keep in ("confirmed_violations", "undetermined", "next_actions", "scope_note",
              "clause、step、input_state、observed、evidence", "在已观察轨迹中",
              "只能写「在已观察轨迹中未发现违反」"):
    assert _keep in ASK_B1 or _keep in SYS_B1, f"输出协议被破坏：{_keep}"

PROMPT_HASH = hashlib.md5(
    (SYS_B0 + ASK_B0 + SYS_B1 + ASK_B1 + json.dumps(aligned_context(CASES[0]), ensure_ascii=False)
     ).encode("utf-8")).hexdigest()[:12]


# ---------------------------------------------------------------- 调用 + 增量落盘
def call_baselines():
    client = LLMClient()
    rows = []
    print("FROZEN", P.FROZEN_VERSION, P.FROZEN_HASH, "| 提示词哈希", PROMPT_HASH,
          "| rounds", ROUNDS)
    assert P.FROZEN_HASH == "dd89a63000f6", "冻结产物被改动，停止"
    for case in CASES:
        ctx = aligned_context(case)
        for cond in CONDS:
            sysmsg = SYS_B0 if cond == "B0" else SYS_B1
            ask = ASK_B0 if cond == "B0" else ASK_B1
            for rnd in range(1, ROUNDS + 1):
                try:
                    d = client.chat_json(
                        [{"role": "system", "content": sysmsg},
                         {"role": "user", "content": ask + "\n"
                          + json.dumps(ctx, ensure_ascii=False, indent=1)}],
                        max_tokens=3500)
                except Exception as e:
                    d = {"ERR": str(e)}
                rows.append({"case": case["id"], "label": case["truth"]["label"],
                             "visible_clause": case["truth"]["visible_clause"],
                             "cond": cond, "round": rnd, "raw": d})
                (ROOT / "run_gate23_rows.json").write_text(
                    json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
                brief = (str(d.get("conclusion", ""))[:20] if cond == "B0"
                         else f"确认{len(d.get('confirmed_violations') or [])}条")
                print(f"  {case['id']:>2} {cond} r{rnd} {brief}")
    return rows


# ---------------------------------------------------------------- 统一评分（同一把尺子）
def build_total_table(new_rows):
    """把 B0/B1 + 已有 I1/I2 + 离线 B2 放进同一评分器。"""
    old = json.loads((ROOT / "run_gate22_rows.json").read_text(encoding="utf-8"))

    def ev(rows, cond_tag, fmt):
        out = []
        for r in rows:
            pseudo = {"case": r["case"], "round": r["round"],
                      "cond": "I1" if fmt == "simple" else "I2", "raw": r["raw"]}
            e = evaluate(pseudo)
            e["cond"] = cond_tag
            e["format"] = fmt
            out.append(e)
        return out

    all_ev = []
    all_ev += ev([r for r in old if r["cond"] == "I1"], "I1", "simple")
    b0 = [r for r in new_rows if r["cond"] == "B0"]
    b1 = [r for r in new_rows if r["cond"] == "B1"]
    all_ev += ev(b0, "B0", "simple")
    all_ev += ev(b1, "B1", "structured")
    all_ev += ev([r for r in old if r["cond"] == "I2"], "I2", "structured")

    b2_rows = []
    for c in CASES:
        rep = b2_report(c)
        for rnd in (1, 2, 3):
            b2_rows.append({"case": c["id"], "round": rnd, "raw": rep})
    all_ev += ev(b2_rows, "B2", "structured")

    order = ("I1", "B0", "B1", "I2", "B2")

    def frac(cond, key, pred=lambda e: True):
        sub = [e for e in all_ev if e["cond"] == cond and pred(e)
               and not e["parse_error"] and e.get(key) is not None]
        return f"{sum(1 for e in sub if e[key])}/{len(sub)}" if sub else None

    table = {}
    for c in order:
        n = sum(1 for e in all_ev if e["cond"] == c)
        cv = [e for e in all_ev if e["cond"] == c and not e["parse_error"]
              and (e.get("cv_items") or [])]
        single = sum(e["cv_single"] for e in cv)
        matched = sum(e["cv_matched"] for e in cv)
        cross = sum(e["cv_cross"] for e in cv)
        cross_m = sum(e.get("cv_cross_matched", 0) for e in cv)
        table[c] = {
            "响应数": n,
            "解析成功": sum(1 for e in all_ev if e["cond"] == c and not e["parse_error"]),
            "错误报缺陷(clean+undetermined)": frac(c, "false_alarm", lambda e: e["label"] in ("clean", "undetermined")),
            "漏检(D1+D2 共6次响应)": frac(c, "miss", lambda e: e["label"] == "defect"),
            "无依据结论": frac(c, "unsupported"),
            "指出具体信息缺口(证据不足2例×3轮=6)": frac(c, "gap_mentioned", lambda e: e["label"] == "undetermined"),
            "按协议报告范围与动作": frac(c, "protocol_fields"),
            "使用范围措辞(中性)": frac(c, "scope_phrase_used"),
            "五字段齐全率": (round(sum(e["evidence_complete"] for e in all_ev
                                        if e["cond"] == c and e["evidence_complete"] is not None)
                                   / max(1, sum(1 for e in all_ev
                                                if e["cond"] == c and e["evidence_complete"] is not None)), 3)
                             if any(e["evidence_complete"] is not None for e in all_ev if e["cond"] == c) else None),
            "证据内容匹配工具违反点": f"{matched}/{single}" if single else "不适用",
            "跨MR项匹配": f"{cross_m}/{cross}" if cross else "不适用",
        }

    result = {
        "question": "三层基线：分离输出格式 / 工具加工 / LLM 组织三个变量",
        "scope": ("构造案例；开发外验证；非独立第三方评测；不证明创新性、"
                  "不保证优于简单提示、不证明真实任务收益"),
        "frozen": {"version": P.FROZEN_VERSION, "hash": P.FROZEN_HASH,
                   "note": "mr_diag_proto.py / cases_hysteresis.py 未改动，冻结哈希不变"},
        "prompt_hash_b0b1": PROMPT_HASH,
        "aligned_observations": ("规格 S/S'、候选 MR、初始状态、两条主轨迹、"
                                 "固定探针序列及 from_OFF/from_ON 原始输出；不含任何工具加工判定"),
        "conditions": {
            "I1": "已有：仅两条主轨迹 + 简单三字段（不对齐）",
            "B0": "新跑：对齐观察 + 冻结的 I1 提示词（简单三字段）",
            "B1": "新跑：对齐观察 + 与 I2 逐字相同的结构化输出协议，无工具判定，自行逐点核对",
            "I2": "已有：对齐观察 + 工具判定 + 结构化协议",
            "B2": "离线：工具判定 + 固定报告模板（无 LLM）",
        },
        "by_condition": table,
        "variable_separation": {
            "B0_vs_B1": "同观察、同无工具，仅输出协议不同 → 输出格式效应",
            "B1_vs_I2": "同观察、同结构化协议，仅有无工具判定不同 → 工具加工效应",
            "I2_vs_B2": "同工具判定，LLM 组织 vs 固定模板 → 需报告效用人工评价才能判",
        },
        "caveats": [
            "gap_mentioned / protocol_fields 等指标依赖覆盖分析或协议字段；B0/B1 无工具覆盖报告、"
            "B0 无协议，分母与信息源不同，只作描述，不作能力比较。",
            "B1 的『证据内容匹配工具违反点』以工具机械推演为基准，是『自行推演与机械推演一致度』，"
            "不是正确性证明（真值标签只用于误报/漏检）。",
            "六案例重复三轮仍是六个案例；只反映本构造案例族。",
        ],
        "scoring_rules": SCORING_RULES,
    }
    (ROOT / "run_gate23_results.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return result


def main():
    rows = call_baselines()
    res = build_total_table(rows)
    print("\n===== 五条件总表（同一评分器）=====")
    for c, t in res["by_condition"].items():
        print(f"\n[{c}] {res['conditions'][c]}")
        for k, v in t.items():
            print(f"  {k}: {v}")
    print("\n变量分离:")
    for k, v in res["variable_separation"].items():
        print(f"  {k}: {v}")


if __name__ == "__main__":
    main()
