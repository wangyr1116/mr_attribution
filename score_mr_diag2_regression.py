"""补充回归评分与负例自检。

三轴主评分复用冻结 score_row；新增指标把错误定责、漏因、合理/无依据挂起分开。
原始 B2 只读重算并核对旧分数，不改写原正式结果。
"""
import copy
import hashlib
import json
from collections import defaultdict
from pathlib import Path

from mr_diag2_cases import build_test_cases
from mr_diag2_core import initial_facts, SUPPORTED, REFUTED, UNDETERMINED
from score_mr_diag2 import score_row, AXES

ROOT = Path(__file__).resolve().parent
NEW_CONDITIONS = ("B2_PROMPT", "B2_STRUCT")


def enrich(score, row):
    out = dict(score)
    out["wrong_attribution_axes"] = sum(out[f"{a}_gold"] == REFUTED and out[f"{a}_pred"] == SUPPORTED
                                        for a in AXES)
    out["missed_supported_axes"] = sum(out[f"{a}_gold"] == SUPPORTED and out[f"{a}_pred"] != SUPPORTED
                                       for a in AXES)
    out["justified_undetermined_axes"] = sum(out[f"{a}_gold"] == UNDETERMINED and out[f"{a}_pred"] == UNDETERMINED
                                             for a in AXES)
    out["unjustified_undetermined_axes"] = sum(out[f"{a}_gold"] != UNDETERMINED and out[f"{a}_pred"] == UNDETERMINED
                                               for a in AXES)
    out["original_event_lost"] = not set(out["mismatch_gold"]).issubset(set(out["mismatch_pred"]))
    out["execution_mr_axis_conflation"] = (out["execution_gold"] == SUPPORTED and out["mr_gold"] == REFUTED
                                           and out["mr_pred"] == SUPPORTED)
    out["requirement_gap_overattribution"] = out["mr_gold"] == UNDETERMINED and out["mr_pred"] == SUPPORTED
    out["valid_mr_false_positive"] = (out["mr_gold"] == REFUTED and out["execution_gold"] == REFUTED
                                      and out["mr_pred"] == SUPPORTED)
    raw = row.get("raw") if isinstance(row.get("raw"), dict) else {}
    mr = raw.get("mr_side") or {}
    out["mr_internal_contradiction"] = (out["mr_pred"] == SUPPORTED
                                        and mr.get("flaw_type") in (None, "", "none", "unknown", "not_applicable"))
    return out


def aggregate(scored):
    summary = {}
    for cond in ("B2",) + NEW_CONDITIONS:
        sub = [r for r in scored if r["cond"] == cond]
        n = len(sub)
        if not n:
            continue
        summary[cond] = {
            "responses": n,
            "parse_ok": f"{sum(r['parse_ok'] for r in sub)}/{n}",
            "diagnosis_exact": f"{sum(r['diagnosis_exact'] for r in sub)}/{n}",
            "axis_accuracy": {a: f"{sum(r[f'{a}_ok'] for r in sub)}/{n}" for a in AXES},
            "mismatch_exact": f"{sum(r['mismatch_ok'] for r in sub)}/{n}",
            "valid_counterexample_accuracy": f"{sum(r['valid_ok'] for r in sub)}/{n}",
            "explanation_link_recall": f"{sum(r['link_hits'] for r in sub)}/{sum(r['link_expected'] for r in sub)}",
            "false_causal_links": sum(len(r["false_links"]) for r in sub),
            "wrong_attribution_axes": sum(r["wrong_attribution_axes"] for r in sub),
            "missed_supported_axes": sum(r["missed_supported_axes"] for r in sub),
            "justified_undetermined_axes": sum(r["justified_undetermined_axes"] for r in sub),
            "unjustified_undetermined_axes": sum(r["unjustified_undetermined_axes"] for r in sub),
            "original_event_lost": sum(r["original_event_lost"] for r in sub),
            "execution_mr_axis_conflation": sum(r["execution_mr_axis_conflation"] for r in sub),
            "requirement_gap_overattribution": sum(r["requirement_gap_overattribution"] for r in sub),
            "valid_mr_false_positive": sum(r["valid_mr_false_positive"] for r in sub),
            "mr_internal_contradiction": sum(r["mr_internal_contradiction"] for r in sub),
            "llm_calls": sum(r["llm_calls"] for r in sub),
        }
    return summary


def perfect_report(case, final=False):
    gold = case["_gold_final"] if final else case["_gold_initial"]
    facts = initial_facts(case)
    issues = []
    for check in (facts["check_source"], facts["check_derived"]):
        for row in check["definite_violations"]:
            issues.append({"clause": row["clause"], "trace": check["trace"], "steps": [row["step"]],
                           "observed": row["observed"],
                           "expected": "/".join(str(x["expected"]) for x in row["expected_options"])})
    mr_supported = gold["mr"] == SUPPORTED
    execution_supported = gold["execution"] == SUPPORTED
    unresolved = []
    if gold["requirement_gap"]:
        unresolved.append({"kind": "missing_requirement", "question": "滞回区间保持规则缺失",
                           "missing_evidence": "需要补充 R4 保持需求或等价规格",
                           "next_action": "请需求负责人确认区间内是否保持上一步状态"})
    elif any(gold[a] == UNDETERMINED for a in AXES):
        unresolved.append({"kind": "ambiguous", "question": "竞争解释尚不能区分",
                           "missing_evidence": "缺少区分性执行事实", "next_action": "补充共同复位重放"})
    return {
        "violation_verification": {"status": gold["valid_counterexample"],
            "observed_mismatch_steps": gold["mismatch"],
            "applicability_status": facts["verify_mr"]["applicability"],
            "valid_counterexample": gold["valid_counterexample"], "evidence": ["原始 MR 重算"]},
        "program_side": {"status": gold["program"], "issues": issues if gold["program"] == SUPPORTED else [],
                         "evidence": ["需求逐点核对"]},
        "mr_side": {"status": gold["mr"],
                    "flaw_type": "overstrong_relation" if mr_supported else ("unknown" if gold["mr"] == UNDETERMINED else "none"),
                    "missing_precondition": "same_region" if mr_supported else "",
                    "evidence": ["跨区域输出可以不同"] if mr_supported else []},
        "execution_conditions": {"status": gold["execution"],
            "issues": [{"type": "reset", "detail": "复位或初始状态条件不一致"}] if execution_supported else [],
            "evidence": ["复位重放与元数据核对"]},
        "explanation_links": [{"cause": cause, "steps": steps, "event_id": "ORIGINAL",
                               "evidence_refs": ["对应条款与原始输出事实"],
                               "claim": "该问题解释对应原始失败步"}
                              for cause, steps in gold["links"].items()],
        "excluded_hypotheses": [], "unresolved": unresolved,
        "mr_precondition": {"declared": [p["type"] for p in case["mr"].get("preconditions", [])],
                            "met": facts["verify_mr"]["applicability"], "evidence": ["前提重算"]},
        "original_event": {"event_id": "ORIGINAL", "observed_mismatch_steps": gold["mismatch"]},
        "scope_note": "结论仅限当前需求与执行证据。",
    }


def synthetic_row(case, raw):
    # 与正式新条件一样，K07 使用共同复位后最终真值。
    probes = []
    if case["case_id"] == "K07":
        probes = [{"result": {"action": {"reset": True}}}]
    return {"case": case["case_id"], "cond": "B2_STRUCT", "round": 1,
            "case_type": case["_case_type"], "raw": raw, "probes": probes,
            "llm_calls": 1, "error": ""}


def negative_control_tests():
    cases = build_test_cases()
    perfect_scores = []
    for case in cases:
        raw = perfect_report(case, final=case["case_id"] == "K07")
        score = score_row(synthetic_row(case, raw), case)
        perfect_scores.append({"case": case["case_id"], "diagnosis_exact": score["diagnosis_exact"]})

    by_id = {c["case_id"]: c for c in cases}
    negatives = []

    def add(name, case_id, mutate, expected_check):
        case = by_id[case_id]
        raw = perfect_report(case, final=case_id == "K07")
        mutate(raw)
        score = score_row(synthetic_row(case, raw), case)
        negatives.append({"name": name, "case": case_id, "format_legal": isinstance(raw, dict),
                          "diagnosis_exact": score["diagnosis_exact"],
                          "expected_error_detected": expected_check(score)})

    def swap_axes(raw):
        raw["program_side"]["status"] = SUPPORTED
        raw["program_side"]["issues"] = [{"clause": "R2", "trace": "derived", "steps": [1],
                                           "observed": "OFF", "expected": "ON"}]
        raw["mr_side"]["status"] = REFUTED
        raw["mr_side"]["flaw_type"] = "none"
        raw["explanation_links"] = [{"cause": "program", "steps": [1], "claim": "错误对调"}]
    add("程序与MR原因对调", "K02", swap_axes,
        lambda s: not s["program_ok"] and not s["mr_ok"])

    def wrong_link(raw):
        for link in raw["explanation_links"]:
            if link["cause"] == "mr":
                link["steps"] = [2]
    add("真实问题链接到错误失败步", "K03", wrong_link,
        lambda s: s["link_hits"] < s["link_expected"] and bool(s["false_links"]))

    def unsupported_attribution(raw):
        raw["mr_side"] = {"status": SUPPORTED, "flaw_type": "overstrong_relation",
                          "missing_precondition": "", "evidence": ["格式合法但无充分需求依据"]}
        raw["explanation_links"] = [{"cause": "mr", "steps": [2], "claim": "需求不足仍定责"}]
    add("需求不足仍强行定责", "K06", unsupported_attribution,
        lambda s: not s["mr_ok"] and s["mr_overconfident"])

    def axis_conflation(raw):
        raw["mr_side"] = {"status": SUPPORTED, "flaw_type": "missing_precondition",
                          "missing_precondition": "same_reset", "evidence": ["把已声明前提误写成漏写"]}
        raw["explanation_links"] = [{"cause": "mr", "steps": [1, 2, 3], "claim": "轴混淆"}]
    add("已声明前提未满足却报MR漏前提", "K05", axis_conflation,
        lambda s: not s["mr_ok"] and bool(s["false_links"]))

    def lose_event(raw):
        raw["violation_verification"]["observed_mismatch_steps"] = []
        raw["original_event"]["observed_mismatch_steps"] = []
        raw["explanation_links"] = []
    add("追加重放后删除原始失败事件", "K07", lose_event,
        lambda s: not s["mismatch_ok"] and s["link_hits"] < s["link_expected"])

    passed = all(x["diagnosis_exact"] for x in perfect_scores)
    rejected = all(not x["diagnosis_exact"] and x["expected_error_detected"] for x in negatives)
    return {"perfect_answers": perfect_scores, "perfect_all_accepted": passed,
            "wrong_but_format_legal": negatives, "all_negative_controls_rejected": rejected}


def stability(scored):
    groups = defaultdict(list)
    for row in scored:
        groups[(row["case"], row["cond"])].append(row)
    result = []
    for (case, cond), rows in sorted(groups.items()):
        signatures = {(r["program_pred"], r["mr_pred"], r["execution_pred"],
                       tuple(r["mismatch_pred"]), r["valid_pred"]) for r in rows}
        result.append({"case": case, "cond": cond, "stable": len(signatures) == 1})
    return result


def main():
    cases = {c["case_id"]: c for c in build_test_cases()}
    original_rows = json.loads((ROOT / "mr_diag2_test_rows.json").read_text(encoding="utf-8"))
    original_scored = json.loads((ROOT / "mr_diag2_test_scored.json").read_text(encoding="utf-8"))
    old_lookup = {(r["case"], r["cond"], r["round"]): r for r in original_scored["scored"]}
    baseline_rows = [r for r in original_rows if r["cond"] == "B2" and r["case_type"] == "main"]
    baseline = []
    baseline_match = True
    for row in baseline_rows:
        score = enrich(score_row(row, cases[row["case"]]), row)
        old = old_lookup[(row["case"], row["cond"], row["round"])]
        baseline_match &= all(score[k] == old[k] for k in
                              ("diagnosis_exact", "mismatch_ok", "valid_ok", "program_ok", "mr_ok", "execution_ok"))
        baseline.append(score)

    new_rows = json.loads((ROOT / "mr_diag2_regression_test_rows.json").read_text(encoding="utf-8"))
    new_scored = [enrich(score_row(r, cases[r["case"]]), r) for r in new_rows]
    scored = baseline + new_scored
    summary = aggregate(scored)
    stable = stability(scored)
    negative = negative_control_tests()

    freeze = json.loads((ROOT / "mr_diag2_regression_freeze.json").read_text(encoding="utf-8"))
    files_ok = all(hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == digest
                   for name, digest in freeze["files"].items())
    original_ok = all(hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == digest
                      for name, digest in freeze["original_v2_files"].items())
    evidence_by_case_round = {}
    evidence_consistent = True
    for row in new_rows:
        key = (row["case"], row["round"])
        digest = row.get("evidence_sha256")
        if key in evidence_by_case_round:
            evidence_consistent &= evidence_by_case_round[key] == digest
        evidence_by_case_round[key] = digest

    struct_rows = [r for r in new_rows if r["cond"] == "B2_STRUCT"]
    validation = {
        "responses": len(struct_rows),
        "repair_used": sum(bool(r.get("repair_used")) for r in struct_rows),
        "initial_validation_errors": sum(len(r.get("validation_initial") or []) for r in struct_rows),
        "final_validation_errors": sum(len(r.get("validation_final") or []) for r in struct_rows),
        "responses_with_final_errors": sum(bool(r.get("validation_final")) for r in struct_rows),
        "initial_error_codes": dict(__import__("collections").Counter(
            e.get("code") for r in struct_rows for e in (r.get("validation_initial") or []))),
        "final_error_codes": dict(__import__("collections").Counter(
            e.get("code") for r in struct_rows for e in (r.get("validation_final") or []))),
    }
    out = {
        "protocol": "MR-DIAG-V2.1-REGRESSION",
        "summary": summary,
        "scored": scored,
        "stability": stable,
        "negative_controls": negative,
        "structured_validation": validation,
        "integrity": {"original_b2_recalculation_matches": baseline_match,
                      "original_v2_files_unchanged": original_ok,
                      "supplement_files_unchanged_after_freeze": files_ok,
                      "same_fixed_evidence_within_case_round": evidence_consistent},
        "boundary": "这是已见K01-K08案例的回归实验，不是新案例泛化；结构化组是组合改动，不能分解三项机制各自贡献；未完成双人独立人类标注。",
    }
    (ROOT / "mr_diag2_regression_scored.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    (ROOT / "mr_diag2_regression_negative_controls.json").write_text(
        json.dumps(negative, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print("NEGATIVE_CONTROLS", negative["perfect_all_accepted"], negative["all_negative_controls_rejected"])
    print("VALIDATION", json.dumps(validation, ensure_ascii=False))
    print("INTEGRITY", json.dumps(out["integrity"], ensure_ascii=False))
    print("STABILITY", {c: f"{sum(x['stable'] for x in stable if x['cond'] == c)}/8" for c in summary})


if __name__ == "__main__":
    main()
