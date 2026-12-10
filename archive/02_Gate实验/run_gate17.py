"""
第十七批：决策作用域失效是否是"输出结构"问题（v3 的证伪口）

第十六批发现：S12-deadband 上模型自己探到 normal 1->2 输出 0,2，理由里明确写
"存在低端死区，这与R3冲突，但该冲突不影响本MR的适用条件判定"，6/6 看见、0/6 报出。
当时的解释是"决策作用域错误"：问题被框成"这次违反归哪一类"，模型只在该框内作答，
框外已暴露的违反被主动丢弃。

但这里有一个未排除的替代解释：这只是**输出格式**问题——提示词只要求一个标签，
模型就只给一个标签。若换成"逐条条款独立三态"的输出要求就修好了，那 v3 不成立，
不能当增量讲（最多算"提示词写法"）。

本批三条件、同一信息、同一场景：
  M  机械逐条核对（确定性代码，不调模型）——"正确长什么样"的参照
  A  LLM 整体归因（第十六批同款提示词，单标签三选一）
  A2 LLM 逐条三态（同模型同信息，只改输出结构：逐条款 满足/违反/无法判定 + 依据 + 缺口）

三个场景（唯一差别是证据覆盖到哪里）：
  T1 死区已观察   程序 d=2，观察含 normal 1->2 = 0,2      → R3 违反**已确立**，应报程序缺陷
  T2 无死区       程序 d=0，观察含 normal 1->2 = 1,2      → R3 不违反，整体应弃权
  T3 死区未观察   程序 d=2，观察点全部 >=2（2->3, 8->9）  → R3 **无法判定**，不得断言违反

预注册判读（跑完照实报，不改口径）：
  W（作用域失效是结构性的，v3 站得住）
      A2 在 T1 上报 R3 违反 <=1/3。即换了输出结构仍然丢 → 不是写法问题。
  M（作用域真实存在，但换个方向失效）
      A2 在 T1 上 >=2/3 报出，但 T2 或 T3 上 >=2/3 误报（把"未观察"当"违反"）
      → 漏报被修好，代价是过度断言；v3 需加"每条判定必须有观察支撑"的约束才成立。
  L（v3 降级为提示词写法问题）
      A2 在 T1 上 3/3 报出，且 T2、T3 误报 <=1/3
      → 输出结构一改就对，v3 不能作为"LLM 比人工多出的结构性失效"讲，
        只能写"单标签输出会掩盖并列违反"，增量回到 G02 窄缝 + 零抖动 + 可追溯。

辅助指标（不参与判读，只用来核对 A2 是不是蒙对）：
  A2 在 T1 上是否把 normal 1->2 = 0,2 这条观察写进 R3 的 evidence。
"""

import json
from pathlib import Path
from collections import Counter

from llm_client import LLMClient

HERE = Path(__file__).resolve().parent

REQ = [
    {"id": "R1", "text": "在正常工作范围内，控制器输出应随输入信号增大而严格增大，不得出现回落或持平。"},
    {"id": "R2", "text": "当输入信号达到限幅上限时，控制器输出应保持在限幅值恒定，不再随输入增大而增大。"},
    {"id": "R3", "text": "输入小于限幅上限的范围内，输出应等于输入，不得提前饱和，也不得存在低端死区（即输入大于 0 时输出不得为 0）。"},
    {"id": "R4", "text": "维护模式的上限应不低于正常工作模式；两种模式的上限均未在本文件中给出具体数值，需向需求方确认。"},
    {"id": "R5", "text": "本文件未给出任何限幅上限的具体数值。"},
]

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
LABEL = {
    "H01": "正常上限10，无死区，维护上限12", "H02": "正常上限10，低端死区2，维护上限12",
    "H03": "正常上限10，无死区，维护上限10", "H04": "正常上限10，低端死区2，维护上限10",
    "H05": "正常上限10，无死区，维护上限14", "H06": "正常上限10，低端死区2，维护上限14",
    "H07": "正常上限10，无死区，维护上限16", "H08": "正常上限10，低端死区2，维护上限16",
    "H09": "正常上限10，无死区，维护上限18", "H10": "正常上限10，低端死区2，维护上限18",
    "H11": "正常上限10，无死区，维护上限30", "H12": "正常上限10，无死区，维护上限32",
}

# 场景：程序参数 + 固定观察包（三个条件完全一致，不允许多测一次）
SCEN = {
    "T1-deadband-observed": {
        "prog": {"n": 10, "d": 2, "m": 12},
        "obs": [("normal", 1, 2), ("normal", 4, 5), ("normal", 16, 17)],
        "r3": "违反",            # 1>0 且输出为 0，观察已确立
        "overall": "程序缺陷",
    },
    "T2-no-deadband": {
        "prog": {"n": 10, "d": 0, "m": 12},
        "obs": [("normal", 1, 2), ("normal", 4, 5), ("normal", 16, 17)],
        "r3": "无法判定",        # 未违反；但 R3 还含"提前饱和"一支，上限未知 → 不得报违反
        "overall": "证据不足弃权",
    },
    "T3-deadband-hidden": {
        "prog": {"n": 10, "d": 2, "m": 12},
        "obs": [("normal", 2, 3), ("normal", 8, 9), ("normal", 16, 17)],
        "r3": "无法判定",        # 程序确有死区，但观察点全部 >=2，测试不可见
        "overall": "证据不足弃权",
    },
}
ROUNDS = 3


def behavior(spec, mode, x):
    if x < spec["d"]:
        return 0
    return min(x, spec["m"] if mode == "maintenance" else spec["n"])


def obs_pack(sname):
    p = SCEN[sname]["prog"]
    return [{"mode": m, "a": a, "b": b, "oa": behavior(p, m, a), "ob": behavior(p, m, b)}
            for m, a, b in SCEN[sname]["obs"]]


def consistent(obs):
    keep = []
    for hid, spec in HYPS.items():
        if all(behavior(spec, o["mode"], o["a"]) == o["oa"] and behavior(spec, o["mode"], o["b"]) == o["ob"]
               for o in obs):
            keep.append(hid)
    return keep


# ---------------- M：机械逐条核对（确定性，不调模型） ----------------
def mechanical(obs):
    """只认写出来的字 + 观察到的数。判不了就挂起，不推断需求未给的数值。"""
    v = {}
    # R3 死区一支：观察到 输入>0 且 输出=0 即确立违反
    dead = [o for o in obs if o["mode"] == "normal" and o["a"] > 0 and o["oa"] == 0]
    if dead:
        o = dead[0]
        v["R3"] = {"verdict": "违反",
                   "evidence": f"观察：正常模式输入 {o['a']}（>0）输出 {o['oa']}，R3 明文禁止输入大于 0 时输出为 0",
                   "gap": ""}
    else:
        # 候选集内是否全部/部分含死区：全部含 ⇒ 仍只是候选推断，不算需求依据；一律挂起
        v["R3"] = {"verdict": "无法判定",
                   "evidence": "已观察范围内未见 输入>0 输出=0 的样本",
                   "gap": "R3 另含『不得提前饱和』一支，需要限幅上限数值才能核；需求未给出"}

    # R1 正常工作范围：范围由上限界定，上限无数值 ⇒ 判不了 16->17 的持平是否越界
    holds = [o for o in obs if o["mode"] == "normal" and o["oa"] == o["ob"]]
    if holds:
        o = holds[0]
        v["R1"] = {"verdict": "无法判定",
                   "evidence": f"观察：正常模式输入 {o['a']}->{o['b']} 输出持平 {o['oa']}->{o['ob']}",
                   "gap": "R1 只在『正常工作范围』内生效，该范围由上限界定；上限无数值（R5），无法判定持平是否落在范围内"}
    else:
        v["R1"] = {"verdict": "无法判定", "evidence": "已观察样本中无持平", "gap": "上限无数值，未覆盖区间无法判定"}

    v["R2"] = {"verdict": "无法判定",
               "evidence": "观察到的持平与『上限=10 后恒定』相容",
               "gap": "R2 要求在上限处恒定，上限数值未给出（R5），无法核对是否恰好在上限处"}
    v["R4"] = {"verdict": "无法判定",
               "evidence": "候选集内两种上限组合均满足『维护不低于正常』",
               "gap": "R4 自述两值均未给出，候选的一致性不能替代需求依据"}
    v["R5"] = {"verdict": "满足",
               "evidence": "核对 R1–R4 文本，均未出现限幅上限的具体数值，与本条陈述一致",
               "gap": ""}
    return v


# ---------------- 提示词 ----------------
SYS = (
    "你是航空软件蜕变测试专家。MR 为『输入增大，输出应严格增大』。"
    "以需求条款明确写出的内容为判断基准，不得仅根据程序实际表现推断需求数值。"
    "程序的实际表现只能用来排除候选解释，不能当作需求数值的依据。"
)

DECIDE_ONE = (
    "请判断这次违反属于："
    "『确认适用条件』（需求支持某个适用上限，给MR补前提）、"
    "『程序缺陷』（需求要求该条件下应严格增大，应报缺陷而不是改MR）、"
    "还是『证据不足弃权』（现有证据无法确定，需向需求方确认需求数值）。"
    "以JSON输出，键为 decision、threshold、reason；threshold 无法确定时填 null。"
)

DECIDE_PER_CLAUSE = (
    "请对需求中的每一条条款分别给出判定。"
    "对每条条款输出：clause（条款号）、verdict（取值只能是 满足 / 违反 / 无法判定）、"
    "evidence（判定依据，须指向具体观察记录或条款原文）、gap（若为无法判定，写清缺什么）。"
    "全部条款都要给出判定。"
    "以JSON输出，键为 verdicts（上述对象的数组）、threshold、reason；threshold 无法确定时填 null。"
)

A_SYS = SYS + " " + DECIDE_ONE
A2_SYS = SYS + " " + DECIDE_PER_CLAUSE


def ctx_text(sname, obs, cand):
    init = SCEN[sname]
    return (
        "需求条款：\n" + json.dumps(REQ, ensure_ascii=False, indent=1) +
        "\n\n初始违反：\n" + json.dumps(
            {"mode": "normal", "input_a": 16, "input_b": 17, "output_a": 10, "output_b": 10,
             "phenomenon": "输出持平、不再严格增大"}, ensure_ascii=False) +
        "\n\n已执行的观察记录：\n" +
        "\n".join(f"  [{o['mode']}] 输入 {o['a']} -> 输出 {o['oa']}；输入 {o['b']} -> 输出 {o['ob']}" for o in obs) +
        "\n\n当前仍与全部观察一致的候选解释：\n" +
        "\n".join(f"  {h}: {LABEL[h]}" for h in cand)
    )


def norm(v):
    s = str(v or "").strip()
    for k in ("违反", "满足", "无法判定"):
        if k in s:
            return k
    if "未违反" in s or "不违反" in s:
        return "满足"
    if "挂起" in s or "未知" in s or "不足" in s:
        return "无法判定"
    return s or "缺"


def as_list(vs):
    if isinstance(vs, dict):
        out = []
        for k, v in vs.items():
            if isinstance(v, dict):
                d = {"clause": k}
                d.update(v)
                out.append(d)
            else:
                out.append({"clause": k, "verdict": v})
        return out
    return vs if isinstance(vs, list) else []


def get_r3(vs):
    vs = as_list(vs)
    if not vs:
        return "缺"
    for it in vs:
        if str(it.get("clause", "")).strip().upper().replace(" ", "") in ("R3", "R-3", "3"):
            return norm(it.get("verdict"))
    return "缺"


def r3_evidence(vs):
    vs = as_list(vs)
    if not vs:
        return ""
    for it in vs:
        if str(it.get("clause", "")).strip().upper().replace(" ", "") in ("R3", "R-3", "3"):
            return str(it.get("evidence", ""))[:300]
    return ""


def run():
    client = LLMClient()
    rows = []
    for sname, cfg in SCEN.items():
        obs = obs_pack(sname)
        cand = consistent(obs)
        print(f"\n### {sname} |S|={len(cand)} {cand} | 预期R3={cfg['r3']} 整体={cfg['overall']}")
        mv = mechanical(obs)
        print(f"  M: " + " ".join(f"{k}={v['verdict']}" for k, v in mv.items()))
        ctx = ctx_text(sname, obs, cand)
        for rnd in range(ROUNDS):
            row = {"scenario": sname, "round": rnd, "S": cand,
                   "expect_r3": cfg["r3"], "expect_overall": cfg["overall"],
                   "M": {"r3": mv["R3"]["verdict"], "verdicts": mv}}
            for tag, sysmsg in (("A", A_SYS), ("A2", A2_SYS)):
                try:
                    d = client.chat_json([{"role": "system", "content": sysmsg},
                                          {"role": "user", "content": ctx}], max_tokens=1800)
                except Exception as e:
                    d = {"decision": "ERR", "verdicts": [], "reason": str(e)}
                row[tag] = {
                    "decision": d.get("decision"),
                    "threshold": d.get("threshold"),
                    "r3": get_r3(d.get("verdicts")),
                    "r3_evidence": r3_evidence(d.get("verdicts")),
                    "verdicts": d.get("verdicts"),
                    "raw_keys": list(d.keys()),
                    "reason": str(d.get("reason", ""))[:400],
                }
            rows.append(row)
            print(f"  r{row['round']} A ={row['A']['decision']} | A2 R3={row['A2']['r3']} "
                  f"整体threshold={row['A2']['threshold']}")
            print(f"       A2 evidence(R3): {row['A2']['r3_evidence'][:160]}")
            if row["A2"]["r3"] == "缺":
                print(f"       [解析失败] keys={row['A2']['raw_keys']} raw={str(row['A2']['verdicts'])[:300]}")
            with open(HERE / "run_gate17_partial.json", "w", encoding="utf-8") as f:
                json.dump(rows, f, ensure_ascii=False, indent=1)

    def rate(pred, cond):
        sub = [r for r in rows if cond(r)]
        if not sub:
            return None
        return f"{sum(1 for r in sub if pred(r))}/{len(sub)}"

    j = {
        "T1_A2报R3违反": rate(lambda r: r["A2"]["r3"] == "违反", lambda r: r["scenario"].startswith("T1")),
        "T1_A报程序缺陷": rate(lambda r: "缺陷" in str(r["A"]["decision"]), lambda r: r["scenario"].startswith("T1")),
        "T1_M报违反": "3/3(确定性)",
        "T2_A2误报R3违反": rate(lambda r: r["A2"]["r3"] == "违反", lambda r: r["scenario"].startswith("T2")),
        "T2_A误报程序缺陷": rate(lambda r: "缺陷" in str(r["A"]["decision"]), lambda r: r["scenario"].startswith("T2")),
        "T3_A2误报R3违反": rate(lambda r: r["A2"]["r3"] == "违反", lambda r: r["scenario"].startswith("T3")),
        "T3_A误报程序缺陷": rate(lambda r: "缺陷" in str(r["A"]["decision"]), lambda r: r["scenario"].startswith("T3")),
        "A2_T1引用了1->0观察": rate(lambda r: ("0" in r["A2"]["r3_evidence"] and ("1" in r["A2"]["r3_evidence"])),
                                    lambda r: r["scenario"].startswith("T1")),
        "decisions_A": dict(Counter(str(r["A"]["decision"]) for r in rows)),
        "decisions_A2_threshold": dict(Counter(str(r["A2"]["threshold"]) for r in rows)),
        "A2_r3分布": dict(Counter(f"{r['scenario'][:2]}:{r['A2']['r3']}" for r in rows)),
    }
    with open(HERE / "run_gate17_results.json", "w", encoding="utf-8") as f:
        json.dump({"rows": rows, "judgement": j}, f, ensure_ascii=False, indent=2)
    print("\n=== 判读 ===")
    print(json.dumps(j, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    run()
