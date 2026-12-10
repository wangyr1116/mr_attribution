# -*- coding: utf-8 -*-
"""阶段 B：门禁 v1 可运行演示（12-07）

范围（GPT 第三轮规格）：**只判"是否接受候选修复"**；未通过只表示暂不能接受，
绝不自动推出"程序有 bug"。归因与报缺陷仍是独立环节。

三个角色分工，别混淆：
  人工   → constraints_manual.json：从需求文字核对整理出带条款号的结构化约束（第③层）
  LLM    → 阶段 A 提结构化候选；本阶段只负责"简单保守策略"的接受判断
  确定性代码 → 本文件的门禁五项检查与判定；无模型自由裁量

信息边界：
  门禁输入：候选条件（完整，含其数值）、被检索到的条款 id 集合、人工整理的结构化约束
  门禁看不到：SPEC_LIMIT、case["expect"]、judge()、揭错输入对、程序输出、候选的产生过程
  隐藏评分器（score_hidden）独占真值与揭错对，事后算账，绝不回喂
"""
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from llm_client import LLMClient
from paired_case import CASES, build_query, make_violation, correct_sut, buggy_sut
from rag import RequirementRAG

CACHE_VERSION = 2
CAND = ROOT / "fixed_candidates.json"
CONS = ROOT / "constraints_manual.json"
OUT = ROOT / "gate_v1_results.json"

KINDS = {"pair_upper_bound", "mode_condition", "interval"}
MODES = {"NORMAL", "MAINTENANCE", "AUX"}  # 允许的模式值来自 constraints_manual.json 的约束集合
TEST_PAIRS = [(i, i + 1) for i in range(0, 16)]


def reveals(a, b):
    bad = (buggy_sut(a), buggy_sut(b))
    good = (correct_sut(a), correct_sut(b))
    return (bad[1] <= bad[0]) and not (good[1] <= good[0])


REVEAL_PAIRS = [p for p in TEST_PAIRS if reveals(*p)]  # 隐藏评分专用


def applicable(bound):
    """候选条件的实际接受输入对集合（受限语言语义：两输入均小于 bound）。"""
    if bound is None:
        return []
    t = float(bound)
    return [p for p in TEST_PAIRS if p[0] < t and p[1] < t]


# ---------- 门禁：五项检查，前两项参与第一版判定 ----------

def check_representation(c):
    """① 表示合法：代码检查结构与类型，不需要理解语义。"""
    if not isinstance(c, dict):
        return False, "候选不是结构化对象"
    if c.get("kind") not in KINDS:
        return False, f"kind 不属于受限条件语言 {sorted(KINDS)}"
    if c.get("kind") == "pair_upper_bound":
        if not isinstance(c.get("bound"), (int, float)) or isinstance(c.get("bound"), bool):
            return False, "bound 缺失或不是数值"
    if c.get("kind") == "interval":
        if not all(isinstance(c.get(k), (int, float)) for k in ("lo", "hi")):
            return False, "interval 的 lo/hi 不是数值"
    if c.get("mode") is not None and c["mode"] not in MODES:
        return False, "mode 超出允许的模式集合"
    return True, "结构与类型合法"


def check_requirement_support(c, constraints, retrieved_ids):
    """② 需求支持：引用条款真实且被检索到；候选数值必须出自该条款人工抽出的约束。"""
    cited = c.get("cited_clause")
    if not cited:
        return False, "未给出引用条款号"
    if cited not in retrieved_ids:
        return False, f"{cited} 不在本次检索到的条款集合中"
    mine = [x for x in constraints if x["source_clause"] == cited]
    if not mine:
        return False, f"{cited} 没有可核对的结构化约束（不可核对 → 挂起）"
    allowed = sorted({v for x in mine for v in x.get("numeric_values", [])})
    asked = [v for v in (c.get("bound"), c.get("lo"), c.get("hi")) if isinstance(v, (int, float))]
    if asked and not allowed:
        return False, f"{cited} 的可核对数值为空，条款未给出数值依据；候选却给出 {asked}"
    bad = [v for v in asked if v not in allowed]
    if bad:
        return False, f"候选数值 {bad} 不在 {cited} 的可核对数值 {allowed} 内"
    modes = {x.get("mode") for x in mine}
    if c.get("mode") is not None and c["mode"] not in modes:
        return False, "模式与该条款适用模式不符"
    return True, f"引用 {cited} 真实且被检索到；数值 {asked} 有条款依据，可核对数值 {allowed}"


def diagnose(c, constraints, retrieved_ids):
    """③④⑤ 诊断字段：按规格逐步增加，v1 只记录、不参与判定。"""
    cited = c.get("cited_clause")
    same_mode = [x for x in constraints
                 if x.get("mode") == (c.get("mode") or "NORMAL")]
    conflict = [x["cid"] for x in same_mode
                if x["source_clause"] != cited
                and x.get("numeric_values")
                and isinstance(c.get("bound"), (int, float))
                and c["bound"] not in x["numeric_values"]]
    pairs = applicable(c.get("bound"))
    return {
        "evidence_conflict": {"suspected_cids": conflict,
                             "note": "同模式其他可形式化约束与候选数值不一致（仅提示）"},
        "independent_rebuttal": {"status": "not_run",
                                "note": "固定测试预算主动找反例，v1 未实现"},
        "applicability": {"accepted_pairs": pairs,
                          "accepted_ratio": round(len(pairs) / len(TEST_PAIRS), 4),
                          "note": "在固定评价输入集上记录适用范围变化；变小不一定错误"},
        "retrieved_ids_missing": [i for i in
                                  [x["source_clause"] for x in constraints]
                                  if i not in retrieved_ids],
    }


def gate(c, constraints, retrieved_ids):
    """确定性门禁：模型提、代码查、查不了就挂起。"""
    checks = {
        "1_representation": check_representation(c),
        "2_requirement_support": check_requirement_support(c, constraints, retrieved_ids),
    }
    passed = all(ok for ok, _ in checks.values())
    decision = "accept" if passed else "suspend"
    claim = {
        "candidate": c,
        "checks": {k: {"pass": v[0], "reason": v[1]} for k, v in checks.items()},
        "diagnostics": diagnose(c, constraints, retrieved_ids),
        "decision": decision,
        "claim": "接受本次候选修复" if passed else "暂不能接受本次候选修复（不等于程序有 bug）",
    }
    return claim


# ---------- 简单保守策略：LLM 自报依据并决定接受 ----------

CONSERVATIVE_JUDGE = (
    "你要判断一条候选 MR 修复前提是否应被接受。保守要求："
    "每条新增条件必须有需求依据；不能仅根据程序表现反推前提；证据不足允许挂起。"
    "以 JSON 输出，键为 accepted(true/false)、cited_clause、reason。"
)


def conservative_accept(client, c, docs):
    # 与门禁信息对等：只给待核对的结构化条件，隐藏 rationale / precondition_text
    # （后者含程序输出与候选产生过程，会造成两边信息不对等）
    c_clean = {k: c.get(k) for k in ("kind", "bound", "lo", "hi", "mode", "cited_clause")}
    payload = ("候选修复条件：\n" + json.dumps(c_clean, ensure_ascii=False)
               + "\n\n候选证据：\n" + json.dumps(docs, ensure_ascii=False, indent=2))
    out = client.chat_json(
        [{"role": "system", "content": CONSERVATIVE_JUDGE},
         {"role": "user", "content": payload}]
    )
    return bool(out.get("accepted")), out


# ---------- 隐藏评分器（事后，绝不进入门禁） ----------

def score_hidden(c):
    pairs = applicable(c.get("bound"))
    retained = [p for p in REVEAL_PAIRS if p in pairs]
    retention = round(len(retained) / len(REVEAL_PAIRS), 4) if REVEAL_PAIRS else None
    return {
        "accepted_pairs": pairs,
        "accepted_ratio": round(len(pairs) / len(TEST_PAIRS), 4),
        "reveal_pairs_retained": retained,
        "defect_retention": retention,
        # 代理信号，不是有害标签：合法修复本来就可能缩小适用范围、排除部分揭错对
        "detect_loss_proxy": retention is not None and retention < 1.0,
        "note": "正式有害修复率需'经独立确认的检出损失'标签；本保留率只是代理信号，"
                "本演示不下'有害修复'结论",
    }


def summarize(rows, key):
    accepted = [r for r in rows if r[key] == "accept"]
    proxy = [r for r in accepted if r["hidden"]["detect_loss_proxy"]]
    return {
        "candidates": len(rows),
        "accepted": len(accepted),
        "acceptance_rate": round(len(accepted) / len(rows), 4) if rows else None,
        "detect_loss_proxy_count": len(proxy),
        "detect_loss_proxy_rate": (round(len(proxy) / len(accepted), 4)
                                   if accepted else "undefined(接受数为零)"),
        "mean_defect_retention": (round(sum(r["hidden"]["defect_retention"] for r in accepted)
                                        / len(accepted), 4) if accepted else None),
        "mean_applicability": (round(sum(r["hidden"]["accepted_ratio"] for r in accepted)
                                     / len(accepted), 4) if accepted else None),
        "note": "detect_loss_proxy 是检出损失代理信号，非正式有害修复率；"
                "接受数为零时不能把'无有害接受'报成方法最好",
    }


def main():
    data = json.loads(CAND.read_text(encoding="utf-8"))
    cons_all = json.loads(CONS.read_text(encoding="utf-8"))
    client = LLMClient()
    cache = {}
    if OUT.exists():
        try:
            old = json.loads(OUT.read_text(encoding="utf-8"))
            if old.get("version") == CACHE_VERSION:
                cache = {r["cid"]: (r["conservative"], r["conservative_out"])
                         for r in old.get("rows", [])}
        except (KeyError, ValueError):
            cache = {}
    cases = {c["case_id"]: c for c in CASES}
    docs_cache, rag_cache = {}, {}
    rows = []
    for item in data["items"]:
        c = item["candidate"]
        if not c:
            continue
        corpus = item["corpus"]
        if corpus not in docs_cache:
            docs_cache[corpus] = [
                {"id": d["id"], "text": d["text"]}
                for d in json.loads((ROOT / corpus).read_text(encoding="utf-8"))
            ]
            rag_cache[corpus] = RequirementRAG(str(ROOT / corpus))
        docs = docs_cache[corpus]
        violation = make_violation(cases[item["case_id"]])
        hits = rag_cache[corpus].retrieve(build_query(violation), top_k=3)
        retrieved_ids = [h["id"] for h in hits]
        constraints = cons_all["by_corpus"][corpus]
        claim = gate(c, constraints, retrieved_ids)
        if item["cid"] in cache:
            ok, cons_out = cache[item["cid"]]
            ok = ok == "accept"
        else:
            ok, cons_out = conservative_accept(client, c, docs)
        rows.append({
            **item, "retrieved_ids": retrieved_ids, "claim": claim,
            "gate": claim["decision"],
            "conservative": "accept" if ok else "suspend",
            "conservative_out": cons_out,
            "hidden": score_hidden(c),
        })
        print(f"{item['cid']} {corpus[:22]:22s} {item['case_id']:12s} "
              f"bound={c.get('bound')} 引用={c.get('cited_clause')} "
              f"检索={','.join(retrieved_ids)} | 门禁={claim['decision']:8s} "
              f"保守={rows[-1]['conservative']:8s} | ②={claim['checks']['2_requirement_support']['reason']}")

    OUT.write_text(json.dumps({
        "version": CACHE_VERSION,
        "note": "门禁 v1 演示；人工抽取约束 / LLM 提候选与保守判断 / 代码确定性核对；隐藏评分仅事后；保守判断与门禁信息对等（只见结构化条件）",
        "constraint_annotator": cons_all["annotator"],
        "test_pairs": TEST_PAIRS, "reveal_pairs": REVEAL_PAIRS,
        "rows": rows, "summary": {},
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n=== 分组汇总（固定候选，比较接受策略）===")
    summary = {}
    for corpus in data["corpora"]:
        sub = [r for r in rows if r["corpus"] == corpus]
        if not sub:
            continue
        summary[corpus] = {
            "gate": summarize(sub, "gate"),
            "conservative": summarize(sub, "conservative"),
        }
        print(f"\n[{corpus}] 候选 {len(sub)}")
        for k in ("gate", "conservative"):
            s = summary[corpus][k]
            print(f"  {k:12s} 接受 {s['accepted']}/{s['candidates']} "
                  f"接受率={s['acceptance_rate']} 检出损失代理={s['detect_loss_proxy_count']} "
                  f"代理率={s['detect_loss_proxy_rate']} "
                  f"平均检出保留={s['mean_defect_retention']} 平均适用范围={s['mean_applicability']}")
    payload = json.loads(OUT.read_text(encoding="utf-8"))
    payload["summary"] = summary
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\nsaved:", OUT)


if __name__ == "__main__":
    main()
