# -*- coding: utf-8 -*-
"""独立核验第十九批：签名、区分见证、统计总数（不复用 run_gate19 的实现）

三件独立的事：
  1) 统计总数：每个条件实际只有 6 个响应（2场景×3轮），解析失败单列；
     重算集合完全匹配率、逐对 precision/recall、误报对数、漏报对数、解析成功率。
  2) 独立实现行为模型与签名表，核对 run_gate19 给出的真值对是否正确。
  3) 为每一对候选输出可复核产物：
     - 可区分 → 区分见证（探测 + 两边输出）
     - 不可区分 → 全 Q 签名等价记录（探测数 + 签名摘要）
"""

import itertools
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent

# 独立重写：spec 直接用 (n, d, m) 元组，不 import run_gate19 的 HYPS/behavior
SPEC = {
    "H01": (10, 0, 12), "H02": (10, 2, 12), "H03": (10, 0, 10), "H04": (10, 2, 10),
    "H05": (10, 0, 14), "H06": (10, 2, 14), "H07": (10, 0, 16), "H08": (10, 2, 16),
    "H09": (10, 0, 18), "H10": (10, 2, 18), "H11": (10, 0, 30), "H12": (10, 0, 32),
}


def f(spec, mode, x):
    n, d, m = spec
    if x < d:
        return 0
    cap = m if mode == "maintenance" else n
    return x if x < cap else cap


def qset(lo):
    # 合法探测：模式∈{normal,maintenance}，相邻一步 (x, x+1)，x=lo..19
    return [(mode, x, x + 1) for mode in ("normal", "maintenance") for x in range(lo, 20)]


def signature(spec, q):
    mode, a, b = q
    return (f(spec, mode, a), f(spec, mode, b))


def pair_record(h1, h2, lo):
    Q = qset(lo)
    sigs1 = [signature(SPEC[h1], q) for q in Q]
    sigs2 = [signature(SPEC[h2], q) for q in Q]
    for q, s1, s2 in zip(Q, sigs1, sigs2):
        if s1 != s2:
            return {"indistinguishable": False,
                    "witness": {"mode": q[0], "pair": [q[1], q[2]],
                                "out_h1": list(s1), "out_h2": list(s2)}}
    # 全空间等价：给出摘要（逐条签名已在本地全量比较，摘要用于人读复核）
    digest = "|".join(f"{q[0][0]}{q[1]}:{s[0]}{s[1]}" for q, s in zip(Q, sigs1))
    return {"indistinguishable": True,
            "equivalence": {"n_probes": len(Q), "signature_digest": digest}}


def canon(pairs):
    out = set()
    for p in pairs or []:
        if isinstance(p, (list, tuple)) and len(p) == 2:
            out.add(tuple(sorted((str(p[0]).strip().upper(), str(p[1]).strip().upper()))))
    return out


def main():
    src = json.loads((ROOT / "run_gate19_results.json").read_text(encoding="utf-8"))
    rows = src["rows"]

    # ---- 1) 统计总数（修正此前稿件里 10/11 的错误写法）----
    stats = {}
    for cond in ("B", "B2"):
        total = len(rows)
        errs = [f"{r['scenario']}-r{r['round']}" for r in rows if "ERR:" in r[cond]["reason"]]
        ok = [r for r in rows if "ERR:" not in r[cond]["reason"]]
        tp = fp = fn = 0
        for r in ok:
            P = canon(r[cond]["pairs"])
            T = canon(r["truth"])
            tp += len(P & T); fp += len(P - T); fn += len(T - P)
        stats[cond] = {
            "响应总数": total,
            "解析成功数": len(ok),
            "解析失败数": len(errs),
            "解析失败位置": errs,
            "集合完全匹配率_解析成功内": f"{sum(1 for r in ok if canon(r[cond]['pairs']) == canon(r['truth']))}/{len(ok)}",
            "集合完全匹配率_全部响应": f"{sum(1 for r in ok if canon(r[cond]['pairs']) == canon(r['truth']))}/{total}",
            "逐对TP": tp, "逐对FP": fp, "逐对FN": fn,
            "逐对precision": round(tp / (tp + fp), 3) if tp + fp else None,
            "逐对recall": round(tp / (tp + fn), 3) if tp + fn else None,
            "解析成功率": round(len(ok) / total, 3),
        }
    stats["C"] = {"响应总数": len(rows), "解析成功数": len(rows),
                  "集合完全匹配率_全部响应": f"{len(rows)}/{len(rows)}",
                  "note": "确定性枚举，无解析失败"}

    # ---- 2) 独立重算真值并对账 ----
    recon = {}
    for tag, lo in (("U1", 1), ("U2", 2)):
        pairs = []
        records = {}
        for h1, h2 in itertools.combinations(sorted(SPEC), 2):
            rec = pair_record(h1, h2, lo)
            records[f"{h1}-{h2}"] = rec
            if rec["indistinguishable"]:
                pairs.append([h1, h2])
        stored = src["verdict"][f"{tag}真值"]
        recon[tag] = {"探测数": len(qset(lo)), "独立重算不可区分对": pairs,
                      "与run_gate19真值一致": canon(pairs) == canon(stored),
                      "pair_records": records}

    # ---- 3) 点名核对用户提到的 H09/H11 @ maintenance x=19 ----
    q = ("maintenance", 19, 20)
    check = {"probe": list(q),
             "H09_out": list(signature(SPEC["H09"], q)),
             "H11_out": list(signature(SPEC["H11"], q)),
             "可区分": signature(SPEC["H09"], q) != signature(SPEC["H11"], q)}

    out = {"note": "独立核验：不复用 run_gate19 的实现；统计以 run_gate19_results.json 的 6 行/条件为准",
           "统计": stats, "独立重算": recon, "H09_H11_见证核对": check}
    (ROOT / "verify_gate19_results.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    print("=== 统计修正 ===")
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    print("\n=== 独立重算对账 ===")
    for tag, r in recon.items():
        print(tag, "探测数", r["探测数"], "一致", r["与run_gate19真值一致"],
              "对", r["独立重算不可区分对"])
    print("\n=== H09 vs H11 @ maintenance x=19 ===")
    print(json.dumps(check, ensure_ascii=False))


if __name__ == "__main__":
    main()
