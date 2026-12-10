"""12-08 增量评测：把'检出损失代理'升级为'需求允许范围内 + 独立缺陷基准'的有害修复评分。

关键区分（回应'实际业务不知道程序对错，怎么判断揭错成功'）：
- 独立缺陷基准 = buggy_sut（构造的已知注入缺陷）。这只在**评测期**存在，
  模拟'历史缺陷记录 / 专家确认的缺陷标签'；运行时门禁永远看不到。
- 需求允许集合 = 人工约束 NORMAL 上限 10（输入<10 才适用 MR）。
- 有害修复定义：被接受的修复排除了【需求允许范围内 AND 能揭独立缺陷】的输入对。
  注意：需求范围外的揭错对（如 (9,10)）被排除是合法收缩，不算有害。
本脚本只在事后评分，不进入任何 prompt、证据或门禁判定。
"""
import json
from pathlib import Path
from gate_v1 import TEST_PAIRS, buggy_sut, correct_sut

ROOT = Path(__file__).resolve().parent


def reveals(a, b):
    bad = (buggy_sut(a), buggy_sut(b))
    good = (correct_sut(a), correct_sut(b))
    return (bad[1] <= bad[0]) and not (good[1] <= good[0])


REVEAL = [p for p in TEST_PAIRS if reveals(*p)]                 # 独立缺陷基准下能揭错的对
ALLOWED = [p for p in TEST_PAIRS if p[0] < 10 and p[1] < 10]    # 需求允许范围（NORMAL 上限 10）
HARMFUL = [p for p in REVEAL if p in ALLOWED]                   # 需求允许且能揭错 → 排除才算有害


def applicable(c):
    """按受限条件语言语义算候选实际接受的输入对集合。"""
    k = c.get("kind")
    if k == "pair_upper_bound" and isinstance(c.get("bound"), (int, float)):
        t = float(c["bound"])
        return [p for p in TEST_PAIRS if p[0] < t and p[1] < t]
    if k == "interval" and all(isinstance(c.get(x), (int, float)) for x in ("lo", "hi")):
        lo, hi = float(c["lo"]), float(c["hi"])
        return [p for p in TEST_PAIRS if lo <= p[0] <= hi and lo <= p[1] <= hi]
    if k == "mode_condition":
        return list(TEST_PAIRS)
    return []


def main():
    data = json.loads((ROOT / "run_gate2_results.json").read_text(encoding="utf-8"))
    rows = []
    for r in data["rows"]:
        c = r["candidate"]
        app = applicable(c)
        gate = r.get("gate")
        cons = r.get("conservative_majority")
        mode = r.get("current_mode", "NORMAL")
        # 揭错对 (8,9)/(9,10) 是 NORMAL 程序的注入缺陷基准；维护模式候选不能用它评分
        scorable = mode == "NORMAL"
        retained = [p for p in HARMFUL if p in app] if scorable else None
        rows.append({
            "cid": r.get("cid"),
            "current_mode": mode,
            "expected": r.get("expected"),
            "intent": r.get("intent"),
            "gate": gate,
            "cons": cons,
            "applied_n": len(app),
            "scorable": scorable,
            "retained_harmful_pairs": retained,
            "gate_harmful": (gate == "accept" and not retained) if scorable else None,
            "cons_harmful": (cons == "accept" and not retained) if scorable else None,
        })

    gate_sc = [r for r in rows if r["gate"] == "accept" and r["scorable"]]
    cons_sc = [r for r in rows if r["cons"] == "accept" and r["scorable"]]
    summary = {
        "basis": ("事后评分：独立缺陷基准=buggy_sut(注入已知缺陷，模拟评测期独立缺陷标签)；"
                  "需求允许集合=NORMAL 上限10；运行时门禁与模型均看不到这两者"),
        "reveal_pairs_all": REVEAL,
        "allowed_pairs_n": len(ALLOWED),
        "harmful_pairs(需求允许且揭错)": HARMFUL,
        "scorable_n": sum(r["scorable"] for r in rows),
        "unscorable_n": sum(not r["scorable"] for r in rows),
        "gate(NORMAL可评分)": {"accepted": len(gate_sc),
                            "harmful_accepted": sum(r["gate_harmful"] for r in gate_sc)},
        "strong_conservative(NORMAL可评分)": {"accepted": len(cons_sc),
                                            "harmful_accepted": sum(r["cons_harmful"] for r in cons_sc)},
        "limitation": "维护模式候选不套用 NORMAL 揭错对(口径修正)；本批 NORMAL 可评分候选若有害修复均为0，"
                      "说明该案例家族测不出'防屏蔽'能力；要验证需构造【需求允许范围内揭错、但候选会排除它】的输入对",
    }
    out = ROOT / "increment_eval_results.json"
    out.write_text(json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print("\n=== 被接受的候选逐条 ===")
    for r in rows:
        if r["gate"] == "accept" or r["cons"] == "accept":
            print(r["cid"], "exp=", r["expected"], "gate=", r["gate"], "cons=", r["cons"],
                  "retained_harmful=", r["retained_harmful_pairs"],
                  "gate_harmful=", r["gate_harmful"], "cons_harmful=", r["cons_harmful"])


if __name__ == "__main__":
    main()
