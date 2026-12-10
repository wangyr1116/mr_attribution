"""MR-DIAG-V2.1 已见案例回归：B2+强化提示 vs B2+结构化证据约束。

不修改 MR-DIAG-V2.0 冻结文件。两个条件使用相同公开材料和固定执行证据；
结构化组额外接受通用、案例无关的证据核验与最多一次纠错。
"""
import argparse
import hashlib
import json
from pathlib import Path

from llm_client import LLMClient
from mr_diag2_core import initial_facts, public_case, fixed_probes, execute_probe
from mr_diag2_cases import build_dev_cases, build_test_cases
from run_mr_diag2 import BASE_ROLE, ask

ROOT = Path(__file__).resolve().parent
PROTOCOL_VERSION = "MR-DIAG-V2.1-REGRESSION"
CONDITIONS = ("B2_PROMPT", "B2_STRUCT")
STATUSES = {"supported", "refuted", "undetermined"}

COMMON_ADDENDUM = """
本补充协议覆盖旧合同中可能混淆的表述，两个新增条件均遵守：
A. mr_side.status 只表示“MR 设计存在有证据支持的缺陷”，不表示“本次 MR 不适用”。
B. 另行输出 mr_precondition：declared 列出 MR 已声明前提，met 表示本次是否满足这些前提。
   已声明但本次未满足的前提属于执行条件问题，不得改写为 missing_precondition。
C. 原始事件 event_id 固定为 ORIGINAL。追加探针只能产生新事件，不能删除、覆盖或改写原始失败步。
D. 每个 explanation_link 必须引用 ORIGINAL 和原始失败步；探针中的新失败不能直接解释原始事件。
E. 定责前核对需求条款、观察事实和未排除解释。需求缺失时用 undetermined，并在 unresolved 说明缺口。
F. 不得为迎合上述规则而挂起：有充分证据支持的程序、MR 或执行问题仍应明确报告。
"""

REGRESSION_CONTRACT = """
在旧输出合同基础上，两个条件都必须增加：
{
  "mr_precondition": {
    "declared": ["MR 原文已声明的前提"],
    "met": "supported|refuted|undetermined",
    "evidence": ["前提重算事实"]
  },
  "original_event": {
    "event_id": "ORIGINAL",
    "observed_mismatch_steps": [整数步号]
  }
}
mr_precondition.met 必须与 violation_verification.applicability_status 一致。
每个 explanation_link 增加 "event_id":"ORIGINAL" 和 "evidence_refs":[证据标识或事实描述]。
mr_side.flaw_type 只允许 missing_precondition|overstrong_relation|none|unknown，不再使用 not_applicable。
original_event.observed_mismatch_steps 必须与 violation_verification.observed_mismatch_steps 完全一致。
"""

STRUCT_CONTRACT = """
本条件的差异不是额外语义提示，而是通用结构化核验：
- 输入含 ORIGINAL、PROBE_1、PROBE_2 的事件分账；它们不是原因标签。
- 每个 supported 原因必须关联 ORIGINAL 中的至少一个实际失败步。
- 程序侧 supported 的 issues 必须能在所给初始/探针需求检查中找到相同 clause、trace、step 的真实违反点。
- 任一轴 undetermined 时，unresolved 必须写清 question、missing_evidence、next_action。
- 系统将只返回结构或证据引用错误；若有错误，你有一次根据错误清单纠正的机会。
"""


def fixed_evidence(case):
    facts = initial_facts(case)
    probes = []
    for action, prediction in fixed_probes(case):
        probes.append({"prediction_before_execution": prediction,
                       "result": execute_probe(case, action)})
    return facts, probes


def event_ledger(facts, probes):
    events = [{"event_id": "ORIGINAL",
               "observed_mismatch_steps": facts["verify_mr"]["observed_mismatch_steps"],
               "mismatch_facts": facts["verify_mr"]["mismatch_facts"]}]
    for idx, probe in enumerate(probes, 1):
        result = probe.get("result") or {}
        pf = result.get("facts") or {}
        verify = pf.get("verify_mr") or {}
        events.append({"event_id": f"PROBE_{idx}",
                       "action": result.get("action"),
                       "observed_mismatch_steps": verify.get("observed_mismatch_steps", []),
                       "mismatch_facts": verify.get("mismatch_facts", [])})
    return events


def evidence_digest(facts, probes):
    blob = json.dumps({"facts": facts, "probes": probes}, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def all_requirement_violations(facts, probes):
    fact_sets = [facts] + [(p.get("result") or {}).get("facts") or {} for p in probes]
    violations = set()
    for fact in fact_sets:
        for key in ("check_source", "check_derived"):
            check = fact.get(key) or {}
            for row in check.get("definite_violations") or []:
                violations.add((row.get("clause"), check.get("trace"), row.get("step")))
    return violations


def _steps(value):
    if not isinstance(value, list):
        return []
    out = []
    for item in value:
        try:
            out.append(int(item))
        except (TypeError, ValueError):
            pass
    return sorted(set(out))


def validate_report(raw, facts, probes):
    """只核验通用证据结构，不读取案例编号、隐藏程序或隐藏真值。"""
    errors = []
    if not isinstance(raw, dict):
        return [{"code": "NOT_OBJECT", "detail": "最终输出不是 JSON 对象"}]
    vv = raw.get("violation_verification") or {}
    original_steps = facts["verify_mr"]["observed_mismatch_steps"]
    if _steps(vv.get("observed_mismatch_steps")) != original_steps:
        errors.append({"code": "ORIGINAL_STEPS_CHANGED",
                       "detail": f"原始失败步必须保持为 {original_steps}"})
    original = raw.get("original_event") or {}
    if original.get("event_id") != "ORIGINAL" or _steps(original.get("observed_mismatch_steps")) != original_steps:
        errors.append({"code": "ORIGINAL_EVENT_INVALID",
                       "detail": "original_event 必须保留 ORIGINAL 及全部原始失败步"})

    pre = raw.get("mr_precondition") or {}
    if pre.get("met") not in STATUSES or pre.get("met") != vv.get("applicability_status"):
        errors.append({"code": "PRECONDITION_STATUS_INCONSISTENT",
                       "detail": "mr_precondition.met 必须存在且与 applicability_status 一致"})
    if not isinstance(pre.get("declared"), list):
        errors.append({"code": "DECLARED_PRECONDITIONS_MISSING",
                       "detail": "declared 必须列出 MR 已声明前提；没有则为空数组"})

    axes = {"program": raw.get("program_side") or {},
            "mr": raw.get("mr_side") or {},
            "execution": raw.get("execution_conditions") or {}}
    for name, obj in axes.items():
        if obj.get("status") not in STATUSES:
            errors.append({"code": "AXIS_STATUS_INVALID", "detail": f"{name} 状态无效"})
    mr = axes["mr"]
    if mr.get("status") == "supported" and mr.get("flaw_type") in {None, "", "none", "unknown", "not_applicable"}:
        errors.append({"code": "MR_DESIGN_FLAW_MISSING",
                       "detail": "MR 设计 supported 时必须给出具体设计缺陷；不适用不属于设计缺陷"})
    declared_text = json.dumps(pre.get("declared"), ensure_ascii=False).lower()
    missing_text = str(mr.get("missing_precondition") or "").lower()
    if (mr.get("status") == "supported" and mr.get("flaw_type") == "missing_precondition"
            and "same_reset" in declared_text
            and any(x in missing_text for x in ("same_reset", "复位", "初始状态"))):
        errors.append({"code": "DECLARED_PRECONDITION_RECLASSIFIED",
                       "detail": "same_reset 已声明；不能把本次未满足它写成 MR 漏写该前提"})

    links = raw.get("explanation_links")
    links = links if isinstance(links, list) else []
    for name, obj in axes.items():
        if obj.get("status") == "supported" and not any(isinstance(x, dict) and x.get("cause") == name for x in links):
            errors.append({"code": "SUPPORTED_CAUSE_UNLINKED",
                           "detail": f"{name} supported 但缺少指向原始失败的 explanation_link"})
        if obj.get("status") == "undetermined":
            unresolved = raw.get("unresolved") if isinstance(raw.get("unresolved"), list) else []
            complete = any(isinstance(x, dict) and all(str(x.get(k) or "").strip()
                           for k in ("question", "missing_evidence", "next_action")) for x in unresolved)
            if not complete:
                errors.append({"code": "UNDETERMINED_WITHOUT_ACTION",
                               "detail": f"{name} undetermined 时必须完整说明未决问题、缺证据和下一步"})
    for link in links:
        if not isinstance(link, dict):
            errors.append({"code": "LINK_NOT_OBJECT", "detail": "explanation_link 必须为对象"})
            continue
        if link.get("event_id") != "ORIGINAL":
            errors.append({"code": "NON_ORIGINAL_LINK", "detail": "原因链接的 event_id 必须为 ORIGINAL"})
        link_steps = _steps(link.get("steps"))
        if not link_steps or not set(link_steps).issubset(set(original_steps)):
            errors.append({"code": "LINK_STEP_OUTSIDE_ORIGINAL",
                           "detail": f"链接步 {link_steps} 必须是非空且属于原始失败步 {original_steps}"})
        if not link.get("evidence_refs"):
            errors.append({"code": "LINK_EVIDENCE_MISSING", "detail": "每个原因链接必须给 evidence_refs"})

    if axes["program"].get("status") == "supported":
        actual = all_requirement_violations(facts, probes)
        cited = set()
        for issue in axes["program"].get("issues") or []:
            if not isinstance(issue, dict):
                continue
            for step in _steps(issue.get("steps")):
                cited.add((issue.get("clause"), issue.get("trace"), step))
        if not cited.intersection(actual):
            errors.append({"code": "PROGRAM_CITATION_NOT_FOUND",
                           "detail": "程序侧 issues 未匹配任何真实 clause+trace+step 需求违反点"})
    return errors


def run_condition(case, cond, client):
    pub = public_case(case)
    facts, probes = fixed_evidence(case)
    digest = evidence_digest(facts, probes)
    base_user = ("初始材料：\n" + json.dumps(pub, ensure_ascii=False, indent=1)
                 + "\n\n固定工具事实：\n" + json.dumps(facts, ensure_ascii=False, indent=1)
                 + "\n\n与原始 B2 相同的固定追加测试：\n" + json.dumps(probes, ensure_ascii=False, indent=1))
    role = BASE_ROLE + COMMON_ADDENDUM + REGRESSION_CONTRACT
    if cond == "B2_PROMPT":
        raw = ask(client, role + "\n本条件只增加以上通用提示，不做自动输出纠错。", base_user)
        return {"raw": raw, "initial_raw": None, "probes": probes, "llm_calls": 1,
                "evidence_sha256": digest, "validation_initial": [],
                "validation_final": [], "repair_used": False}
    if cond != "B2_STRUCT":
        raise ValueError(cond)

    ledger = event_ledger(facts, probes)
    user = (base_user + "\n\n事件分账（仅标识来源，不含原因标签）：\n"
            + json.dumps(ledger, ensure_ascii=False, indent=1))
    initial = ask(client, role + STRUCT_CONTRACT, user)
    errors = validate_report(initial, facts, probes)
    if not errors:
        return {"raw": initial, "initial_raw": initial, "probes": probes, "llm_calls": 1,
                "evidence_sha256": digest, "validation_initial": [],
                "validation_final": [], "repair_used": False}
    repair_user = (user + "\n\n你的上一版输出：\n" + json.dumps(initial, ensure_ascii=False, indent=1)
                   + "\n\n通用核验发现以下问题：\n" + json.dumps(errors, ensure_ascii=False, indent=1)
                   + "\n只纠正这些结构/证据问题；不得虚构新事实。重新输出完整 JSON。")
    repaired = ask(client, role + STRUCT_CONTRACT + "\n现在进行一次且仅一次通用纠错。", repair_user)
    final_errors = validate_report(repaired, facts, probes)
    return {"raw": repaired, "initial_raw": initial, "probes": probes, "llm_calls": 2,
            "evidence_sha256": digest, "validation_initial": errors,
            "validation_final": final_errors, "repair_used": True}


def frozen_files_ok():
    manifest = json.loads((ROOT / "mr_diag2_freeze.json").read_text(encoding="utf-8"))
    return all(hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == digest
               for name, digest in manifest["files"].items())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", choices=["dev", "test"], required=True)
    ap.add_argument("--rounds", type=int, default=1)
    ap.add_argument("--conditions", default=",".join(CONDITIONS))
    ap.add_argument("--cases", default="")
    args = ap.parse_args()
    if args.suite == "test" and not (ROOT / "mr_diag2_regression_freeze.json").exists():
        raise RuntimeError("正式回归前必须先冻结补充协议")
    cases = build_dev_cases() if args.suite == "dev" else build_test_cases()
    if args.suite == "test":
        cases = [c for c in cases if c["_case_type"] == "main"]
    if args.cases:
        keep = set(args.cases.split(","))
        cases = [c for c in cases if c["case_id"] in keep]
    conditions = args.conditions.split(",")
    if any(c not in CONDITIONS for c in conditions):
        raise ValueError(conditions)
    out = ROOT / f"mr_diag2_regression_{args.suite}_rows.json"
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
                    result = {"raw": {}, "initial_raw": None, "probes": [], "llm_calls": 0,
                              "evidence_sha256": "", "validation_initial": [],
                              "validation_final": [], "repair_used": False}
                    error = f"{type(exc).__name__}: {exc}"
                rows.append({"suite": args.suite, "case": case["case_id"], "cond": cond,
                             "round": rnd, "protocol": PROTOCOL_VERSION,
                             "case_type": case["_case_type"], **result, "error": error,
                             "original_v2_files_unchanged": frozen_files_ok()})
                out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
                print(f"  saved calls={result['llm_calls']} error={error[:100]}", flush=True)
    print("ROWS", len(rows), "LLM_CALLS", sum(r["llm_calls"] for r in rows))


if __name__ == "__main__":
    main()
