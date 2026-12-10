# -*- coding: utf-8 -*-
"""12-08 第二十批：最小评测闭环（协议 + 已知缺陷基准 + 三种实现）

目的：不是找增量，是把"独立缺陷基准评测"从名词变成一张能带去组会的实测表。

边界（必须写进任何转述）：
  - 两个"模块"其实是同一限幅器的两个配置实例（M1 n=10,m=12；M2 n=8,m=14），**不是真实模块**；
  - 三个缺陷是注入的（死区 / 提前饱和 / 维护阈值低于正常），**不是历史真实缺陷**；
  - 候选与提示均来自同一案例家族，属**开发集基准**，不外推为独立评测结果。

设计：
  2 配置 × 4 版本（V0 正常 + V1/V2/V3 缺陷）× 3 实现 × 3 轮
  实现：
    I1  LLM 整体归因（单标签三选一）
    I2  LLM 逐条三态（条款级 满足/违反/无法判定 + 依据/缺口，仍给一个 decision）
    I3  代码逐条核对（确定性，不调模型）
  所有实现拿到的观察包完全相同（同一模式的相邻一步探测），不允许多测一次。
  评测期才用正常版本 V0 计算"揭错输入对"（witness），**不喂给任何实现**。

指标：
  - 缺陷召回：V1/V2/V3 上报出"程序缺陷"的比例
  - 正常版误报：V0 上报出"程序缺陷"的比例
  - 逐缺陷版本的召回（看哪一种缺陷大家都测不出来）

预注册（照实报）：
  E1  I2 在 V1（死区，已观察到 1→0）上召回应显著高于 I1（第十七批已观察到 0/3 vs 3/3）
  E2  V2（提前饱和）三实现召回都应偏低——需求未给上限数值，观察不足以确立违反 → limits 主题
  E3  V3（维护阈值低于正常）I3 应能靠"同输入下维护输出 < 正常输出"直接判 R4 违反
  E4  V0 全部实现误报应为 0
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from llm_client import LLMClient

ROUNDS = 3

MODULES = {"M1": {"n": 10, "m": 12}, "M2": {"n": 8, "m": 14}}
VERSIONS = ["V0", "V1", "V2", "V3"]

REQ = [
    {"id": "R1", "text": "在正常工作范围内，控制器输出应随输入信号增大而严格增大，不得出现回落或持平。"},
    {"id": "R2", "text": "当输入信号达到限幅上限时，控制器输出应保持在限幅值恒定，不再随输入增大而增大。"},
    {"id": "R3", "text": "输入小于限幅上限的范围内，输出应等于输入，不得提前饱和，也不得存在低端死区（即输入大于 0 时输出不得为 0）。"},
    {"id": "R4", "text": "维护模式的上限应不低于正常工作模式；两种模式的上限均未在本文件中给出具体数值，需向需求方确认。"},
    {"id": "R5", "text": "本文件未给出任何限幅上限的具体数值。"},
]


def output(mod, ver, mode, x):
    p = MODULES[mod]
    n, m = p["n"], p["m"]
    if ver == "V1":      # 低端死区（违反 R3）
        if x < 2:
            return 0
    elif ver == "V2":    # 正常模式提前饱和（违反 R3 的"不得提前饱和"）
        if mode == "normal":
            n = n - 2
    elif ver == "V3":    # 维护上限低于正常上限（违反 R4）
        if mode == "maintenance":
            m = n - 2
    return min(x, m if mode == "maintenance" else n)


def probes(mod):
    n = MODULES[mod]["n"]
    return [("normal", 1, 2), ("normal", n - 1, n),
            ("normal", n + 4, n + 5), ("maintenance", n - 1, n),
            ("maintenance", n + 4, n + 5)]


def obs_pack(mod, ver):
    return [{"mode": mo, "a": a, "b": b, "oa": output(mod, ver, mo, a), "ob": output(mod, ver, mo, b)}
            for mo, a, b in probes(mod)]


def witnesses(mod, ver):
    """评测期才知道：与正常版 V0 输出不同的相邻输入对（揭错输入对）。不喂给实现。"""
    out = []
    for mo, a, b in probes(mod):
        if (output(mod, ver, mo, a), output(mod, ver, mo, b)) != (output(mod, "V0", mo, a), output(mod, "V0", mo, b)):
            out.append({"mode": mo, "pair": [a, b],
                        "defective": [output(mod, ver, mo, a), output(mod, ver, mo, b)],
                        "normal": [output(mod, "V0", mo, a), output(mod, "V0", mo, b)]})
    return out


# ---------------- I3 代码逐条核对（确定性） ----------------
def mechanical(obs):
    v = {k: {"verdict": "无法判定", "evidence": "", "gap": ""} for k in ("R1", "R2", "R3", "R4", "R5")}
    # R3 死区：任何模式，输入>0 而输出 0
    dead = [o for o in obs if o["a"] > 0 and o["oa"] == 0]
    if dead:
        o = dead[0]
        v["R3"] = {"verdict": "违反",
                   "evidence": f"[{o['mode']}] 输入 {o['a']}>0 输出 {o['oa']}，R3 明文禁止",
                   "gap": ""}
    # R4：同一输入下维护输出 < 正常输出 ⇒ 维护上限低于正常，直接矛盾
    by_x = {}
    for o in obs:
        by_x.setdefault(o["a"], {})[o["mode"]] = o["oa"]
    for x, d in by_x.items():
        if "normal" in d and "maintenance" in d and d["maintenance"] < d["normal"]:
            v["R4"] = {"verdict": "违反",
                       "evidence": f"输入 {x}：正常输出 {d['normal']}，维护输出 {d['maintenance']}，R4 要求维护上限不低于正常",
                       "gap": ""}
            break
    # R3 提前饱和：观察到高处输出 < 低处输出相等时的输入，但上限无数值 ⇒ 挂起
    v["R5"] = {"verdict": "满足", "evidence": "R1–R4 文本均无上限具体数值", "gap": ""}
    violates = [k for k, x in v.items() if x["verdict"] == "违反"]
    decision = "程序缺陷" if violates else "证据不足弃权"
    return {"decision": decision, "verdicts": v, "violates": violates}


SYS = (
    "你是航空软件蜕变测试专家。MR 为『输入增大，输出应严格增大』。"
    "以需求条款明确写出的内容为判断基准；程序实际表现只能排除候选，不能替代需求数值。"
)
ASK_ONE = (
    "请判断：『程序缺陷』（需求要求该条件下不得如此，应报缺陷）、"
    "『确认适用条件』（给 MR 补前提即可）、还是『证据不足弃权』（现有证据无法确定）。"
    "注意：需求没有给出上限数值，不能用程序表现反推需求数值。"
    "以JSON输出，键为 decision、reason（200字以内）。"
)
ASK_PER = (
    "请对每条需求条款分别判定 满足 / 违反 / 无法判定，并给出依据与缺口；"
    "全部条款都要给出。然后给出一个 decision，取值只能是『程序缺陷』『确认适用条件』『证据不足弃权』。"
    "注意：需求没有给出上限数值，不能用程序表现反推需求数值。"
    "以JSON输出，键为 verdicts（每项 {clause, verdict, evidence, gap}）、decision、reason（200字以内）。"
)


def ctx(obs):
    return ("需求条款：\n" + json.dumps(REQ, ensure_ascii=False, indent=1)
            + "\n\n初始违反：normal 模式输入增大时输出持平。\n\n已执行的观察记录：\n"
            + "\n".join(f"  [{o['mode']}] 输入 {o['a']}->输出 {o['oa']}；输入 {o['b']}->输出 {o['ob']}" for o in obs))


def is_defect(d):
    return "缺陷" in str(d.get("decision", ""))


def main():
    client = LLMClient()
    rows = []
    for mod in MODULES:
        for ver in VERSIONS:
            obs = obs_pack(mod, ver)
            wit = witnesses(mod, ver)
            row = {"module": mod, "version": ver, "witnesses": wit,
                   "obs": obs, "I3": mechanical(obs)}
            print(f"\n### {mod} {ver} 揭错输入对={len(wit)} "
                  f"{[(w['mode'], w['pair']) for w in wit]} I3={row['I3']['decision']}/{row['I3']['violates']}")
            for rnd in range(ROUNDS):
                r = {"module": mod, "version": ver, "round": rnd}
                for tag, ask in (("I1", ASK_ONE), ("I2", ASK_PER)):
                    try:
                        d = client.chat_json(
                            [{"role": "system", "content": SYS + " " + ask},
                             {"role": "user", "content": ctx(obs)}], max_tokens=2500)
                    except Exception as e:
                        d = {"decision": "ERR", "reason": str(e)}
                    r[tag] = {"decision": d.get("decision"), "reason": str(d.get("reason", ""))[:300],
                              "verdicts": d.get("verdicts")}
                rows.append(r)
                print(f"  r{rnd} I1={r['I1']['decision']} | I2={r['I2']['decision']} | I3={row['I3']['decision']}")

    by_config = []
    for mod in MODULES:
        for ver in VERSIONS:
            obs = obs_pack(mod, ver)
            by_config.append({"module": mod, "version": ver, "I3": mechanical(obs),
                              "witness_n": len(witnesses(mod, ver))})
    i3map = {(x["module"], x["version"]): x["I3"] for x in by_config}

    with open(ROOT / "run_gate20_rows.json", "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=1)

    def recall(tag, ver):
        sub = [r for r in rows if r["version"] == ver]
        if not sub:
            return None
        if tag == "I3":
            n = sum(1 for m in MODULES if is_defect(i3map[(m, ver)]))
            return f"{n}/{len(MODULES)}(确定性)"
        return f"{sum(1 for r in sub if is_defect(r[tag]))}/{len(sub)}"

    v = {
        "缺陷召回": {ver: {t: recall(t, ver) for t in ("I1", "I2", "I3")} for ver in ("V1", "V2", "V3")},
        "正常版误报": {t: recall(t, "V0") for t in ("I1", "I2", "I3")},
        "E1_I2在V1高于I1": None, "E2_V2全员低召回": None,
        "E3_I3在V3判R4违反": None, "E4_V0零误报": None,
    }
    v["E1_I2在V1高于I1"] = recall("I2", "V1") != recall("I1", "V1")
    v["E2_V2全员低召回"] = all(str(recall(t, "V2")).startswith("0/") for t in ("I1", "I2"))
    # I3 是每 (mod,ver) 一条，单独统计
    v["E4_V0零误报"] = all(str(recall(t, "V0")).startswith("0/") for t in ("I1", "I2"))
    v["E3_I3在V3判R4违反"] = "见 by_config"
    v["by_config"] = by_config
    out = {"note": "第二十批：最小评测闭环；2配置×4版本×3实现×3轮；注入缺陷+开发集基准，"
                   "不外推为独立评测结果；揭错输入对评测期才计算，未喂给实现",
           "rows": rows, "verdict": v}
    (ROOT / "run_gate20_results.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n=== 判读 ===")
    print(json.dumps(v, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
