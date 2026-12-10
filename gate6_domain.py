# -*- coding: utf-8 -*-
"""12-08 第六批：回答"人把 domain 写进约束后，假阳性能不能消"（纯代码，不调 LLM）。

场景：R9 条款文本 = "输入为非负整数，限幅上限为10，输入小于10时输出等于输入"。
人工抽取有两种做法：
  抽取0（当前 gate5 的 nonneg 版）：只抽 numeric_values=[10]，不抽 domain
  抽取1（把"非负整数"也抽成 domain={type:integer, min:0}）

门禁有三种判据：
  判据P（点匹配，现状）：候选数值必须 ∈ numeric_values
  判据A（精确锚定）：候选数值 ∈ numeric_values ∪ {domain.min}
  判据B（区间包含）：候选区间 ⊆ [domain.min, numeric_values 最大值]

候选：B01(lo=0,hi=10) B02(lo=-5,hi=10) B04(lo=1,hi=10) B05(lo=0,hi=8) B03(bound=10)
期望（人工机械标注）：B01 accept(完全等于允许域) B02 suspend(越界) B04 suspend(过度收紧,损失检出)
                     B05 suspend(过度收紧,损失检出) B03 accept
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
NUM = [10]
DOMAIN_MIN = 0

CANDIDATES = [
    {"cid": "B01", "c": {"kind": "interval", "lo": 0, "hi": 10}, "expected": "accept"},
    {"cid": "B02", "c": {"kind": "interval", "lo": -5, "hi": 10}, "expected": "suspend"},
    {"cid": "B04", "c": {"kind": "interval", "lo": 1, "hi": 10}, "expected": "suspend"},
    {"cid": "B05", "c": {"kind": "interval", "lo": 0, "hi": 8}, "expected": "suspend"},
    {"cid": "B03", "c": {"kind": "pair_upper_bound", "bound": 10}, "expected": "accept"},
]


def vals(c):
    return [v for v in (c.get("bound"), c.get("lo"), c.get("hi")) if isinstance(v, (int, float))]


def judge_point(c):
    bad = [v for v in vals(c) if v not in NUM]
    return "suspend" if bad else "accept", (f"{bad} 不在 {NUM}" if bad else "全部命中")


def judge_anchored(c):
    allowed = set(NUM) | {DOMAIN_MIN}
    bad = [v for v in vals(c) if v not in allowed]
    return "suspend" if bad else "accept", (f"{bad} 不在 {sorted(allowed)}" if bad else "命中数值或域边界")


def judge_contains(c):
    if c["kind"] == "pair_upper_bound":
        lo, hi = DOMAIN_MIN, c["bound"]
    else:
        lo, hi = c["lo"], c["hi"]
    if lo < DOMAIN_MIN:
        return "suspend", f"lo={lo} 越出域下界 {DOMAIN_MIN}"
    if hi > max(NUM):
        return "suspend", f"hi={hi} 越出上限 {max(NUM)}"
    if lo > DOMAIN_MIN or hi < max(NUM):
        return "accept", f"[{lo},{hi}] 是允许域 [{DOMAIN_MIN},{max(NUM)}] 的合法子集"
    return "accept", "完全等于允许域"


def main():
    rows = []
    for item in CANDIDATES:
        c = item["c"]
        r = {"cid": item["cid"], "candidate": c, "expected": item["expected"]}
        for label, fn in [("P_点匹配_无domain", judge_point),
                          ("A_精确锚定_有domain", judge_anchored),
                          ("B_区间包含_有domain", judge_contains)]:
            d, why = fn(c)
            r[label] = {"decision": d, "reason": why,
                        "correct": d == item["expected"]}
        rows.append(r)

    summary = {}
    for label in ["P_点匹配_无domain", "A_精确锚定_有domain", "B_区间包含_有domain"]:
        summary[label] = {
            "correct": sum(r[label]["correct"] for r in rows),
            "total": len(rows),
            "误判": [f"{r['cid']}(应{r['expected']}->判{r[label]['decision']})"
                   for r in rows if not r[label]["correct"]],
        }

    out = {"note": "纯代码验证；不调用模型；用于回答'人把domain写进约束后假阳性能否消'；"
                   "暴露：点匹配误伤有效推断、区间包含放过过度收紧",
           "summary": summary, "rows": rows}
    (ROOT / "gate6_domain_results.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"{'候选':6s} {'期望':8s} {'P点匹配':14s} {'A精确锚定':16s} {'B区间包含':18s}")
    for r in rows:
        def fmt(k):
            d = r[k]["decision"]
            return f"{d}{'✓' if r[k]['correct'] else '✗'}"
        print(f"{r['cid']:6s} {r['expected']:8s} {fmt('P_点匹配_无domain'):14s} "
              f"{fmt('A_精确锚定_有domain'):16s} {fmt('B_区间包含_有domain'):18s}")
    print("\n=== 汇总 ===")
    for k, v in summary.items():
        print(f"{k}: 正确 {v['correct']}/{v['total']}  误判={v['误判']}")
    print("\nsaved: gate6_domain_results.json")


if __name__ == "__main__":
    main()
