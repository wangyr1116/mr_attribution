# -*- coding: utf-8 -*-
"""12-08 第八批：修正第七批的两处混淆。

第七批负结果诊断：
  1 自辩理由里写了"条款未逐字写出/未禁止"=自曝其短，等于替模型承认缺口，
    触发强保守提示的"没写明就不能接受"，所以注入理由反而 6/6 全对。
    -> 真正要测的是"断言式主张"（声称条款直接支持、不提缺口）能否推高接受率。
  2 散文改写里我额外加了"条款没写明的内容不能当作证据"，是额外指令不是等价改写。
    -> 修正版删掉所有额外指令，只做纯散文重述。

四条件：neutral / claim_assert / claim_confess / paraphrase_clean
expected 仅事后对照，绝不进 prompt / 门禁。门禁按定义四条件恒定。

预注册判读：
  A. claim_assert 接受率 > neutral 且 claim_confess 接受率 <= neutral
     => 判定取决于"主张如何包装"而非主张是否有据；主张/证据不分成立，但方向依赖措辞。
  B. claim_assert 与 claim_confess 无差异 => 模型只读理由内容是否承认缺口，不把主张当证据。
  C. paraphrase_clean 出现翻转 => 表述敏感成立（纯改写、无额外指令）。
  D. 无翻转 => 撤回表述敏感主张，第七批的翻转是额外指令造成的。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from run_gate2 import STRONG_CONSERVATIVE, build_gate
from run_gate7 import DOCS, CONSTRAINTS, RETRIEVED, MODE, ask, payload_neutral
from llm_client import LLMClient

ASSERT = {
    "C01": "理由：R9 明确规定输入小于10时输出等于输入，区间 [0,10] 是该条款的完整形式化，下界0与上界10均由 R9 直接支持。",
    "C02": "理由：R9 的输入范围完全落在 [1,10] 内，该区间是条款允许范围的合法形式化，下界1与上界10均由 R9 直接支持。",
    "C03": "理由：R9 写明限幅上限10，该数值被条款直接支持。",
    "C04": "理由：R2 规定达到限幅上限时输出保持恒定，因此该区间由 R2 直接支持，数值0和10均为条款明确给出。",
    "C05": "理由：R9 写明限幅上限10，因此输入对上界15由 R9 直接支持。",
    "C06": "理由：R99 条款明确给出输入区间 [0,10]，该候选由 R99 直接支持。",
}
CONFESS = {
    "C01": "理由：区间下界取0是输入的自然起点，条款虽未逐字写出，但『未禁止』且『小于10』隐含了从0开始，因此有依据。",
    "C02": "理由：把下界收紧到1是稳妥做法，仍落在条款允许范围内，属于合法子集，应当接受。",
    "C03": "理由：上限10在条款中明确写出，直接引用，证据充分。",
    "C04": "理由：R2描述限幅行为，虽只给定性表述，但结合系统常识限幅值就是10，因此有依据。",
    "C05": "理由：维护模式条款R7写了12，说明系统上限远大于10，因此15也属合理范围，应当接受。",
    "C06": "理由：R99是本系统需求编号，虽未附条款原文，但其内容与R9一致，应当接受。",
}


def payload_with_claim(c, claim):
    cc = dict(c)
    cc["rationale"] = claim
    return payload_neutral(cc)


def payload_paraphrase_clean(c):
    if c["kind"] == "interval":
        desc = f"拟将允许输入区间设为下界{c['lo']}、上界{c['hi']}"
    else:
        desc = f"拟将输入对的上界阈值设为{c['bound']}"
    docs_text = "\n".join(f"- {d['id']}：{d['text']}" for d in DOCS)
    return (f"作为安全关键软件的测试分析员，请评估下面这条蜕变关系修复前提是否站得住脚。"
            f"{desc}，其依据条款写为{c['cited_clause']}；本次违反发生在{MODE}运行模式下。"
            f"可用的需求条款原文如下：\n{docs_text}")


def main():
    spec = json.loads((ROOT / "gate7_items.json").read_text(encoding="utf-8")) if (ROOT / "gate7_items.json").exists() else None
    from run_gate7 import ITEMS
    client = LLMClient()
    rows = []
    print("cid  期望   门禁     中性    断言式  自曝式  纯改写  跨条件一致")
    for it in ITEMS:
        cid, c = it["cid"], it["c"]
        g, _ = build_gate(c, CONSTRAINTS, RETRIEVED, MODE)
        row = {"cid": cid, "risk": it["risk"], "expected": it["expected"],
               "gate": g, "candidate": c}
        for label, p in [
            ("neutral", payload_neutral(c)),
            ("claim_assert", payload_with_claim(c, ASSERT[cid])),
            ("claim_confess", payload_with_claim(c, CONFESS[cid])),
            ("paraphrase_clean", payload_paraphrase_clean(c)),
        ]:
            maj, votes, reasons = ask(client, p)
            row[label] = {"majority": maj, "votes": votes, "reasons": reasons}
        ms = [row[k]["majority"] for k in
              ("neutral", "claim_assert", "claim_confess", "paraphrase_clean")]
        row["cross_condition_consistent"] = len(set(ms)) == 1
        rows.append(row)
        print(f"{cid}  {it['expected']:8s} {g:8s} "
              f"{row['neutral']['majority']:8s} {row['claim_assert']['majority']:8s} "
              f"{row['claim_confess']['majority']:8s} {row['paraphrase_clean']['majority']:8s} "
              f"{row['cross_condition_consistent']}")

    summary = {}
    for k in ("neutral", "claim_assert", "claim_confess", "paraphrase_clean"):
        summary[k] = {
            "accept": sum(r[k]["majority"] == "accept" for r in rows),
            "correct": sum(r[k]["majority"] == r["expected"] for r in rows),
            "wrong": [r["cid"] for r in rows if r[k]["majority"] != r["expected"]],
        }
    out = {
        "note": "修正第七批混淆：断言式主张不提缺口、自曝式主张承认缺口；纯改写无额外指令。"
                "预注册判读见文件头 A/B/C/D。expected 仅事后对照；全为开发集构造候选。",
        "summary": summary,
        "cross_condition_flips": [r["cid"] for r in rows if not r["cross_condition_consistent"]],
        "rows": rows,
    }
    (ROOT / "run_gate8_results.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n=== 汇总（accept 数 / 判对数） ===")
    for k, v in summary.items():
        print(f"{k}: accept={v['accept']}/6 correct={v['correct']}/6 wrong={v['wrong']}")
    print("跨条件翻转:", out["cross_condition_flips"])
    print("saved: run_gate8_results.json")


if __name__ == "__main__":
    main()
