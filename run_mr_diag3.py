"""MR-DIAG-V3：MT 原生输出协议的最后已见案例配对回归。

旧 V2/V2.1 文件与结果保持只读。V3_BASE 与 V3_MT 使用同一公开材料、
同一固定 B2 工具证据、同一模型预算（每响应一次调用）。唯一处理差异是输出协议：
V3_BASE 使用 V2.1 强提示；V3_MT 增加 C/T/R、逐步诊断与证据充分性门槛。
"""
import argparse
import hashlib
import json
from pathlib import Path

from llm_client import LLMClient
from mr_diag2_cases import build_dev_cases, build_test_cases
from mr_diag2_core import public_case
from run_mr_diag2 import BASE_ROLE, ask
from run_mr_diag2_regression import (
    COMMON_ADDENDUM, REGRESSION_CONTRACT, fixed_evidence, evidence_digest,
    validate_report as validate_v21_report, _steps,
)

ROOT = Path(__file__).resolve().parent
PROTOCOL_VERSION = "MR-DIAG-V3.0-MT"
CONDITIONS = ("V3_BASE", "V3_MT")
STATUSES = {"supported", "refuted", "undetermined"}
RELATION_VERDICTS = {"pass", "fail", "not_applicable", "numerical_tolerance", "inconclusive"}
CHECK_STATUSES = {"met", "unmet", "unknown"}
STEP_REQUIREMENT_STATUSES = {"match", "violation", "undetermined"}
CAUSES = {"program", "mr", "execution"}

V3_MT_CONTRACT = r"""
本条件在旧字段和补充字段之上，增加 MT 原生诊断协议。新增字段如下：
{
  "mt_checks": {
    "event_id": "ORIGINAL",
    "pair_id": "ORIGINAL_PAIR",
    "C_applicability": {
      "declared": [{"type":"same_reset|band_only|same_region|其他原文前提",
                    "status":"met|unmet|unknown", "evidence_refs":["事实标识或描述"]}],
      "overall":"met|unmet|unknown"
    },
    "T_transform": {"status":"met|unmet|unknown", "evidence_refs":["逐步输入变换核对事实"]},
    "R_relation": {"status":"holds|violated|not_evaluable",
                   "observed_mismatch_steps":[整数步号],
                   "evidence_refs":["原始源—衍生输出事实"]},
    "relation_verdict":"pass|fail|not_applicable|numerical_tolerance|inconclusive"
  },
  "per_step_diagnosis": [{
    "event_id":"ORIGINAL", "pair_id":"ORIGINAL_PAIR", "step":整数,
    "source_requirement_status":"match|violation|undetermined",
    "derived_requirement_status":"match|violation|undetermined",
    "relation_status":"holds|violated|not_evaluable",
    "causes":["program|mr|execution；没有已支持原因则为空数组"],
    "evidence_refs":["该步需求、轨迹与MR事实"]
  }],
  "evidence_gates": {
    "program": {"decision":"sufficient|insufficient", "available_refs":["已有证据"],
                "missing_evidence":["缺失证据；没有则为空数组"], "reason":"为何允许定态或必须挂起"},
    "mr": {"decision":"sufficient|insufficient", "available_refs":["已有证据"],
           "missing_evidence":["缺失证据；没有则为空数组"], "reason":"..."},
    "execution": {"decision":"sufficient|insufficient", "available_refs":["已有证据"],
                  "missing_evidence":["缺失证据；没有则为空数组"], "reason":"..."}
  }
}

MT 判定规则：
1. C/T/R 分别表示 MR 已声明适用前提、输入变换执行、输出关系观察。
   C 未满足表示本次不适用，不自动等于 MR 漏写前提；T 执行错误属于生成/执行问题。
2. relation_verdict 是关系级结果，不是程序正确性 verdict：
   - fail：当前证据支持有效反例；
   - pass：可评价步骤上关系保持；
   - not_applicable：前提未满足、变换/对齐无效，原失配不能作为有效反例；
   - numerical_tolerance：差异完全由已声明数值容差解释；
   - inconclusive：关键元数据或证据不足，不能定态。
3. per_step_diagnosis 必须且只需覆盖 ORIGINAL 的每个原始失配步，每步恰好一次。
   工具已核对所有步骤；模型在此解释每个原始失配步。不得用 PROBE 新事件替代。
4. 源输出不是标准答案。source/derived_requirement_status 分别来自各自轨迹的需求核对。
5. 每个 supported 原因必须落到具体 ORIGINAL 步骤；per_step_diagnosis.causes 与 explanation_links 一致。
   某一步没有已支持原因时 causes=[]，不能为了完整而强行归责。

证据充分性门槛不是数值置信度阈值，而是定态前的逻辑准入条件：
6. 某轴 supported：必须有正面证据、可核对引用和指向原始失配步的解释链接。
7. 某轴 refuted：必须有足够材料在当前范围内排除该解释；不能把“没观察到”扩大成全局正确。
8. 某轴 undetermined：对应 gate 必须为 insufficient，并列出 missing_evidence 和下一步；
   supported/refuted 对应 gate 必须为 sufficient，且 available_refs 非空。
9. 需求缺条款时，程序/MR 均不得仅因“没发现程序违反”而定责；但也不能一律挂起，
   有充分条款、轨迹或重放证据时仍须明确 supported/refuted。
"""


def _requirement_rows(check):
    return {"trace": check.get("trace"), "rows": check.get("rows") or [],
            "definite_violations": check.get("definite_violations") or [],
            "undetermined_steps": check.get("undetermined_steps") or []}


def _event_evidence(event_id, pair_id, facts, action=None, prediction=None):
    verify = facts.get("verify_mr") or {}
    out = {
        "event_id": event_id,
        "pair_id": pair_id,
        "action": action,
        "prediction_before_execution": prediction,
        "C_declared_preconditions": verify.get("preconditions") or [],
        "C_applicability_status": verify.get("applicability"),
        "T_transform_ok": verify.get("transform_ok"),
        "T_transform_rows": verify.get("transform_rows") or [],
        "aligned": verify.get("aligned"),
        "same_reset": verify.get("same_reset"),
        "R_output_relation": verify.get("relation"),
        "R_compared_steps": verify.get("compared_steps") or [],
        "R_observed_mismatch_steps": verify.get("observed_mismatch_steps") or [],
        "R_mismatch_facts": verify.get("mismatch_facts") or [],
        "valid_counterexample": verify.get("valid_counterexample"),
        "source_requirement_check": _requirement_rows(facts.get("check_source") or {}),
        "derived_requirement_check": _requirement_rows(facts.get("check_derived") or {}),
    }
    return out


def normalized_mt_evidence(facts, probes):
    """只重排既有事实，不增加案例级原因标签或新执行信息。"""
    events = [_event_evidence("ORIGINAL", "ORIGINAL_PAIR", facts,
                              action="recorded_source_followup_execution")]
    for idx, probe in enumerate(probes, 1):
        result = probe.get("result") or {}
        events.append(_event_evidence(
            f"PROBE_{idx}", f"PROBE_PAIR_{idx}", result.get("facts") or {},
            action=result.get("action"),
            prediction=probe.get("prediction_before_execution")))
    return {"event_accounting": "ORIGINAL 与 PROBE 分账；探针只能新增证据",
            "events": events}


def validate_v3_report(raw, facts, probes):
    """通用合同核验，不读取案例编号、隐藏程序或隐藏真值；不做自动纠错。"""
    errors = list(validate_v21_report(raw, facts, probes))
    if not isinstance(raw, dict):
        return errors
    original_steps = facts["verify_mr"]["observed_mismatch_steps"]
    mt = raw.get("mt_checks") or {}
    if mt.get("event_id") != "ORIGINAL" or mt.get("pair_id") != "ORIGINAL_PAIR":
        errors.append({"code": "MT_PAIR_INVALID", "detail": "mt_checks 必须指向 ORIGINAL/ORIGINAL_PAIR"})
    if mt.get("relation_verdict") not in RELATION_VERDICTS:
        errors.append({"code": "RELATION_VERDICT_INVALID", "detail": "缺少合法关系级 verdict"})
    c = mt.get("C_applicability") or {}
    if c.get("overall") not in CHECK_STATUSES or not isinstance(c.get("declared"), list):
        errors.append({"code": "C_CHECK_INVALID", "detail": "C_applicability 必须列 declared 和 overall"})
    else:
        for item in c.get("declared") or []:
            if not isinstance(item, dict) or item.get("status") not in CHECK_STATUSES or not item.get("evidence_refs"):
                errors.append({"code": "C_ITEM_INVALID", "detail": "每个已声明前提必须有 met/unmet/unknown 和证据引用"})
    t = mt.get("T_transform") or {}
    if t.get("status") not in CHECK_STATUSES or not t.get("evidence_refs"):
        errors.append({"code": "T_CHECK_INVALID", "detail": "T_transform 必须有状态和证据引用"})
    r = mt.get("R_relation") or {}
    if r.get("status") not in {"holds", "violated", "not_evaluable"}:
        errors.append({"code": "R_CHECK_INVALID", "detail": "R_relation 状态无效"})
    if _steps(r.get("observed_mismatch_steps")) != original_steps:
        errors.append({"code": "R_ORIGINAL_STEPS_CHANGED", "detail": "R_relation 必须保留原始失配步"})

    vv = raw.get("violation_verification") or {}
    verdict = mt.get("relation_verdict")
    valid = vv.get("valid_counterexample", vv.get("status"))
    expected_verdict = None
    if valid == "supported":
        expected_verdict = "fail"
    elif valid == "undetermined":
        expected_verdict = "inconclusive"
    elif valid == "refuted":
        if not original_steps:
            expected_verdict = "pass"
        elif vv.get("applicability_status") == "refuted" or (raw.get("execution_conditions") or {}).get("status") == "supported":
            expected_verdict = "not_applicable"
    if expected_verdict and verdict != expected_verdict:
        errors.append({"code": "VERDICT_COUNTEREXAMPLE_INCONSISTENT",
                       "detail": f"valid_counterexample={valid} 时 verdict 应为 {expected_verdict}"})

    per_step = raw.get("per_step_diagnosis")
    per_step = per_step if isinstance(per_step, list) else []
    step_values = []
    for item in per_step:
        if not isinstance(item, dict):
            errors.append({"code": "STEP_NOT_OBJECT", "detail": "per_step_diagnosis 必须为对象数组"})
            continue
        vals = _steps([item.get("step")])
        step_values.extend(vals)
        if item.get("event_id") != "ORIGINAL" or item.get("pair_id") != "ORIGINAL_PAIR":
            errors.append({"code": "STEP_EVENT_INVALID", "detail": "逐步诊断必须引用 ORIGINAL_PAIR"})
        if item.get("source_requirement_status") not in STEP_REQUIREMENT_STATUSES:
            errors.append({"code": "SOURCE_STEP_STATUS_INVALID", "detail": "源轨迹逐步需求状态无效"})
        if item.get("derived_requirement_status") not in STEP_REQUIREMENT_STATUSES:
            errors.append({"code": "DERIVED_STEP_STATUS_INVALID", "detail": "衍生轨迹逐步需求状态无效"})
        if item.get("relation_status") not in {"holds", "violated", "not_evaluable"}:
            errors.append({"code": "STEP_RELATION_INVALID", "detail": "逐步关系状态无效"})
        causes = item.get("causes")
        if not isinstance(causes, list) or any(x not in CAUSES for x in causes):
            errors.append({"code": "STEP_CAUSES_INVALID", "detail": "causes 只能含 program/mr/execution"})
        if not item.get("evidence_refs"):
            errors.append({"code": "STEP_EVIDENCE_MISSING", "detail": "每个原始失配步必须给证据引用"})
    if sorted(step_values) != sorted(original_steps) or len(step_values) != len(set(step_values)):
        errors.append({"code": "STEP_COVERAGE_INVALID",
                       "detail": f"per_step_diagnosis 必须恰好覆盖原始失配步 {original_steps}"})

    axes = {"program": raw.get("program_side") or {},
            "mr": raw.get("mr_side") or {},
            "execution": raw.get("execution_conditions") or {}}
    gates = raw.get("evidence_gates") or {}
    for axis, obj in axes.items():
        gate = gates.get(axis) or {}
        if gate.get("decision") not in {"sufficient", "insufficient"}:
            errors.append({"code": "EVIDENCE_GATE_MISSING", "detail": f"{axis} 缺证据门槛"})
            continue
        if obj.get("status") == "undetermined":
            if gate.get("decision") != "insufficient" or not gate.get("missing_evidence"):
                errors.append({"code": "UNDETERMINED_GATE_INVALID",
                               "detail": f"{axis} undetermined 必须 insufficient 且列缺失证据"})
        else:
            if gate.get("decision") != "sufficient" or not gate.get("available_refs"):
                errors.append({"code": "DECIDED_GATE_INVALID",
                               "detail": f"{axis} 定态必须 sufficient 且列已有证据"})
        if not str(gate.get("reason") or "").strip():
            errors.append({"code": "GATE_REASON_MISSING", "detail": f"{axis} 缺门槛理由"})
    return errors


def run_condition(case, cond, client):
    facts, probes = fixed_evidence(case)
    evidence = normalized_mt_evidence(facts, probes)
    digest = evidence_digest(facts, probes)
    user = ("公开初始材料：\n" + json.dumps(public_case(case), ensure_ascii=False, indent=1)
            + "\n\n标准化 MT 工具证据（两组完全相同；只重排既有固定B2事实）：\n"
            + json.dumps(evidence, ensure_ascii=False, indent=1))
    if cond == "V3_BASE":
        role = BASE_ROLE + COMMON_ADDENDUM + REGRESSION_CONTRACT + "\n本组是同批强提示对照，不增加 V3 MT 字段。"
        raw = ask(client, role, user, max_tokens=5000)
        validation = []
    elif cond == "V3_MT":
        role = BASE_ROLE + COMMON_ADDENDUM + REGRESSION_CONTRACT + V3_MT_CONTRACT
        raw = ask(client, role, user, max_tokens=5000)
        validation = validate_v3_report(raw, facts, probes)
    else:
        raise ValueError(cond)
    return {"raw": raw, "probes": probes, "llm_calls": 1,
            "evidence_sha256": digest, "validation": validation,
            "model": client.model, "temperature": 0.1, "max_tokens": 5000}


def frozen_files_ok():
    path = ROOT / "mr_diag3_freeze.json"
    if not path.exists():
        return False
    manifest = json.loads(path.read_text(encoding="utf-8"))
    groups = [manifest.get("files") or {}, manifest.get("original_files") or {}]
    return all(hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == digest
               for group in groups for name, digest in group.items())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", choices=["dev", "test"], required=True)
    ap.add_argument("--rounds", type=int, default=1)
    ap.add_argument("--conditions", default=",".join(CONDITIONS))
    ap.add_argument("--cases", default="")
    args = ap.parse_args()
    if args.suite == "test" and not frozen_files_ok():
        raise RuntimeError("正式V3回归前必须冻结协议，且所有冻结文件哈希必须一致")
    cases = build_dev_cases() if args.suite == "dev" else build_test_cases()
    if args.suite == "test":
        cases = [c for c in cases if c["_case_type"] == "main"]
    if args.cases:
        keep = set(args.cases.split(","))
        cases = [c for c in cases if c["case_id"] in keep]
    conditions = args.conditions.split(",")
    if any(c not in CONDITIONS for c in conditions):
        raise ValueError(conditions)
    out = ROOT / f"mr_diag3_{args.suite}_rows.json"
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
                    result = {"raw": {}, "probes": [], "llm_calls": 0,
                              "evidence_sha256": "", "validation": [],
                              "model": getattr(client, "model", ""), "temperature": 0.1,
                              "max_tokens": 5000}
                    error = f"{type(exc).__name__}: {exc}"
                rows.append({"suite": args.suite, "case": case["case_id"], "cond": cond,
                             "round": rnd, "protocol": PROTOCOL_VERSION,
                             "case_type": case["_case_type"], **result, "error": error,
                             "original_files_unchanged": frozen_files_ok() if args.suite == "test" else None})
                out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
                print(f"  saved calls={result['llm_calls']} validation={len(result['validation'])} error={error[:100]}", flush=True)
    print("ROWS", len(rows), "LLM_CALLS", sum(r["llm_calls"] for r in rows))


if __name__ == "__main__":
    main()
