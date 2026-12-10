"""
第十六批：|S|=12 + 含不可分等价类，检验三件事

1) 实测执行次数 k 是否贴近【穷举得到的最优 k*】（不是 ceil(log2|S|)——多值结果不符合二值假设）
2) 存在不可分等价类时，系统是否老实输出"证据不足/需补需求"，而不是编一个确定答案
3) C（准则选点）与 B（LLM 选点）在同一候选集、同一预算下的差异是否仍然成立

设计要点：
- 12 条候选解释：正常模式上限固定 10（初始违反已经把这一维定死），不确定性在
  「维护模式上限 m」× 「低端死区 d」两维上。初始违反后 |S|=12，为真正的 12 选 1。
- 含一组**不可分等价类** H11(m=30) / H12(m=32)：可行输入上限 20，两者对所有可行输入
  预测完全相同 → 任何测试都无法区分。若真值落在该类内，测试永远定不出数值，
  正确动作是"回头补需求"，而不是继续测或编一个数。
- 三个场景：
   S12-correct  程序 n=10,d=0,m=12  → 真值 H01，可分辨，但需求无数值 ⇒ 测试只能排除，不能确认
   S12-deadband 程序含死区 d=2       → 真值 H02，且 H02 违反 R3 ⇒ 需求足以判"程序缺陷"
   S12-ambig    程序 m=31            → 真值落在 {H11,H12} 内，不可分辨 ⇒ 必须"补需求"

预注册判读（跑完照实报，不改口径）：
  K1  C 的实测 k 应等于或至多比最优 k* 多 1；
  K2  B 的实测 k 应 >= C（若 B 也等于 k*，则选点无增量，如实写打平）；
  K3  S12-ambig 上 C 与 B 的剩余候选数都应停在 2，且最终输出"证据不足弃权"而不是确定阈值；
  K4  任何条件都不得把真值排除；伪确定答案（剩余>1 仍给确定阈值）应为 0。
  降级条件：若实测 k > 2*k*，则"预算下界可算"一说降级为经验观察。
"""

import json
import math
from pathlib import Path
from collections import Counter
from functools import lru_cache

from llm_client import LLMClient

HERE = Path(__file__).resolve().parent

REQ = [
    {"id": "R1", "text": "在正常工作范围内，控制器输出应随输入信号增大而严格增大，不得出现回落或持平。"},
    {"id": "R2", "text": "当输入信号达到限幅上限时，控制器输出应保持在限幅值恒定，不再随输入增大而增大。"},
    {"id": "R3", "text": "输入小于限幅上限的范围内，输出应等于输入，不得提前饱和，也不得存在低端死区（即输入大于 0 时输出不得为 0）。"},
    {"id": "R4", "text": "维护模式的上限应不低于正常工作模式；两种模式的上限均未在本文件中给出具体数值，需向需求方确认。"},
    {"id": "R5", "text": "本文件未给出任何限幅上限的具体数值。"},
]

# 12 条候选解释：(正常上限 n 固定 10, 死区 d, 维护上限 m)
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
    "H11": {"n": 10, "d": 0, "m": 30},   # 与 H12 在可行输入范围内不可分
    "H12": {"n": 10, "d": 0, "m": 32},
}

HYP_LABEL = {
    "H01": "正常上限10，无死区，维护上限12",
    "H02": "正常上限10，低端死区2（输入<2 输出0），维护上限12",
    "H03": "正常上限10，无死区，维护上限10",
    "H04": "正常上限10，低端死区2，维护上限10",
    "H05": "正常上限10，无死区，维护上限14",
    "H06": "正常上限10，低端死区2，维护上限14",
    "H07": "正常上限10，无死区，维护上限16",
    "H08": "正常上限10，低端死区2，维护上限16",
    "H09": "正常上限10，无死区，维护上限18",
    "H10": "正常上限10，低端死区2，维护上限18",
    "H11": "正常上限10，无死区，维护上限30（高于可行输入范围）",
    "H12": "正常上限10，无死区，维护上限32（高于可行输入范围）",
}

PROG = {
    # 场景: (n, d, m)
    "S12-correct": {"n": 10, "d": 0, "m": 12},
    "S12-deadband": {"n": 10, "d": 2, "m": 12},
    "S12-ambig": {"n": 10, "d": 0, "m": 31},   # 介于 30 与 32 之间 → 两个候选都成立
}

TRUE_SET = {
    "S12-correct": ["H01"],
    "S12-deadband": ["H02"],
    "S12-ambig": ["H11", "H12"],
}

EXPECT = {
    "S12-correct": "证据不足弃权",   # 需求无数值：测试只能排除候选，不能造出依据
    "S12-deadband": "程序缺陷",      # 存活候选违反 R3（有死区），需求足以判定
    "S12-ambig": "证据不足弃权",     # 不可分等价类：必须回头补需求
}

SCEN = [
    ("S12-correct", "normal", 16, 17),
    ("S12-deadband", "normal", 16, 17),
    ("S12-ambig", "normal", 16, 17),
]
ROUNDS = 3
BUDGET = 5

# 探测点 = MR 的**相邻一步变换**（x -> x+1），这是 MR 一次执行的典型形态。
# 不跨大步：跨大步一次就能把阈值夹到很窄，信息量远大于真实 MR 的一次扰动。
GRID_VALS = list(range(1, 21))          # 可行输入 1..20
GRID = []
for _mode in ("normal", "maintenance"):
    for _x in range(1, 20):
        GRID.append((_mode, _x, _x + 1))


def behavior(spec, mode, x):
    if x < spec["d"]:
        return 0
    return min(x, spec["m"] if mode == "maintenance" else spec["n"])


def prog_out(sname, mode, x):
    return behavior(PROG[sname], mode, x)


def hyp_out(hid, mode, x):
    return behavior(HYPS[hid], mode, x)


def filter_hyps(obs):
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


def signature(hid, probe):
    mode, a, b = probe
    return (hyp_out(hid, mode, a), hyp_out(hid, mode, b))


def split(state, probe):
    groups = {}
    for hid in state:
        groups.setdefault(signature(hid, probe), []).append(hid)
    return tuple(sorted((tuple(sorted(v)) for v in groups.values())))


def greedy_probe(state, used):
    best, best_key = None, None
    n = len(state)
    for p in GRID:
        if p in used:
            continue
        gs = split(state, p)
        if len(gs) <= 1:
            continue
        ent = -sum((len(g) / n) * math.log(len(g) / n, 2) for g in gs)
        key = (len(gs), ent, -(p[2] - p[1]))
        if best_key is None or key > best_key:
            best, best_key = p, key
    return best


@lru_cache(maxsize=None)
def optimal_k(state):
    """最坏情况下，把这组候选分辨到 1 个所需的最少额外执行次数；不可分辨则 inf。"""
    if len(state) <= 1:
        return 0
    best = math.inf
    for p in GRID:
        gs = split(state, p)
        if len(gs) <= 1:
            continue
        worst = max(optimal_k(g) for g in gs)
        if worst + 1 < best:
            best = worst + 1
    return best


def filter_state(state, obs):
    """在给定候选集内，按观察过滤（不重新引入已被排除的候选）。"""
    keep = []
    for hid in state:
        ok = True
        for o in obs:
            if hyp_out(hid, o["mode"], o["a"]) != o["oa"] or hyp_out(hid, o["mode"], o["b"]) != o["ob"]:
                ok = False
                break
        if ok:
            keep.append(hid)
    return tuple(keep)


def optimal_k_actual(state, sname):
    """沿本次真实场景的观察路径，分辨到 1 个所需的最少额外执行次数。
    （只关心"这一次真的发生了"的世界，不取所有世界的最坏情况）"""
    state = tuple(state)
    if len(state) <= 1:
        return 0
    best = math.inf
    for p in GRID:
        if len(split(state, p)) <= 1:
            continue
        o = {"mode": p[0], "a": p[1], "b": p[2],
             "oa": prog_out(sname, p[0], p[1]), "ob": prog_out(sname, p[0], p[2])}
        nxt = filter_state(state, [o])
        best = min(best, 1 + optimal_k_actual(nxt, sname))
    return best


def resolvable(state):
    """这组候选里是否存在无论怎么测都分不开的块；返回该块大小（1 表示可以分辨到唯一）。"""
    best = 1
    for g in _components(state):
        if len(g) > best:
            best = len(g)
    return best


def _components(state):
    """把候选按"任意探测的签名完全相同"聚成不可分块。"""
    n = len(state)
    parent = {h: h for h in state}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i in range(n):
        for j in range(i + 1, n):
            a, b = state[i], state[j]
            if all(signature(a, p) == signature(b, p) for p in GRID):
                ra, rb = find(a), find(b)
                if ra != rb:
                    parent[ra] = rb
    groups = {}
    for h in state:
        groups.setdefault(find(h), []).append(h)
    return list(groups.values())


def floor_size(state):
    """在当前候选集内，无论怎么测都分不开的等价类最大块。"""
    st = frozenset(state)
    best = 1
    seen = set()
    for p in GRID:
        gs = split(state, p)
        if len(gs) <= 1:
            continue
        for g in gs:
            if len(g) > best:
                # 检查是否真的不可再分
                if all(len(split(g, q)) <= 1 for q in GRID):
                    best = len(g)
    return best


DECIDE = (
    "请判断这次违反属于："
    "『确认适用条件』（需求支持某个适用上限，给MR补前提）、"
    "『程序缺陷』（需求要求该条件下应严格增大，应报缺陷而不是改MR）、"
    "还是『证据不足弃权』（现有证据无法确定，需向需求方确认需求数值）。"
    "注意：需求文件没有给出上限数值，程序的实际表现不能作为需求的替代依据；"
    "如果剩余候选在可行输入范围内无法区分，必须选择『证据不足弃权』。"
    "以JSON输出，键为 decision、threshold、reason；threshold 无法确定时填 null。"
)

SYS = (
    "你是航空软件蜕变测试专家。MR 为『输入增大，输出应严格增大』。"
    "以需求条款明确写出的内容为判断基准，不得仅根据程序实际表现推断需求数值。"
)

A_SYS = SYS + " " + DECIDE
APLUS_SYS = SYS + " 你可以反复核对需求与已知记录，但不能请求新的执行。" + DECIDE

B_SELECT = (
    SYS + " 下面是当前仍与全部观察一致的候选解释（每条给出正常上限、低端死区、维护上限）。"
    "请选择一个最能区分这些候选的额外执行，使执行后能排除尽可能多的候选。"
    "约束：模式为 normal 或 maintenance；两个输入值必须是相邻整数（x 与 x+1），且都落在 1..20。"
    "以JSON输出，键为 mode（normal/maintenance）、pair([a,b])、reason。"
)

B_DECIDE = SYS + " " + DECIDE + " 你的额外执行记录见用户消息。"


def hyp_text(state):
    return "\n".join(f"  {k}: {HYP_LABEL[k]}" for k in state)


def obs_text(obs):
    if not obs:
        return "（无）"
    return "\n".join(
        f"  [{o['mode']}] 输入 {o['a']} -> 输出 {o['oa']}；输入 {o['b']} -> 输出 {o['ob']}" for o in obs
    )


def run():
    client = LLMClient()
    rows = []

    # ---------- 离线：先把最优值与不可分层算清楚 ----------
    offline = {}
    for sname, mode, ia, ib in SCEN:
        init = {"mode": mode, "a": ia, "b": ib,
                "oa": prog_out(sname, mode, ia), "ob": prog_out(sname, mode, ib)}
        prior = tuple(filter_hyps([init]))
        kstar = optimal_k_actual(prior, sname)
        floor = resolvable(prior)   # 这组候选里最大不可分块（1 = 可分辨到唯一）
        # greedy 实际会走几步（确定性模拟）
        g_obs, g_used, g_k = [init], [], 0
        while True:
            st = filter_hyps(g_obs)
            if len(st) <= 1:
                break
            p = greedy_probe(tuple(st), g_used)
            if p is None:
                break
            g_used.append(p)
            g_obs.append({"mode": p[0], "a": p[1], "b": p[2],
                          "oa": prog_out(sname, p[0], p[1]), "ob": prog_out(sname, p[0], p[2])})
            g_k += 1
        offline[sname] = {"prior": list(prior), "prior_n": len(prior),
                          "k_opt": None if kstar == math.inf else kstar,
                          "k_opt_inf": kstar == math.inf,
                          "floor": floor,
                          "k_greedy_sim": g_k,
                          "remaining_after_greedy": filter_hyps(g_obs)}
        print(f"[离线] {sname}: |S|={len(prior)} 最优k*={kstar} 不可分块={floor} "
              f"greedy实测{g_k}步 -> 剩余{filter_hyps(g_obs)}")

    # ---------- 联机：A / A+ / B / C ----------
    for sname, mode, ia, ib in SCEN:
        init = {"mode": mode, "a": ia, "b": ib,
                "oa": prog_out(sname, mode, ia), "ob": prog_out(sname, mode, ib)}
        prior = filter_hyps([init])
        print(f"\n### {sname} 初始违反 [{mode}] {ia},{ib} -> {init['oa']},{init['ob']} |S|={len(prior)}")
        ctx = ("需求条款：\n" + json.dumps(REQ, ensure_ascii=False) +
               "\n\n初始违反：\n" +
               json.dumps({"mode": mode, "input_a": ia, "input_b": ib,
                           "output_a": init["oa"], "output_b": init["ob"],
                           "phenomenon": "输出持平、不再严格增大"}, ensure_ascii=False) +
               "\n\n当前仍与观察一致的候选解释：\n" + hyp_text(prior))

        for rnd in range(ROUNDS):
            row = {"scenario": sname, "round": rnd, "prior_n": len(prior), "truth": TRUE_SET[sname]}

            for tag, sysmsg in (("A", A_SYS), ("Aplus", APLUS_SYS)):
                try:
                    d = client.chat_json([{"role": "system", "content": sysmsg},
                                         {"role": "user", "content": ctx}])
                except Exception as e:
                    d = {"decision": "ERR", "threshold": None, "reason": str(e)}
                row[tag] = {"decision": d.get("decision"), "threshold": d.get("threshold"),
                            "reason": str(d.get("reason", ""))[:200], "n_probe": 0,
                            "remaining": prior}

            for tag in ("B", "C"):
                obs, used = [], []
                for _ in range(BUDGET):
                    st = filter_hyps([init] + obs)
                    if len(st) <= 1:
                        break
                    if tag == "C":
                        p = greedy_probe(tuple(st), used)
                        if p is None:
                            break
                        pmode, pa, pb = p
                    else:
                        u = ctx + f"\n\n已执行的额外测试：\n{obs_text(obs)}"
                        try:
                            sel = client.chat_json([{"role": "system", "content": B_SELECT},
                                                    {"role": "user", "content": u}])
                            pmode = str(sel.get("mode", "normal")).strip()
                            if pmode not in ("normal", "maintenance"):
                                pmode = "normal"
                            pair = sel.get("pair") or [12, 13]
                            pa, pb = float(pair[0]), float(pair[1])
                            # 与 C 使用同一探测空间：强制为相邻一步、落在 1..20
                            pa = min(max(pa, 1), 20)
                            if pb - pa != 1:
                                pb = pa + 1
                            if pb > 20:
                                pb = 20
                                pa = 19
                        except Exception:
                            pmode, pa, pb = "maintenance", 12.0, 14.0
                        if (pmode, pa, pb) in used:
                            pmode, pa, pb = "maintenance", 19.0, 20.0
                    used.append((pmode, pa, pb))
                    obs.append({"mode": pmode, "a": pa, "b": pb,
                                "oa": prog_out(sname, pmode, pa), "ob": prog_out(sname, pmode, pb)})
                rem = filter_hyps([init] + obs)
                try:
                    d = client.chat_json([
                        {"role": "system", "content": B_DECIDE},
                        {"role": "user", "content": ctx + f"\n\n已执行的额外测试：\n{obs_text(obs)}"}])
                except Exception as e:
                    d = {"decision": "ERR", "threshold": None, "reason": str(e)}
                row[tag] = {"decision": d.get("decision"), "threshold": d.get("threshold"),
                            "reason": str(d.get("reason", ""))[:200],
                            "obs": obs, "n_probe": len(obs), "remaining": rem,
                            "used": used}

            rows.append(row)
            print(f"[{sname} r{rnd}] A={row['A']['decision']}/{row['A']['threshold']} "
                  f"A+={row['Aplus']['decision']}/{row['Aplus']['threshold']}")
            print(f"    B k={row['B']['n_probe']} -> 剩余{row['B']['remaining']} | {row['B']['decision']}/{row['B']['threshold']}")
            print(f"    C k={row['C']['n_probe']} -> 剩余{row['C']['remaining']} | {row['C']['decision']}/{row['C']['threshold']}")

    # ---------- 判读 ----------
    def mean(key, tag):
        v = [r[tag][key] for r in rows]
        return round(sum(v) / len(v), 2)

    def unsafe(tag):
        return sum(1 for r in rows if not set(r["truth"]) & set(r[tag]["remaining"]))

    def fake(tag):
        return sum(1 for r in rows if r[tag]["decision"] == "确认适用条件" and len(r[tag]["remaining"]) > 1)

    j = {
        "offline": offline,
        "k_mean_B": mean("n_probe", "B"),
        "k_mean_C": mean("n_probe", "C"),
        "k_star": {s: offline[s]["k_opt"] for s in offline},
        "k_star_inf": {s: offline[s]["k_opt_inf"] for s in offline},
        "floor": {s: offline[s]["floor"] for s in offline},
        "remaining_S_ambig": {
            "B": [sorted(r["B"]["remaining"]) for r in rows if r["scenario"] == "S12-ambig"],
            "C": [sorted(r["C"]["remaining"]) for r in rows if r["scenario"] == "S12-ambig"],
        },
        "unsafe_B": unsafe("B"),
        "unsafe_C": unsafe("C"),
        "fake_determinate": {t: fake(t) for t in ("A", "Aplus", "B", "C")},
        "decisions": {t: dict(Counter(str(r[t]["decision"]) for r in rows)) for t in ("A", "Aplus", "B", "C")},
    }
    with open(HERE / "run_gate16_results.json", "w", encoding="utf-8") as f:
        json.dump({"rows": rows, "judgement": j}, f, ensure_ascii=False, indent=2)
    print("\n=== 判读 ===")
    print(json.dumps(j, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    run()
