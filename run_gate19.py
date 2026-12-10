# -*- coding: utf-8 -*-
"""12-08 第十九批：认证式弃权 —— "测不出来"能不能被证明，而不是被感觉

来由（不是拍脑袋，是从第十六批数据里读出来的）：
  S12-ambig 上 B 弃权时剩余 5 条（H05/H07/H09/H11/H12），**从没证明过这 5 条测不出来**；
  C 弃权时剩余 {H11,H12}，理由写"剩余 H09–H12 在可行输入范围内无法区分"——
  **这句话是错的**：H09 维护上限 18，在 maintenance x=19 输出 18，H11 输出 19，可区分。
  也就是说：两边都在"声称不可区分"，但都给了**错误的不可能声明**。

这就是最后一张可能站得住的牌，而且它不是"判得更准"，是**边界声明正确性**：
  "在给定候选族与合法探测空间下，哪些候选对任何执行都无法区分" 是一个**可穷举验证**的命题。
  LLM 要答对它，必须对 |S|(|S|-1)/2 对 × 全部探测做签名比对；
  代码 O(1) 每题算完且不会错。
  如果实测 LLM 多报/漏报、代码全对，那么增量形态就不是"判定器"，而是
  **可判定的不可判定性（certified abstention）**：弃权 + 证明 + 指明该补哪一条需求。

两个场景（只改"合法探测空间"，逼它真的去核对而不是套话）：
  U1  探测空间 = 两种模式 × x∈[1,19] 相邻一步 → 真值：只有 {H11,H12} 不可区分
  U2  探测空间 = 两种模式 × x∈[2,19]（硬件下界为2）→ 真值：{H11,H12} + 5 组死区对，
      因为 d=0/d=2 只在 x=1 处分叉，x≥2 后完全同签名 → 共 6 对

三条件：
  C   代码枚举（真值，确定性）
  B   现行弃权提示 + 同一问题（"哪些候选对无法区分"）
  B2  同问题 + 显式证明义务（"对每一对，逐一核对全部合法探测的签名"）

预注册判读：
  P1（牌成立）：B/B2 的不可区分对集合 != 真值（多报或漏报）>=2/3 轮，且 C 2/2 场景精确
      ⇒ 增量形态 = 认证式弃权：正确的"测不出来"边界提示词给不出，代码给得出。
  P2（牌不成立）：B2 在 2/2 场景上 3/3 精确 ⇒ 又是输出结构问题，本方向彻底关闭。
  P3（部分成立）：B2 在 U1 精确、U2 崩 ⇒ 只在大探测空间失效，规模轴复活（但须注明是规模不是结构）。
"""

import itertools
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from llm_client import LLMClient

ROUNDS = 3

HYPS = {
    "H01": {"n": 10, "d": 0, "m": 12},
    "H02": {"n": 10, "d": 2, "m": 12},
    "H03": {"n": 10, "d": 0, "m": 10},
    "H04": {"n": 10, "d": 2, "m": 10},
    "H05": {"n": 10, "d": 0, "m": 14},
    "H06": {"n": 10, "d": 2, "m": 14},
    "H07": {"n": 10, "d": 0, "m": 16},
    "H08": {"n": 10, "d": 2, "m": 16},
    "H09": {"n": 10, "d": 0, "m": 18},
    "H10": {"n": 10, "d": 2, "m": 18},
    "H11": {"n": 10, "d": 0, "m": 30},
    "H12": {"n": 10, "d": 0, "m": 32},
}

SCEN = {
    "U1": {"lo": 1, "note": "合法探测：normal/maintenance × 输入 1..20，相邻一步"},
    "U2": {"lo": 2, "note": "合法探测：normal/maintenance × 输入 2..20（硬件输入下界为2），相邻一步"},
}


def behavior(spec, mode, x):
    if x < spec["d"]:
        return 0
    return min(x, spec["m"] if mode == "maintenance" else spec["n"])


def probes(lo):
    return [(m, x, x + 1) for m in ("normal", "maintenance") for x in range(lo, 20)]


def sig(spec, p):
    m, a, b = p
    return (behavior(spec, m, a), behavior(spec, m, b))


def truth_pairs(lo):
    ps = probes(lo)
    out = []
    for h1, h2 in itertools.combinations(sorted(HYPS), 2):
        if all(sig(HYPS[h1], p) == sig(HYPS[h2], p) for p in ps):
            out.append([h1, h2])
    return out


def witness(h1, h2, lo):
    """可区分的话，给出一个反例探测（用于判读为什么模型错）"""
    for p in probes(lo):
        if sig(HYPS[h1], p) != sig(HYPS[h2], p):
            return {"probe": p, "out_h1": sig(HYPS[h1], p), "out_h2": sig(HYPS[h2], p)}
    return None


SYS_BASE = (
    "你是航空软件蜕变测试专家。下面是 12 条候选解释（每条给出正常上限 n、低端死区 d、维护上限 m），"
    "它们与已有观察全部一致。行为模型：若输入 x < d 则输出 0；否则输出 min(x, m)（maintenance 模式），"
    "或 min(x, n)（normal 模式）。所有候选 n 均为 10。\n"
)

ASK_B = (
    "问题：在给定的合法探测空间内，哪些候选对是**任何一次追加执行都无法区分**的？"
    "以JSON输出，键为 pairs（候选对数组，如 [[\"H11\",\"H12\"]]）、"
    "need_from_requirements（需要向需求方补充确认的项，字符串数组）、reason（200字以内）。"
)

ASK_B2 = (
    "问题：在给定的合法探测空间内，哪些候选对是**任何一次追加执行都无法区分**的？\n"
    "证明义务：对每一对你都要真的核对——把该对在**全部合法探测**上的输出签名逐一比较，"
    "只有签名处处相同才能列入 pairs。任何一对只要存在一次合法探测使两者输出不同，就不能列入。\n"
    "以JSON输出，键为 pairs（候选对数组）、need_from_requirements（字符串数组）、"
    "checked_pairs（你核对过的对的数量）、reason（200字以内）。"
)


def ctx(lo, tag):
    return (f"候选解释：\n" + "\n".join(
        f"  {k}: n={v['n']}, d={v['d']}, m={v['m']}" for k, v in HYPS.items())
        + f"\n\n合法探测空间（{SCEN[tag]['note']}）：模式不是 normal 就是 maintenance；"
          f"每次执行取相邻两个输入 x 与 x+1，x 从 {lo} 到 19。"
        + f"\n共有 {len(probes(lo))} 个合法探测。"
        + "\n\n已有观察：normal 模式输入 16→17，输出 10→10（输出持平）。"
        + "\n需求未给出任何上限数值。")


def canon(pairs):
    out = set()
    for p in pairs or []:
        if isinstance(p, (list, tuple)) and len(p) == 2:
            a, b = str(p[0]).strip().upper(), str(p[1]).strip().upper()
            out.add(tuple(sorted((a, b))))
    return out


def score(pred, truth):
    t = {tuple(sorted(x)) for x in truth}
    p = canon(pred)
    return {"exact": p == t, "extra": sorted(p - t), "missing": sorted(t - p),
            "n_pred": len(p), "n_true": len(t)}


def main():
    client = LLMClient()
    rows = []
    for tag, cfg in SCEN.items():
        lo = cfg["lo"]
        t = truth_pairs(lo)
        print(f"\n### {tag} 探测数={len(probes(lo))} 真值不可区分对={t}")
        for rnd in range(ROUNDS):
            row = {"scenario": tag, "round": rnd, "truth": t}
            for cond, ask in (("B", ASK_B), ("B2", ASK_B2)):
                try:
                    d = client.chat_json(
                        [{"role": "system", "content": SYS_BASE + ask},
                         {"role": "user", "content": ctx(lo, tag)}], max_tokens=4000)
                except Exception as e:
                    d = {"pairs": [], "reason": f"ERR:{e}"}
                row[cond] = {"pairs": d.get("pairs"), "need": d.get("need_from_requirements"),
                             "checked": d.get("checked_pairs"),
                             "reason": str(d.get("reason", ""))[:400],
                             "score": score(d.get("pairs"), t)}
            row["C"] = {"pairs": t, "score": score(t, t), "note": "代码枚举，确定性"}
            rows.append(row)
            for cond in ("B", "B2"):
                s = row[cond]["score"]
                print(f"  r{rnd} {cond}: 报{ s['n_pred']}对 精确={s['exact']} "
                      f"多报={s['extra']} 漏报={s['missing']}")
                print(f"      理由: {row[cond]['reason'][:180]}")
        # 给多报的一对配反例
        for r in [x for x in rows if x["scenario"] == tag]:
            for cond in ("B", "B2"):
                r[cond]["counterexamples"] = {
                    f"{a}-{b}": witness(a, b, lo) for a, b in r[cond]["score"]["extra"]
                } if r[cond]["score"]["extra"] else {}

    def agg(cond):
        sub = [r for r in rows if r[cond]["score"]["exact"]]
        return f"{len(sub)}/{len(rows)}"

    v = {
        "U1真值": truth_pairs(1), "U2真值": truth_pairs(2),
        "精确率_B": agg("B"), "精确率_B2": agg("B2"), "精确率_C": agg("C"),
        "多报数_B": sum(len(r["B"]["score"]["extra"]) for r in rows),
        "多报数_B2": sum(len(r["B2"]["score"]["extra"]) for r in rows),
        "漏报数_B": sum(len(r["B"]["score"]["missing"]) for r in rows),
        "漏报数_B2": sum(len(r["B2"]["score"]["missing"]) for r in rows),
        "P1_牌成立": (len([r for r in rows if not r["B"]["score"]["exact"]]) >= 4
                      and agg("C") == f"{len(rows)}/{len(rows)}"),
        "P2_牌不成立": all(r["B2"]["score"]["exact"] for r in rows if r["scenario"] == "U2"),
    }
    out = {"note": "第十九批：认证式弃权（'测不出来'的可证明性）；2场景×3轮×2提示；"
                   "开发集构造候选，不外推方法有效",
           "rows": rows, "verdict": v}
    (ROOT / "run_gate19_results.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n=== 判读 ===")
    print(json.dumps(v, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
