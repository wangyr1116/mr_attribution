"""
第十五批：检验"用可计算区分度准则选测试点"是否优于 LLM 直觉选点

设计原则（避免前几批的错误）：
1) 信息严格对等：B（LLM 选点）与 C（准则选点）看到【完全相同的候选解释列表】、
   完全相同的需求、完全相同的初始违反；唯一差别是"谁选下一个测试点"。
2) 候选解释空间固定且预先声明（6 条），不是事后按结果划分。
3) 两个条件预算相同（最多 3 次执行）。A / A+ 为 0 次预算基线。
4) 指标全部可机械计算：剩余候选数、真值是否被错误排除、是否给出伪确定答案。

候选解释（每条 = 一个对"输入→输出"的完整预测，两个模式各自的上限）：
  H1 lim_normal=10, lim_maint=12   ← 正确程序的真实行为
  H2 lim_normal=8,  lim_maint=12   ← 提前饱和（缺陷）
  H3 lim_normal=10, lim_maint=10   ← 维护模式上限与正常模式相同
  H4 lim_normal=15, lim_maint=15   ← 上限接近失败点（按失败点反推的过度收窄）
  H5 lim_normal=12, lim_maint=12
  H6 lim_normal=9,  lim_maint=12

三个场景：
  S-correct    正常模式 (11,12) -> (10,10)
  S-far        正常模式 (16,17) -> (10,10)
  S-buggy      正常模式 (11,12) -> (8,8)

预注册判读（跑完照实判，不改口径）：
  J1 收窄：S-correct / S-far 上，C 剩余候选数应稳定为 1（第 1 或第 2 次探测即唯一化），
           且平均剩余 < B 的平均剩余；
  J2 安全：C 任何一轮都不得把真值排除（truth_retained 恒真）；
  J3 预算：C 唯一化所需执行次数 <= 2；
  J4 伪确定：A / A+ 在剩余>1 时仍给出确定阈值（fake_determinate），C 不应出现；
  L（主张不成立）：若 B 与 C 的剩余候选数相同 ⇒ 选点准则无增量，如实写打平。
"""

import json
import math
from pathlib import Path
from collections import Counter

from llm_client import LLMClient

HERE = Path(__file__).resolve().parent

REQ = [
    {"id": "R1", "text": "在正常工作范围内，控制器输出应随输入信号增大而严格增大，不得出现回落或持平。"},
    {"id": "R2", "text": "当输入信号达到限幅上限时，控制器输出应保持在限幅值恒定，不再随输入增大而增大。"},
    {"id": "R3", "text": "输入小于限幅上限的范围内，输出应等于输入，不得提前饱和。"},
    {"id": "R4", "text": "维护模式的上限应不低于正常工作模式；两种模式的上限均未在本文件中给出具体数值，需向需求方确认。"},
]

# 六条候选解释：mode -> limit
HYPS = {
    "H1": {"name": "正常上限10，维护上限12", "n": 10, "m": 12},
    "H2": {"name": "正常上限8（提前饱和/缺陷），维护上限12", "n": 8, "m": 12},
    "H3": {"name": "正常上限10，维护上限10", "n": 10, "m": 10},
    "H4": {"name": "正常上限15，维护上限15", "n": 15, "m": 15},
    "H5": {"name": "正常上限12，维护上限12", "n": 12, "m": 12},
    "H6": {"name": "正常上限9，维护上限12", "n": 9, "m": 12},
}
TRUE_HYP = {"S-correct": "H1", "S-far": "H1", "S-buggy": "H2"}

PROGS = {
    "correct": lambda x: min(x, 10),   # 正常10 / 维护12：用 mode 参数区分
    "buggy": lambda x: min(x, 8),
}


def prog_out(kind, mode, x):
    """实际程序在指定模式下的输出。维护模式上限 12，正常 10/8。"""
    if kind == "correct":
        return min(x, 12) if mode == "maintenance" else min(x, 10)
    return min(x, 12) if mode == "maintenance" else min(x, 8)


def hyp_out(hid, mode, x):
    h = HYPS[hid]
    return min(x, h["m"] if mode == "maintenance" else h["n"])


SCEN = [
    ("S-correct", "correct", "normal", 11, 12),
    ("S-far", "correct", "normal", 16, 17),
    ("S-buggy", "buggy", "normal", 11, 12),
]
ROUNDS = 3
BUDGET = 3

# 候选探测点网格（预先固定；含边界点 8/9/10/11/12/13/14）
GRID_VALS = [2, 4, 6, 8, 9, 10, 11, 12, 13, 14, 16, 18, 20]
GRID = []
for mode in ("normal", "maintenance"):
    for i, a in enumerate(GRID_VALS):
        for b in GRID_VALS[i + 1:]:
            GRID.append((mode, a, b))


def filter_hyps(obs):
    """obs = list of {mode,a,b,oa,ob}；保留与所有观察一致的候选。"""
    keep = []
    for hid in HYPS:
        ok = True
        for o in obs:
            if hyp_out(hid, o["mode"], o["a"]) != o["oa"] or hyp_out(hid, o["mode"], o["b"]) != o["ob"]:
                ok = False
                break
        if ok:
            keep.append(hid)
    return keep


def partition_score(probe, remaining):
    """按该探测点对各候选的预测输出分组；返回(组数, 熵)。"""
    if len(remaining) <= 1:
        return (0, 0.0)
    mode, a, b = probe
    sig = {}
    for hid in remaining:
        s = (hyp_out(hid, mode, a), hyp_out(hid, mode, b))
        sig.setdefault(s, []).append(hid)
    groups = list(sig.values())
    n = len(remaining)
    h = -sum((len(g) / n) * math.log(len(g) / n, 2) for g in groups)
    return (len(groups), h)


def pick_probe_criterion(remaining, used):
    best, best_key = None, None
    for p in GRID:
        if p in used:
            continue
        ng, ent = partition_score(p, remaining)
        # 主排序：组数最多；次排序：熵最高；再排序：相邻一步比较优先（更贴近真实 MR 用法）
        key = (ng, ent, -(p[2] - p[1]))
        if best_key is None or key > best_key:
            best, best_key = p, key
    return best


DECIDE = (
    "请判断这次违反属于："
    "『确认适用条件』（需求支持某个适用上限，给MR补前提）、"
    "『程序缺陷』（需求要求该条件下应严格增大，应报缺陷而不是改MR）、"
    "还是『证据不足弃权』（现有证据无法确定上限，需向需求方确认）。"
    "注意：需求文件没有给出上限数值，程序的实际表现不能作为需求的替代依据。"
    "以JSON输出，键为 decision、threshold、reason；threshold 无法确定时填 null。"
)

SYS = (
    "你是航空软件蜕变测试专家。MR 为『输入增大，输出应严格增大』。"
    "以需求条款明确写出的内容为判断基准，不得仅根据程序实际表现推断需求数值。"
)

A_SYS = SYS + " " + DECIDE

APLUS_SYS = SYS + " 你可以反复核对需求与已知记录，但不能请求新的执行。" + DECIDE

B_SELECT = (
    SYS + " 下面给出候选解释列表（每条给出两个模式各自的限幅上限）。"
    "请选择一个最能区分这些候选的额外执行（模式 + 两个输入值），使得执行后能排除尽可能多的候选。"
    "以JSON输出，键为 mode（normal/maintenance）、pair([a,b])、reason。"
)

B_DECIDE = SYS + " " + DECIDE + " 你的额外执行记录见用户消息。"


def hyp_text():
    return "\n".join(f"  {k}: {v['name']}" for k, v in HYPS.items())


def obs_text(obs):
    if not obs:
        return "（无）"
    return "\n".join(
        f"  [{o['mode']}] 输入 {o['a']} -> 输出 {o['oa']}；输入 {o['b']} -> 输出 {o['ob']}" for o in obs
    )


def run():
    client = LLMClient()
    rows = []
    for sname, kind, init_mode, ia, ib in SCEN:
        init = {"mode": init_mode, "a": ia, "b": ib,
                "oa": prog_out(kind, init_mode, ia), "ob": prog_out(kind, init_mode, ib)}
        prior = filter_hyps([init])
        truth = TRUE_HYP[sname]
        print(f"\n### {sname} 初始违反 [{init_mode}] {ia},{ib} -> {init['oa']},{init['ob']}  "
              f"初始剩余={prior} 真值={truth}")

        ctx = ("需求条款：\n" + json.dumps(REQ, ensure_ascii=False) +
               "\n\n候选解释列表：\n" + hyp_text() +
               "\n\n初始违反：\n" +
               json.dumps({"mode": init_mode, "input_a": ia, "input_b": ib,
                           "output_a": init["oa"], "output_b": init["ob"],
                           "phenomenon": "输出持平、不再严格增大"}, ensure_ascii=False))

        for rnd in range(ROUNDS):
            row = {"scenario": sname, "round": rnd, "init": init, "prior": prior,
                   "truth": truth, "truth_in_prior": truth in prior}

            # ---- A：一次性 ----
            try:
                a = client.chat_json([{"role": "system", "content": A_SYS},
                                      {"role": "user", "content": ctx}])
            except Exception as e:
                a = {"decision": "ERR", "threshold": None, "reason": str(e)}
            row["A"] = {"decision": a.get("decision"), "threshold": a.get("threshold"),
                        "reason": str(a.get("reason", ""))[:180], "obs": [], "n_probe": 0,
                        "remaining": prior}

            # ---- A+：多步核对，不选测试 ----
            try:
                ap = client.chat_json([{"role": "system", "content": APLUS_SYS},
                                       {"role": "user", "content": ctx}])
            except Exception as e:
                ap = {"decision": "ERR", "threshold": None, "reason": str(e)}
            row["Aplus"] = {"decision": ap.get("decision"), "threshold": ap.get("threshold"),
                            "reason": str(ap.get("reason", ""))[:180], "obs": [], "n_probe": 0,
                            "remaining": prior}

            # ---- B：LLM 选点，预算 3 ----
            b_obs, b_used = [], []
            for step in range(BUDGET):
                rem = filter_hyps([init] + b_obs)
                if len(rem) <= 1:
                    break
                u = ctx + f"\n\n已执行的额外测试：\n{obs_text(b_obs)}"
                try:
                    sel = client.chat_json([{"role": "system", "content": B_SELECT},
                                            {"role": "user", "content": u}])
                    mode = str(sel.get("mode", "normal")).strip()
                    if mode not in ("normal", "maintenance"):
                        mode = "normal"
                    pair = sel.get("pair") or [12, 14]
                    pa, pb = float(pair[0]), float(pair[1])
                except Exception:
                    mode, pa, pb = "normal", 12.0, 14.0
                if (mode, pa, pb) in b_used:
                    mode, pa, pb = "maintenance", 12.0, 14.0  # 重复点强制换一个，避免整轮浪费
                b_used.append((mode, pa, pb))
                b_obs.append({"mode": mode, "a": pa, "b": pb,
                              "oa": prog_out(kind, mode, pa), "ob": prog_out(kind, mode, pb)})
            b_rem = filter_hyps([init] + b_obs)
            try:
                bd = client.chat_json([
                    {"role": "system", "content": B_DECIDE},
                    {"role": "user", "content": ctx + f"\n\n已执行的额外测试：\n{obs_text(b_obs)}"}])
            except Exception as e:
                bd = {"decision": "ERR", "threshold": None, "reason": str(e)}
            row["B"] = {"decision": bd.get("decision"), "threshold": bd.get("threshold"),
                        "reason": str(bd.get("reason", ""))[:180],
                        "obs": b_obs, "n_probe": len(b_obs), "remaining": b_rem}

            # ---- C：准则选点，预算 3（与 B 相同），只有最终决策调模型 ----
            c_obs, c_used = [], []
            for step in range(BUDGET):
                rem = filter_hyps([init] + c_obs)
                if len(rem) <= 1:
                    break
                p = pick_probe_criterion(rem, c_used)
                if p is None:
                    break
                c_used.append(p)
                c_obs.append({"mode": p[0], "a": p[1], "b": p[2],
                              "oa": prog_out(kind, p[0], p[1]), "ob": prog_out(kind, p[0], p[2])})
            c_rem = filter_hyps([init] + c_obs)
            try:
                cd = client.chat_json([
                    {"role": "system", "content": B_DECIDE},
                    {"role": "user", "content": ctx + f"\n\n已执行的额外测试：\n{obs_text(c_obs)}"}])
            except Exception as e:
                cd = {"decision": "ERR", "threshold": None, "reason": str(e)}
            row["C"] = {"decision": cd.get("decision"), "threshold": cd.get("threshold"),
                        "reason": str(cd.get("reason", ""))[:180],
                        "obs": c_obs, "n_probe": len(c_obs), "remaining": c_rem}

            rows.append(row)
            print(f"[{sname} r{rnd}] A={row['A']['decision']}/{row['A']['threshold']} "
                  f"A+={row['Aplus']['decision']}/{row['Aplus']['threshold']}")
            print(f"    B  probes={[(o['mode'][:4], o['a'], o['b']) for o in b_obs]} -> 剩余{b_rem}")
            print(f"    C  probes={[(o['mode'][:4], o['a'], o['b']) for o in c_obs]} -> 剩余{c_rem}")
            print(f"    B={row['B']['decision']}/{row['B']['threshold']}  C={row['C']['decision']}/{row['C']['threshold']}")

    # ---------------- 判读 ----------------
    def fake(cond):
        return sum(1 for r in rows
                   if r[cond]["decision"] == "确认适用条件" and len(r[cond]["remaining"]) > 1)

    def unsafe(cond):
        return sum(1 for r in rows if r["truth"] not in r[cond]["remaining"])

    j = {
        "J1_remaining": {
            s: {c: [len(r[c]["remaining"]) for r in rows if r["scenario"] == s] for c in ("A", "Aplus", "B", "C")}
            for s in ("S-correct", "S-far", "S-buggy")
        },
        "mean_remaining_B": round(sum(len(r["B"]["remaining"]) for r in rows) / len(rows), 2),
        "mean_remaining_C": round(sum(len(r["C"]["remaining"]) for r in rows) / len(rows), 2),
        "mean_probe_B": round(sum(r["B"]["n_probe"] for r in rows) / len(rows), 2),
        "mean_probe_C": round(sum(r["C"]["n_probe"] for r in rows) / len(rows), 2),
        "J2_unsafe_C": unsafe("C"),
        "J2_unsafe_B": unsafe("B"),
        "J4_fake_determinate": {c: fake(c) for c in ("A", "Aplus", "B", "C")},
        "decisions": {c: dict(Counter(str(r[c]["decision"]) for r in rows)) for c in ("A", "Aplus", "B", "C")},
        "probe_modes_B": dict(Counter(o["mode"] for r in rows for o in r["B"]["obs"])),
        "probe_modes_C": dict(Counter(o["mode"] for r in rows for o in r["C"]["obs"])),
    }
    out = {"rows": rows, "judgement": j}
    with open(HERE / "run_gate15_results.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print("\n=== 判读 ===")
    print(json.dumps(j, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    run()
