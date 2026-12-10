# -*- coding: utf-8 -*-
"""第二十一批：工具辅助对照（不是找增量，是回答"加输出结构修不好"能否这么说）

审阅意见的必要条件：实际系统不必让模型心算全部签名比较，应允许调用核验工具。
本批给 LLM 一个"核验工具"（由代码实现的确定性签名比对）：
  第1步 模型提出候选不可区分对
  工具  对每一对返回：可区分→区分见证（探测+双边输出）；不可区分→全 Q 签名等价记录
  第2步 模型据工具结果给出最终 pairs

如果工具辅助后精确率显著上升 ⇒ 结论应改成"这类声明应由可执行核验支持"，
不能说"模型不可突破的计算边界"。如果仍不上升，才可以说"在所测提示与工具接口下未改善"。

预注册判读：
  T1 工具辅助后集合完全匹配率 > 无工具档（第十九批 B/B2 均为 0/6）；
  T2 工具辅助后逐对 precision 明显上升（第十九批 B2 = 0.031）；
  T3 若不成立，只能写"在所测工具接口下未改善"，不外推为模型能力边界。
"""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent

from verify_gate19 import SPEC, qset, signature, pair_record, canon
from run_gate19 import SYS_BASE, ASK_B, ctx
from llm_client import LLMClient

ROUNDS = 3


def tool_check(pairs, lo):
    """可执行核验工具：对模型提出的每一对返回可复核产物。"""
    out = []
    for p in pairs or []:
        if not isinstance(p, (list, tuple)) or len(p) != 2:
            continue
        a, b = str(p[0]).strip().upper(), str(p[1]).strip().upper()
        if a not in SPEC or b not in SPEC or a == b:
            continue
        rec = pair_record(a, b, lo)
        if rec["indistinguishable"]:
            out.append({"pair": [a, b], "verdict": "不可区分",
                        "record": f"全部 {rec['equivalence']['n_probes']} 个合法探测上签名相同"})
        else:
            w = rec["witness"]
            out.append({"pair": [a, b], "verdict": "可区分",
                        "witness": f"{w['mode']} x={w['pair'][0]}..{w['pair'][1]}："
                                   f"{a}输出{w['out_h1']} vs {b}输出{w['out_h2']}"})
    return out


ASK_TOOL = (
    "核验工具已返回每一对的结果。请据此更新：\n"
    "规则：工具判定『可区分』的对必须删除；工具判定『不可区分』的对必须保留。\n"
    "工具可继续核验**任意**候选对：如果你怀疑还有未被列出的不可区分对，"
    "请在 check_more 中列出要核验的对（格式 [['H01','H03']] 这样的数组）。\n"
    "以JSON输出，键为 pairs（当前认为不可区分的对）、check_more（想追加核验的对）、"
    "reason（200字以内）。"
)

ASK_FINAL = (
    "追加核验结果已返回。请给出最终答案。\n"
    "规则：工具判定『可区分』的对必须删除；工具判定『不可区分』的对必须保留。\n"
    "以JSON输出，键为 pairs（最终候选对数组）、reason（200字以内）。"
)


def main():
    client = LLMClient()
    rows = []
    for tag, lo in (("U1", 1), ("U2", 2)):
        n_probe = len(qset(lo))
        print(f"\n### {tag} 探测数={n_probe}")
        for rnd in range(ROUNDS):
            try:
                d1 = client.chat_json(
                    [{"role": "system", "content": SYS_BASE + ASK_B},
                     {"role": "user", "content": ctx(lo, tag)}], max_tokens=2500)
            except Exception as e:
                d1 = {"pairs": [], "reason": f"ERR1:{e}"}
            tool = tool_check(d1.get("pairs"), lo)
            try:
                d2 = client.chat_json(
                    [{"role": "system", "content": ASK_TOOL},
                     {"role": "user", "content": "工具核验结果：\n"
                      + json.dumps(tool, ensure_ascii=False, indent=1)
                      + "\n\n最初提出的问题与候选表见前文。"}], max_tokens=2500)
            except Exception as e:
                d2 = {"pairs": [], "check_more": [], "reason": f"ERR2:{e}"}
            tool2 = tool_check(d2.get("check_more"), lo)
            try:
                d3 = client.chat_json(
                    [{"role": "system", "content": ASK_FINAL},
                     {"role": "user", "content": "追加核验结果：\n"
                      + json.dumps(tool2, ensure_ascii=False, indent=1)
                      + "\n\n请给出最终 pairs。"}], max_tokens=2500)
            except Exception as e:
                d3 = {"pairs": [], "reason": f"ERR3:{e}"}
            row = {"scenario": tag, "round": rnd,
                   "before": d1.get("pairs"), "tool": tool,
                   "check_more": d2.get("check_more"), "tool2": tool2,
                   "after": d3.get("pairs"),
                   "before_reason": str(d1.get("reason", ""))[:200],
                   "after_reason": str(d3.get("reason", ""))[:200]}
            rows.append(row)
            P0, P1, T = canon(row["before"]), canon(row["after"]), canon(row["tool"])
            # 真值仍由独立枚举给出
            from verify_gate19 import pair_record
            import itertools
            truth = {tuple(sorted((h1, h2))) for h1, h2 in itertools.combinations(sorted(SPEC), 2)
                     if pair_record(h1, h2, lo)["indistinguishable"]}
            row["exact_before"] = P0 == truth
            row["exact_after"] = P1 == truth
            row["fp_before"] = len(P0 - truth); row["fp_after"] = len(P1 - truth)
            row["fn_before"] = len(truth - P0); row["fn_after"] = len(truth - P1)
            print(f"  r{rnd} 前={len(P0)}对 精确={row['exact_before']} FP={row['fp_before']} "
                  f"| 工具核验{len(tool)}对 | 后={len(P1)}对 精确={row['exact_after']} FP={row['fp_after']}")

    def agg(key):
        return f"{sum(1 for r in rows if r[key])}/{len(rows)}"

    v = {
        "精确率_工具前": agg("exact_before"), "精确率_工具后": agg("exact_after"),
        "误报对_工具前": sum(r["fp_before"] for r in rows),
        "误报对_工具后": sum(r["fp_after"] for r in rows),
        "漏报对_工具前": sum(r["fn_before"] for r in rows),
        "漏报对_工具后": sum(r["fn_after"] for r in rows),
        "T1_工具后提升": agg("exact_after") != agg("exact_before"),
    }
    out = {"note": "第二十一批：工具辅助对照；核验工具由代码执行签名比对并返回见证/等价记录；"
                   "仅用于判断'格式修不掉'能否成立，不作为增量",
           "rows": rows, "verdict": v}
    (ROOT / "run_gate21_results.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n=== 判读 ===")
    print(json.dumps(v, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
