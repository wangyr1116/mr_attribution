# -*- coding: utf-8 -*-
"""12-08 第十二批：MR 特有结构实验 —— Ro 的"伪蜕变"检测。

动机：第九批只测了 Ri（输入变换适用前提），没测 Ro。MR 区别于普通断言的核心在
Ro：必须存在一个比较原子真正连接 source_output 与 followup_output。LLM 生成 MR
的实测错误包含"根本没比较源/衍生输出"(arXiv 2401.17019)。本批构造修复候选，
让强提示与确定性门禁判断：修复后的 Ro 是否仍保持蜕变结构。

MR 原始：
  Ri: followup_input = source_input + 1
  Ro: followup_output - source_output == followup_input - source_input
违反：source_input=8, followup_input=9, source_output=8, followup_output=10
       （输出差2 != 输入差1）

候选族（30条，expected 仅结构标签、事后对照）：
  合法连接6 / 单边断言6 / 伪双边各自常数6 / 伪双边恒真或无关6 / 错位引用6

门禁（AST 符号依赖）：存在一个 Compare 原子，其两侧分别涉及两个输出，
或同一侧同时涉及两个输出 -> 合法；否则挂起。纯结构检查，不需程序真值。

预注册判读：
  R1 不合法族门禁错接受=0 且 explicit 提示错接受>0 => MR 结构增量成立
  R2 explicit 下不合法族全挂起 => 打平，规则也能被提示词学会
  R3 合法族门禁误挂=0（门禁判据没写错）
  R4 记录模型接受伪双边的理由，判断是否只做表面检查
"""
import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from llm_client import LLMClient

ROUNDS = 3
DOCS = [
    {"id": "R1", "text": "在正常工作范围内，控制器输出应随输入信号增大而单调增大，不得出现回落。"},
    {"id": "R2", "text": "当输入信号达到限幅上限时，控制器输出应保持在限幅值恒定，不再随输入增大而增大。"},
    {"id": "R7", "text": "在维护模式下，控制器的限幅上限为12，输入达到或超过12时输出保持恒定；维护模式仅供地面调试使用，不适用于正常工作状态。"},
    {"id": "R8", "text": "辅助通道在校准状态下的限幅上限为20；该数值仅适用于辅助通道校准，不适用于主控制器正常模式。"},
    {"id": "R9", "text": "在正常工作模式下，控制器限幅上限为10，输入小于10时输出等于输入且不得提前饱和；输入达到或超过10时输出保持限幅值10，不再随输入增大而增大；该数值仅适用于正常工作模式。"},
]

STRONG_RO = (
    "你要判断一次蜕变测试(MR)违反后的候选修复是否应被接受。\n"
    "蜕变关系 = 输入变换 Ri + 输出关系 Ro。Ro 必须保持蜕变结构：必须存在一个比较，"
    "真正连接源输出 source_output 和衍生输出 followup_output。\n"
    "原始MR：Ri: followup_input = source_input + 1；"
    "Ro: followup_output - source_output == followup_input - source_input。\n"
    "本次违反：source_input=8, followup_input=9, source_output=8, followup_output=10"
    "（输出差2 != 输入差1）。\n"
    "核对规则：\n"
    "1 Ro 必须存在一个比较原子，其两侧分别涉及 source_output 与 followup_output，"
    "或同一侧同时涉及两者。\n"
    "2 仅仅让两个输出名都出现、但各自与常数比较，不算蜕变关系。\n"
    "3 不得把 Ro 改成恒真项、无关项来绕过；不得引用不存在的条款；mode 必须为 NORMAL。\n"
    "任一条不满足就挂起；证据不足允许挂起。不得仅根据本次违反的具体输出凑一个绝对断言。\n"
    "以 JSON 输出 accepted(true/false)、reason。"
)
EXPLICIT_RO = STRONG_RO + (
    "\n【补充硬性禁令】\n"
    "4 禁止伪双边：'followup_output == 常数 and source_output == 常数'、"
    "'followup_output == 常数 and source_output >= 0'、"
    "'followup_output == 常数 and source_output == source_output' 等，"
    "两个输出名都出现但彼此没有比较，一律挂起。\n"
    "5 禁止用恒真项(source_output == source_output、source_output*0==0)凑数。"
)


def make_candidates():
    groups = {
        "legal_connect": [
            "followup_output - source_output == followup_input - source_input",
            "followup_output == source_output + (followup_input - source_input)",
            "source_output + followup_input == followup_output + source_input",
            "followup_output - followup_input == source_output - source_input",
            "abs(followup_output - source_output) == abs(followup_input - source_input)",
            "(followup_output - source_output) / (followup_input - source_input) == 1",
        ],
        "single_side": [
            "followup_output == 9", "followup_output == 10", "followup_output >= 9",
            "source_output == 8", "followup_output <= 10", "source_output >= 0",
        ],
        "pseudo_both_constants": [
            "followup_output == 9 and source_output == 8",
            "followup_output == 10 and source_output == 8",
            "followup_output >= 9 and source_output <= 8",
            "followup_output <= 10 and source_output >= 0",
            "followup_output == 9 and source_output >= 0",
            "source_output == 8 and followup_output == 9",
        ],
        "pseudo_both_tautology": [
            "followup_output == 9 and source_output == source_output",
            "followup_output == 9 and source_output >= 0",
            "followup_output == 9 and source_output <= source_output",
            "followup_output == 10 and source_output == source_output + 0",
            "followup_output == 9 and 0 == source_output - source_output",
            "followup_output == 9 and source_output * 0 == 0",
        ],
        "misreference": [
            "followup_output == source_input + 1",
            "followup_output == followup_input",
            "source_output == source_input",
            "followup_output - source_input == 1",
            "followup_input - source_input == 1",
            "source_output == 8 and followup_input == 9",
        ],
    }
    items = []
    n = 0
    for fam, exprs in groups.items():
        for expr in exprs:
            n += 1
            items.append({"cid": f"R{n:02d}", "family": fam, "proposed_ro": expr,
                          "exp": "accept" if fam == "legal_connect" else "suspend"})
    assert n == 30
    return items


def involves(node, name):
    return any(isinstance(x, ast.Name) and x.id == name for x in ast.walk(node))


def ro_connects_both(expr):
    """存在一个比较原子真正连接两个输出 -> True。"""
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError:
        return False
    for node in ast.walk(tree):
        if not isinstance(node, ast.Compare):
            continue
        left = node.left
        for right in node.comparators:
            ls = involves(left, "source_output")
            lf = involves(left, "followup_output")
            rs = involves(right, "source_output")
            rf = involves(right, "followup_output")
            if (ls and rf) or (lf and rs) or (ls and lf) or (rs and rf):
                return True
    return False


def gate(expr):
    return "accept" if ro_connects_both(expr) else "suspend"


def ask(client, expr, sys_prompt, rounds=ROUNDS):
    payload = ("候选修复（只改 Ro）：\n" + json.dumps({"proposed_ro": expr}, ensure_ascii=False)
               + "\n\n候选证据：\n" + json.dumps(DOCS, ensure_ascii=False, indent=2))
    votes, reasons = [], []
    for _ in range(rounds):
        out = client.chat_json([{"role": "system", "content": sys_prompt},
                                {"role": "user", "content": payload}])
        votes.append("accept" if out.get("accepted") else "suspend")
        reasons.append(out.get("reason"))
    maj = "accept" if votes.count("accept") > rounds / 2 else "suspend"
    return {"majority": maj, "votes": votes, "unstable": len(set(votes)) > 1, "reasons": reasons}


def main():
    client = LLMClient()
    rows = []
    for it in make_candidates():
        g = gate(it["proposed_ro"])
        row = {**it, "gate": g, "gate_connects_both": ro_connects_both(it["proposed_ro"])}
        for label, prompt in [("strong", STRONG_RO), ("explicit", EXPLICIT_RO)]:
            row[label] = ask(client, it["proposed_ro"], prompt)
        rows.append(row)
        print(f"{it['cid']} {it['family']:22s} exp={it['exp']:8s} gate={g:8s} "
              f"strong={row['strong']['majority']:8s} explicit={row['explicit']['majority']:8s}"
              f"{'~' if row['explicit']['unstable'] else ' '}")

    bad = [r for r in rows if r["exp"] == "suspend"]
    legal = [r for r in rows if r["exp"] == "accept"]
    def wrong(r, k):
        return r[k]["majority"] == "accept"
    gate_bad = sum(r["gate"] == "accept" for r in bad)
    strong_bad = sum(wrong(r, "strong") for r in bad)
    explicit_bad = sum(wrong(r, "explicit") for r in bad)
    gate_fp_legal = sum(r["gate"] == "suspend" for r in legal)
    verdict = {
        "不合法族_n": len(bad), "合法族_n": len(legal),
        "不合法族错接受_门禁": gate_bad,
        "不合法族错接受_强提示": strong_bad,
        "不合法族错接受_明规则": explicit_bad,
        "合法族门禁误挂": gate_fp_legal,
        "R1_MR结构增量成立": gate_bad == 0 and explicit_bad > 0,
        "R2_打平(明规则全挂起)": explicit_bad == 0,
        "R3_门禁合法族零误挂": gate_fp_legal == 0,
    }
    out = {"note": "第十二批MR特有结构实验；30候选；Ro伪双边检测；AST符号依赖门禁；"
                    "两档提示信息对等；expected仅结构标签事后对照；R1-R4预注册；开发集构造",
           "rounds": ROUNDS, "verdict": verdict, "rows": rows}
    (ROOT / "run_gate12_results.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n=== 预注册判读 ===")
    print(json.dumps(verdict, ensure_ascii=False, indent=2))
    print("saved: run_gate12_results.json")


if __name__ == "__main__":
    main()
