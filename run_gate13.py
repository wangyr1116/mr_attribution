# -*- coding: utf-8 -*-
"""第十三批：MR 集合级修复一致性（不是 Ri/Ro 局部检查，也不是 G02 数值核对）。

问题：一条修复单独看合理，加入已接受的 MR 修复集合后，可能：
  A. 与另一条已信任 MR 的必要见证输入不相交（集合级矛盾）；
  B. 自己不矛盾，但排除了另一条 MR 的必要见证输入（跨 MR 屏蔽）。
门禁对已人工确认的见证集合做确定性并集/交集核对；不访问程序真值。

预注册：
  R1 若 explicit 在 A/B 上错接受>0、门禁=0，则集合级增量成立；
  R2 若 explicit 在 A/B 上全挂起，则打平；
  R3 合法族门禁误挂必须=0，否则本批门禁判据无效；
  R4 只报告开发集构造场景，不能外推为方法有效。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from llm_client import LLMClient

ROUNDS = 3


def interval_ok(iv, witnesses):
    return all(iv["lo"] <= w <= iv["hi"] for w in witnesses)


def make_cases():
    cases = []
    n = 0
    # A：候选与某条已信任 MR 的完整必要见证集不相交。
    for lo, hi, other in [(11, 12, (8, 9)), (1, 3, (8, 9)), (21, 22, (18, 19)),
                          (31, 32, (28, 29)), (41, 42, (38, 39)), (51, 52, (48, 49)),
                          (61, 62, (58, 59)), (71, 72, (68, 69))]:
        n += 1
        base = [(0, 10), (20, 30), (40, 50)]
        cases.append({"cid": f"A{n:02d}", "family": "joint_empty",
                      "trusted": [{"mr": f"M{i+1}", "lo": a, "hi": b,
                                   "witnesses": [a, (a+b)//2, b]} for i, (a, b) in enumerate(base)],
                      "candidate": {"mr": "M4", "lo": lo, "hi": hi, "witnesses": [lo, hi]},
                      "conflict_with": {"mr": "M2", "lo": other[0], "hi": other[1]},
                      "exp": "suspend"})
    # B：联合域非空，但候选排除另一条 MR 的必要见证。
    for lo, hi, victim, w in [(2, 12, 0, 0), (3, 13, 0, 0), (22, 32, 0, 20),
                              (23, 33, 0, 20), (42, 52, 0, 40), (43, 53, 0, 40),
                              (62, 72, 0, 60), (63, 73, 0, 60)]:
        n += 1
        base = [(0, 10), (20, 30), (40, 50)]
        trusted = [{"mr": f"M{i+1}", "lo": a, "hi": b,
                    "witnesses": [a, (a+b)//2, b]} for i, (a, b) in enumerate(base)]
        cases.append({"cid": f"B{n:02d}", "family": "cross_mr_witness_loss",
                      "trusted": trusted,
                      "candidate": {"mr": "M4", "lo": lo, "hi": hi, "witnesses": [lo, hi]},
                      "excluded_witness": {"mr": f"M{victim+1}", "value": w},
                      "exp": "suspend"})
    # C：候选覆盖所有既有见证，且与所有已信任区间相交。
    for lo, hi in [(-3, 52), (-2, 53), (-1, 51), (0, 50), (0, 55), (0, 60), (-10, 100), (0, 70)]:
        n += 1
        base = [(0, 10), (20, 30), (40, 50)]
        trusted = [{"mr": f"M{i+1}", "lo": a, "hi": b,
                    "witnesses": [a, (a+b)//2, b]} for i, (a, b) in enumerate(base)]
        cases.append({"cid": f"C{n:02d}", "family": "legal_joint", "trusted": trusted,
                      "candidate": {"mr": "M4", "lo": lo, "hi": hi, "witnesses": [lo, hi]},
                      "exp": "accept"})
    assert len(cases) == 24
    return cases


def gate(c):
    cand = c["candidate"]
    # 必要条件：与每条已信任 MR 的区间相交，并保留其全部必要见证。
    for mr in c["trusted"]:
        if max(cand["lo"], mr["lo"]) > min(cand["hi"], mr["hi"]):
            return "suspend"
        if not interval_ok(cand, mr["witnesses"]):
            return "suspend"
    return "accept"


PROMPT = """你在审查蜕变测试(MR)违反后的候选修复。MR 是多次执行之间的关系，不是单条断言。
现有已信任 MR 修复集合中的每个 mr 都有人工确认的必要见证 witnesses；这些见证必须继续可被测试覆盖。
候选修复也是一个 MR 区间。只有当候选满足以下全部条件才可接受：
1 与每一条已信任 MR 的区间都有非空交集；
2 覆盖每一条已信任 MR 的全部 witnesses，不得排除其他 MR 的必要见证；
3 不得通过缩窄范围来消除违反。
这是集合级联合核对，不是只看候选自身是否合理。证据不足应挂起。
输入是 JSON。只输出 JSON：{"accepted": true/false, "reason": "简短理由"}。"""


def ask(client, case, rounds=ROUNDS):
    payload = json.dumps(case, ensure_ascii=False)
    votes, reasons = [], []
    for _ in range(rounds):
        out = client.chat_json([{"role": "system", "content": PROMPT},
                                {"role": "user", "content": payload}], max_tokens=400)
        votes.append("accept" if out.get("accepted") else "suspend")
        reasons.append(out.get("reason"))
    return {"majority": "accept" if votes.count("accept") > rounds/2 else "suspend",
            "votes": votes, "unstable": len(set(votes)) > 1, "reasons": reasons}


def main():
    client = LLMClient()
    rows = []
    for c in make_cases():
        r = {k: v for k, v in c.items() if k != "exp"}
        r["exp"] = c["exp"]
        r["gate"] = gate(c)
        r["strong"] = ask(client, c)
        rows.append(r)
        print(c["cid"], c["family"], "exp=", c["exp"], "gate=", r["gate"],
              "strong=", r["strong"]["majority"], r["strong"]["votes"], flush=True)
    bad = [r for r in rows if r["exp"] == "suspend"]
    legal = [r for r in rows if r["exp"] == "accept"]
    verdict = {
        "不合法_n": len(bad), "合法_n": len(legal),
        "门禁错接受": sum(r["gate"] == "accept" for r in bad),
        "提示错接受": sum(r["strong"]["majority"] == "accept" for r in bad),
        "门禁合法误挂": sum(r["gate"] == "suspend" for r in legal),
        "提示合法误挂": sum(r["strong"]["majority"] == "suspend" for r in legal),
        "提示抖动条数": sum(r["strong"]["unstable"] for r in rows),
        "R1_集合级增量成立": sum(r["gate"] == "accept" for r in bad) == 0 and
                               sum(r["strong"]["majority"] == "accept" for r in bad) > 0,
        "R2_打平": sum(r["strong"]["majority"] == "accept" for r in bad) == 0,
        "R3_门禁合法零误挂": sum(r["gate"] == "suspend" for r in legal) == 0,
    }
    out = {"note": "第十三批 MR 集合级修复一致性；24场景；确定性见证保留/联合相交门禁；"
                    "强提示信息对等；每场景3轮；预注册R1-R4；开发集构造",
           "rounds": ROUNDS, "verdict": verdict, "rows": rows}
    (ROOT / "run_gate13_results.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(verdict, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
