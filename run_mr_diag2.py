"""运行 MR 违反原因诊断 v2：B0 / B1 / B2 / P。

用法：python run_mr_diag2.py --suite dev --rounds 1
     python run_mr_diag2.py --suite test --rounds 2
"""
import argparse
import hashlib
import json
from pathlib import Path

from llm_client import LLMClient
from mr_diag2_core import (initial_facts, public_case, fixed_probes, execute_probe,
                           SUPPORTED, REFUTED, UNDETERMINED)
from mr_diag2_cases import build_dev_cases, build_test_cases

ROOT = Path(__file__).resolve().parent
PROTOCOL_VERSION = "MR-DIAG-V2.0"

OUTPUT_CONTRACT = """
最终只输出一个 JSON 对象，字段如下：
{
  "violation_verification": {
    "status": "supported|refuted|undetermined",
    "observed_mismatch_steps": [整数步号],
    "applicability_status": "supported|refuted|undetermined",
    "valid_counterexample": "supported|refuted|undetermined",
    "evidence": ["可核对的执行事实"]
  },
  "program_side": {
    "status": "supported|refuted|undetermined",
    "issues": [{"clause":"R2/R3/R4/...","trace":"source|derived","steps":[整数],
                "observed":"实际输出","expected":"需求期望"}],
    "evidence": ["条款号+轨迹+步号+输出值"]
  },
  "mr_side": {
    "status": "supported|refuted|undetermined",
    "flaw_type": "missing_precondition|overstrong_relation|not_applicable|none|unknown",
    "missing_precondition": "若主张MR缺前提则具体写出，否则为空字符串",
    "evidence": ["需求条款与失败步骤如何支持该判断"]
  },
  "execution_conditions": {
    "status": "supported|refuted|undetermined",
    "issues": [{"type":"reset|alignment|transform|tolerance|other","detail":"具体问题"}],
    "evidence": ["复位、初始化、对齐或变换事实"]
  },
  "explanation_links": [{"cause":"program|mr|execution","steps":[整数],
                          "claim":"该问题如何解释本次MR输出关系失败"}],
  "excluded_hypotheses": [{"hypothesis":"被排除的竞争解释","reason":"排除依据"}],
  "unresolved": [{"kind":"missing_requirement|missing_execution|ambiguous|none",
                  "question":"尚不能判断什么","missing_evidence":"缺什么",
                  "next_action":"能区分竞争解释的动作或需补充的材料"}],
  "scope_note": "结论适用范围；未发现违反不得写成程序正确"
}

硬性规则：
1. supported/refuted/undetermined 分别表示有证据支持问题存在 / 有证据反驳问题存在 / 当前不能判断。
2. 程序侧没有观察到违反，不自动推出 MR 有错；发现一个程序问题，也不自动推出它解释了本次 MR 违反。
3. 每项 supported 必须给结构化证据；explanation_links 必须落到本次失败步号。无关异常不能作为原因。
4. 证据不足就保留 undetermined，并提出能区分竞争解释的动作；不得编造未执行的结果。
5. 分别判断程序侧、MR侧、执行条件，不强制单选；不提出自动修复。
"""

BASE_ROLE = """你是 MR 违反后的诊断器。任务不是常规代码缺陷定位，也看不到程序源码。
从一条已记录的候选 MR 输出不一致出发，核实它是不是有效反例，再分别诊断程序侧、MR侧和执行条件。
区分“发现一项问题”和“该问题解释了本次 MR 违反”。需求全文较短，已直接给出，不需要假装检索。
""" + OUTPUT_CONTRACT

P_PLAN_CONTRACT = """
先不做最终诊断。只输出 JSON：
{
 "hypotheses": [{"name":"竞争解释","why":"为什么考虑",
                 "support_if":"什么证据支持","refute_if":"什么证据排除"}],
 "actions": [{"action":"common_reset_replay|custom_probe",
              "source_temps":"custom_probe 时给数值数组，否则给[]",
              "delta":"custom_probe 时给数值，否则给原MR位移",
              "purpose":"该动作为何有区分作用",
              "predictions":[{"if_hypothesis":"解释A","expected_observation":"预期观察"},
                             {"if_hypothesis":"解释B","expected_observation":"不同预期"}]}]
}
最多选择 2 个动作。没有区分作用就不选。每个动作执行前必须写至少两个竞争解释下的不同预期；
若确实只有一个可检验解释，也要写“关系保持/关系仍失败”两种可观察结果。
只允许 common_reset_replay 或 custom_probe。custom_probe 的 source_temps 最多 8 步。
"""


def ask(client, system, user, max_tokens=4000):
    return client.chat_json([{"role": "system", "content": system},
                             {"role": "user", "content": user}], max_tokens=max_tokens)


def b1_fixed_report(case):
    """确定性检查+固定模板。绝不从“程序没违反”推出“MR有错”。"""
    f = initial_facts(case)
    v = f["verify_mr"]
    checks = [f["check_source"], f["check_derived"]]
    violations = []
    for check in checks:
        for row in check["definite_violations"]:
            violations.append({"clause": row["clause"], "trace": check["trace"],
                               "steps": [row["step"]], "observed": row["observed"],
                               "expected": "/".join(str(x["expected"]) for x in row["expected_options"])})
    has_undet = any(c["undetermined_steps"] for c in checks)
    program_status = SUPPORTED if violations else (UNDETERMINED if has_undet else REFUTED)
    same_reset = v["same_reset"]
    execution_status = SUPPORTED if same_reset is False else (UNDETERMINED if same_reset is None else REFUTED)
    links = []
    for issue in violations:
        steps = [s for s in issue["steps"] if s in v["observed_mismatch_steps"]]
        if steps:
            links.append({"cause": "program", "steps": steps,
                          "claim": "该需求违反发生在 MR 输出不一致步骤"})
    if execution_status == SUPPORTED and v["observed_mismatch_steps"]:
        links.append({"cause": "execution", "steps": v["observed_mismatch_steps"],
                      "claim": "MR 的相同复位前提未满足，当前记录不是有效反例"})
    unresolved = [{"kind": "ambiguous", "question": "MR 是否语义过强或缺前提不能由固定规则检查器单独判定",
                   "missing_evidence": "需要结合需求解释 MR 的适用域",
                   "next_action": "人工或 LLM 对 MR 与需求条款作语义核验"}]
    if has_undet:
        unresolved.append({"kind": "missing_requirement", "question": "部分步骤缺少可执行期望",
                           "missing_evidence": "需求规则或初始化信息", "next_action": "补需求或复位元数据"})
    return {
        "violation_verification": {"status": v["valid_counterexample"],
            "observed_mismatch_steps": v["observed_mismatch_steps"],
            "applicability_status": v["applicability"],
            "valid_counterexample": v["valid_counterexample"],
            "evidence": ["工具 verify_mr 的结构化前提与输出关系重算"]},
        "program_side": {"status": program_status, "issues": violations,
                         "evidence": ["工具 check_source/check_derived 的逐点结果"]},
        "mr_side": {"status": UNDETERMINED, "flaw_type": "unknown",
                    "missing_precondition": "", "evidence": []},
        "execution_conditions": {"status": execution_status,
            "issues": ([{"type": "reset", "detail": "源与衍生复位/初始状态条件不一致"}]
                       if execution_status == SUPPORTED else []),
            "evidence": ["verify_mr.same_reset"]},
        "explanation_links": links, "excluded_hypotheses": [],
        "unresolved": unresolved,
        "scope_note": "固定模板只报告机械检查事实；未观察到的违反与 MR 语义问题均不作确定结论。",
    }


def normalize_action(raw, case):
    if not isinstance(raw, dict):
        return {"error": "action 不是对象"}
    action = {"action": raw.get("action")}
    if action["action"] == "custom_probe":
        action.update({"source_temps": raw.get("source_temps"), "delta": raw.get("delta")})
    elif action["action"] == "common_reset_replay":
        pass
    else:
        return {"error": "不允许的动作", "raw": raw}
    return action


def run_condition(case, cond, client):
    pub = public_case(case)
    base_user = "初始材料：\n" + json.dumps(pub, ensure_ascii=False, indent=1)
    if cond == "B0":
        raw = ask(client, BASE_ROLE + "\n本条件没有执行工具；只能使用初始材料，不得声称执行过追加测试。",
                  base_user + "\n请给出有边界的诊断。")
        return {"raw": raw, "plan": None, "probes": [], "llm_calls": 1}
    if cond == "B1":
        return {"raw": b1_fixed_report(case), "plan": None, "probes": [], "llm_calls": 0}

    facts = initial_facts(case)
    if cond == "B2":
        probes = []
        for action, prediction in fixed_probes(case):
            result = execute_probe(case, action)
            probes.append({"prediction_before_execution": prediction, "result": result})
        user = (base_user + "\n\n固定流程工具事实：\n" + json.dumps(facts, ensure_ascii=False, indent=1)
                + "\n\n固定追加测试（执行前预测与结果已成对保存）：\n"
                + json.dumps(probes, ensure_ascii=False, indent=1)
                + "\n请综合证据给出最终诊断。追加动作是固定的，不要声称是你自主选择的。")
        raw = ask(client, BASE_ROLE + "\n本条件为固定检查+固定追加测试，LLM 只综合证据。", user)
        return {"raw": raw, "plan": None, "probes": probes, "llm_calls": 1}
    if cond == "P":
        plan_user = (base_user + "\n\n第一步工具核实事实：\n" + json.dumps(facts, ensure_ascii=False, indent=1)
                     + "\n请提出需要核验的竞争解释，并选择最多两个有区分作用的追加动作。")
        plan = ask(client, P_PLAN_CONTRACT, plan_user, max_tokens=2200)
        probes = []
        for raw_action in (plan.get("actions") or [])[:2]:
            action = normalize_action(raw_action, case)
            result = execute_probe(case, action)
            probes.append({"prediction_before_execution": raw_action.get("predictions"),
                           "purpose": raw_action.get("purpose"), "result": result})
        final_user = (base_user + "\n\n第一步工具事实：\n" + json.dumps(facts, ensure_ascii=False, indent=1)
                      + "\n\n先前竞争解释与动作计划：\n" + json.dumps(plan, ensure_ascii=False, indent=1)
                      + "\n\n追加执行结果：\n" + json.dumps(probes, ensure_ascii=False, indent=1)
                      + "\n请更新竞争解释并给出最终诊断；只使用实际返回的执行事实。")
        raw = ask(client, BASE_ROLE + "\n本条件允许你根据竞争解释选择核验动作；工具只返回事实。", final_user)
        return {"raw": raw, "plan": plan, "probes": probes, "llm_calls": 2}
    raise ValueError(cond)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", choices=["dev", "test"], required=True)
    ap.add_argument("--rounds", type=int, default=1)
    ap.add_argument("--conditions", default="B0,B1,B2,P")
    ap.add_argument("--cases", default="")
    args = ap.parse_args()
    cases = build_dev_cases() if args.suite == "dev" else build_test_cases()
    if args.cases:
        keep = set(args.cases.split(","))
        cases = [c for c in cases if c["case_id"] in keep]
    conditions = args.conditions.split(",")
    out = ROOT / f"mr_diag2_{args.suite}_rows.json"
    rows = json.loads(out.read_text(encoding="utf-8")) if out.exists() else []
    done = {(r["case"], r["cond"], r["round"]) for r in rows}
    client = LLMClient()
    for rnd in range(1, args.rounds + 1):
        for case in cases:
            for cond in conditions:
                key = (case["case_id"], cond, rnd)
                if key in done:
                    continue
                print(f"RUN {key}", flush=True)
                try:
                    result = run_condition(case, cond, client)
                    error = ""
                except Exception as exc:
                    result = {"raw": {}, "plan": None, "probes": [], "llm_calls": 0}
                    error = f"{type(exc).__name__}: {exc}"
                rows.append({"suite": args.suite, "case": case["case_id"], "cond": cond,
                             "round": rnd, "protocol": PROTOCOL_VERSION,
                             "case_type": case["_case_type"], **result, "error": error})
                out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
                print(f"  saved error={error[:100]}", flush=True)
    print("ROWS", len(rows), "LLM_CALLS", sum(r["llm_calls"] for r in rows))


if __name__ == "__main__":
    main()
