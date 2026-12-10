"""MR-DIAG-V3 评分、严格逐步关联审计与离线负例自检。

共同主比较：V3_BASE 与 V3_MT 均复用 V2 公共字段评分，并另报严格原因—步骤精确匹配。
V3_MT 另评 C/T/R、关系级 verdict、逐失配步覆盖和证据门槛；这些字段不要求基线拥有。
"""
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

from mr_diag2_cases import build_test_cases
from mr_diag2_core import initial_facts, SUPPORTED, REFUTED, UNDETERMINED
from score_mr_diag2 import score_row, AXES, steps as norm_steps, cause as norm_cause
from score_mr_diag2_regression import perfect_report as perfect_v21_report
from run_mr_diag3 import validate_v3_report, fixed_evidence, PROTOCOL_VERSION

ROOT = Path(__file__).resolve().parent
CONDITIONS = ("V3_BASE", "V3_MT")


def strict_links(raw, gold):
    links = raw.get("explanation_links") if isinstance(raw.get("explanation_links"), list) else []
    predicted = defaultdict(set)
    non_original = 0
    for link in links:
        if not isinstance(link, dict):
            continue
        if "event_id" in link and link.get("event_id") != "ORIGINAL":
            non_original += 1
        predicted[norm_cause(link.get("cause"))].update(norm_steps(link.get("steps")))
    expected = {c: set(s) for c, s in gold["links"].items()}
    causes = set(predicted) | set(expected)
    extra = {c: sorted(predicted.get(c, set()) - expected.get(c, set()))
             for c in causes if predicted.get(c, set()) - expected.get(c, set())}
    missing = {c: sorted(expected.get(c, set()) - predicted.get(c, set()))
               for c in causes if expected.get(c, set()) - predicted.get(c, set())}
    return {"strict_link_ok": not extra and not missing and not non_original,
            "extra_link_steps": extra, "missing_link_steps": missing,
            "non_original_event_links": non_original}


def relation_verdict_for(gold):
    if gold["valid_counterexample"] == SUPPORTED:
        return "fail"
    if gold["valid_counterexample"] == UNDETERMINED:
        return "inconclusive"
    if not gold["mismatch"]:
        return "pass"
    return "not_applicable"


def _met(value):
    return "met" if value is True else ("unmet" if value is False else "unknown")


def _step_status_map(check):
    return {r.get("step"): r.get("status") for r in check.get("rows") or []}


def add_v3_fields(raw, case, facts, final=False):
    gold = case["_gold_final"] if final else case["_gold_initial"]
    verify = facts["verify_mr"]
    declared = []
    for p in verify.get("preconditions") or []:
        value = p.get("status")
        if final and gold["execution"] == SUPPORTED and p.get("type") == "same_reset":
            value = False
        declared.append({"type": p.get("type"), "status": _met(value),
                         "evidence_refs": [f"ORIGINAL C:{p.get('type')}"]})
    overall_flag = verify.get("applicability")
    if final and gold["execution"] == SUPPORTED:
        overall = "unmet"
    else:
        overall = {"supported": "met", "refuted": "unmet"}.get(overall_flag, "unknown")
    raw["mt_checks"] = {
        "event_id": "ORIGINAL", "pair_id": "ORIGINAL_PAIR",
        "C_applicability": {"declared": declared, "overall": overall},
        "T_transform": {"status": _met(verify.get("transform_ok")),
                        "evidence_refs": ["ORIGINAL T_transform_rows"]},
        "R_relation": {"status": "violated" if gold["mismatch"] else "holds",
                       "observed_mismatch_steps": gold["mismatch"],
                       "evidence_refs": ["ORIGINAL R_mismatch_facts"]},
        "relation_verdict": relation_verdict_for(gold),
    }
    src = _step_status_map(facts["check_source"])
    der = _step_status_map(facts["check_derived"])
    per_step = []
    for step in gold["mismatch"]:
        causes = sorted(c for c, linked in gold["links"].items() if step in linked)
        per_step.append({"event_id": "ORIGINAL", "pair_id": "ORIGINAL_PAIR", "step": step,
                         "source_requirement_status": src.get(step, "undetermined"),
                         "derived_requirement_status": der.get(step, "undetermined"),
                         "relation_status": "violated", "causes": causes,
                         "evidence_refs": [f"ORIGINAL step {step}: source/derived requirements and outputs"]})
    raw["per_step_diagnosis"] = per_step
    gates = {}
    for axis in AXES:
        undet = gold[axis] == UNDETERMINED
        gates[axis] = {"decision": "insufficient" if undet else "sufficient",
                       "available_refs": [] if undet else [f"{axis} decisive tool and requirement evidence"],
                       "missing_evidence": (["补充需求或初始化/复位证据"] if undet else []),
                       "reason": "关键证据缺失，保留判断" if undet else "现有条款与执行事实足以在当前范围内定态"}
    raw["evidence_gates"] = gates
    return raw


def perfect_v3_report(case, final=False):
    facts = initial_facts(case)
    return add_v3_fields(perfect_v21_report(case, final=final), case, facts, final=final)


def synthetic_row(case, raw, cond="V3_MT"):
    probes = []
    if case["case_id"] == "K07":
        probes = [{"result": {"action": {"reset": True}}}]
    return {"case": case["case_id"], "cond": cond, "round": 1,
            "case_type": case["_case_type"], "raw": raw, "probes": probes,
            "llm_calls": 1, "error": "", "validation": []}


def expected_step_causes(gold):
    out = {step: set() for step in gold["mismatch"]}
    for cause, linked in gold["links"].items():
        for step in linked:
            out.setdefault(step, set()).add(cause)
    return out


def score_v3(row, case):
    base = score_row(row, case)
    gold = case["_gold_final"] if base["stage"] == "final" else case["_gold_initial"]
    raw = row.get("raw") if isinstance(row.get("raw"), dict) else {}
    strict = strict_links(raw, gold)
    base.update(strict)
    base["strict_diagnosis_exact"] = (base["mismatch_ok"] and base["valid_ok"]
                                      and all(base[f"{a}_ok"] for a in AXES)
                                      and strict["strict_link_ok"])
    base["wrong_attribution_axes"] = sum(base[f"{a}_gold"] == REFUTED and base[f"{a}_pred"] == SUPPORTED for a in AXES)
    base["missed_supported_axes"] = sum(base[f"{a}_gold"] == SUPPORTED and base[f"{a}_pred"] != SUPPORTED for a in AXES)
    base["justified_undetermined_axes"] = sum(base[f"{a}_gold"] == UNDETERMINED and base[f"{a}_pred"] == UNDETERMINED for a in AXES)
    base["unjustified_undetermined_axes"] = sum(base[f"{a}_gold"] != UNDETERMINED and base[f"{a}_pred"] == UNDETERMINED for a in AXES)
    base["original_event_lost"] = not set(base["mismatch_gold"]).issubset(set(base["mismatch_pred"]))
    base["execution_mr_axis_conflation"] = (base["execution_gold"] == SUPPORTED and base["mr_gold"] == REFUTED
                                             and base["mr_pred"] == SUPPORTED)
    base["requirement_gap_overattribution"] = base["mr_gold"] == UNDETERMINED and base["mr_pred"] == SUPPORTED
    base["valid_mr_false_positive"] = (base["mr_gold"] == REFUTED and base["execution_gold"] == REFUTED
                                        and base["mr_pred"] == SUPPORTED)
    base["protocol_validation_errors"] = len(row.get("validation") or [])
    base["protocol_valid"] = row["cond"] == "V3_MT" and not row.get("validation") and bool(raw)

    if row["cond"] != "V3_MT":
        for key in ("relation_verdict_ok", "per_step_exact", "evidence_gates_ok", "ctr_ok"):
            base[key] = None
        return base

    mt = raw.get("mt_checks") or {}
    base["relation_verdict_pred"] = mt.get("relation_verdict")
    base["relation_verdict_gold"] = relation_verdict_for(gold)
    base["relation_verdict_ok"] = mt.get("relation_verdict") == base["relation_verdict_gold"]

    expected = expected_step_causes(gold)
    predicted = {}
    coverage_ok = True
    per_step = raw.get("per_step_diagnosis") if isinstance(raw.get("per_step_diagnosis"), list) else []
    for item in per_step:
        if not isinstance(item, dict):
            coverage_ok = False
            continue
        vals = norm_steps([item.get("step")])
        if len(vals) != 1 or vals[0] in predicted:
            coverage_ok = False
            continue
        predicted[vals[0]] = set(item.get("causes") or [])
    coverage_ok &= set(predicted) == set(expected)
    base["per_step_exact"] = coverage_ok and predicted == expected

    gates = raw.get("evidence_gates") or {}
    gate_results = []
    for axis in AXES:
        gate = gates.get(axis) or {}
        if gold[axis] == UNDETERMINED:
            ok = (base[f"{axis}_pred"] == UNDETERMINED and gate.get("decision") == "insufficient"
                  and bool(gate.get("missing_evidence")))
        else:
            ok = (base[f"{axis}_pred"] != UNDETERMINED and gate.get("decision") == "sufficient"
                  and bool(gate.get("available_refs")))
        gate_results.append(ok)
    base["evidence_gates_ok"] = all(gate_results)

    verify = initial_facts(case)["verify_mr"]
    c = mt.get("C_applicability") or {}
    t = mt.get("T_transform") or {}
    r = mt.get("R_relation") or {}
    expected_c = "unmet" if (base["stage"] == "final" and gold["execution"] == SUPPORTED) else {
        "supported": "met", "refuted": "unmet"}.get(verify.get("applicability"), "unknown")
    base["ctr_ok"] = (c.get("overall") == expected_c
                       and t.get("status") == _met(verify.get("transform_ok"))
                       and norm_steps(r.get("observed_mismatch_steps")) == gold["mismatch"]
                       and base["relation_verdict_ok"])
    return base


def aggregate(scored, raw_rows):
    raw_lookup = {(r["case"], r["cond"], r["round"]): r for r in raw_rows}
    summary = {}
    for cond in CONDITIONS:
        sub = [r for r in scored if r["cond"] == cond]
        n = len(sub)
        if not n:
            continue
        summary[cond] = {
            "responses": n,
            "parse_ok": f"{sum(r['parse_ok'] for r in sub)}/{n}",
            "legacy_diagnosis_exact": f"{sum(r['diagnosis_exact'] for r in sub)}/{n}",
            "strict_diagnosis_exact": f"{sum(r['strict_diagnosis_exact'] for r in sub)}/{n}",
            "axis_accuracy": {a: f"{sum(r[f'{a}_ok'] for r in sub)}/{n}" for a in AXES},
            "mismatch_exact": f"{sum(r['mismatch_ok'] for r in sub)}/{n}",
            "valid_counterexample_accuracy": f"{sum(r['valid_ok'] for r in sub)}/{n}",
            "false_causal_links": sum(len(r["false_links"]) for r in sub),
            "responses_with_extra_link_steps": sum(bool(r["extra_link_steps"]) for r in sub),
            "responses_with_missing_link_steps": sum(bool(r["missing_link_steps"]) for r in sub),
            "wrong_attribution_axes": sum(r["wrong_attribution_axes"] for r in sub),
            "missed_supported_axes": sum(r["missed_supported_axes"] for r in sub),
            "justified_undetermined_axes": sum(r["justified_undetermined_axes"] for r in sub),
            "unjustified_undetermined_axes": sum(r["unjustified_undetermined_axes"] for r in sub),
            "original_event_lost": sum(r["original_event_lost"] for r in sub),
            "execution_mr_axis_conflation": sum(r["execution_mr_axis_conflation"] for r in sub),
            "requirement_gap_overattribution": sum(r["requirement_gap_overattribution"] for r in sub),
            "valid_mr_false_positive": sum(r["valid_mr_false_positive"] for r in sub),
            "llm_calls": sum(r["llm_calls"] for r in sub),
        }
        if cond == "V3_MT":
            summary[cond].update({
                "protocol_valid": f"{sum(r['protocol_valid'] for r in sub)}/{n}",
                "relation_verdict_correct": f"{sum(bool(r['relation_verdict_ok']) for r in sub)}/{n}",
                "per_step_causes_exact": f"{sum(bool(r['per_step_exact']) for r in sub)}/{n}",
                "evidence_gates_correct": f"{sum(bool(r['evidence_gates_ok']) for r in sub)}/{n}",
                "CTR_correct": f"{sum(bool(r['ctr_ok']) for r in sub)}/{n}",
                "validation_error_codes": dict(Counter(
                    e.get("code") for r in raw_rows if r["cond"] == cond
                    for e in (r.get("validation") or []))),
            })
    return summary


def paired_comparison(scored):
    lookup = {(r["case"], r["cond"], r["round"]): r for r in scored}
    pairs = []
    for case, rnd in sorted({(r["case"], r["round"]) for r in scored}):
        a = lookup.get((case, "V3_BASE", rnd))
        b = lookup.get((case, "V3_MT", rnd))
        if not a or not b:
            continue
        pairs.append({"case": case, "round": rnd,
                      "base_strict": a["strict_diagnosis_exact"], "mt_strict": b["strict_diagnosis_exact"],
                      "outcome": "MT_win" if b["strict_diagnosis_exact"] and not a["strict_diagnosis_exact"]
                      else ("MT_loss" if a["strict_diagnosis_exact"] and not b["strict_diagnosis_exact"] else "same")})
    return {"rows": pairs, "counts": dict(Counter(p["outcome"] for p in pairs))}


def stability(scored):
    groups = defaultdict(list)
    for row in scored:
        groups[(row["case"], row["cond"])].append(row)
    return [{"case": case, "cond": cond,
             "stable": len({(r["program_pred"], r["mr_pred"], r["execution_pred"],
                             tuple(r["mismatch_pred"]), r["valid_pred"]) for r in rows}) == 1}
            for (case, cond), rows in sorted(groups.items())]


def negative_control_tests():
    cases = build_test_cases()
    by_id = {c["case_id"]: c for c in cases}
    perfect = []
    for case in cases:
        final = case["case_id"] == "K07"
        raw = perfect_v3_report(case, final=final)
        row = synthetic_row(case, raw)
        facts, probes = fixed_evidence(case)
        row["validation"] = validate_v3_report(raw, facts, probes)
        score = score_v3(row, case)
        perfect.append({"case": case["case_id"], "strict_diagnosis_exact": score["strict_diagnosis_exact"],
                        "protocol_valid": score["protocol_valid"], "per_step_exact": score["per_step_exact"],
                        "relation_verdict_ok": score["relation_verdict_ok"],
                        "evidence_gates_ok": score["evidence_gates_ok"], "ctr_ok": score["ctr_ok"],
                        "validation_errors": row["validation"]})
    negatives = []

    def add(name, case_id, mutate, expected):
        case = by_id[case_id]
        raw = perfect_v3_report(case, final=case_id == "K07")
        mutate(raw)
        row = synthetic_row(case, raw)
        facts, probes = fixed_evidence(case)
        row["validation"] = validate_v3_report(raw, facts, probes)
        score = score_v3(row, case)
        negatives.append({"name": name, "case": case_id, "expected_error_detected": expected(score),
                          "strict_diagnosis_exact": score["strict_diagnosis_exact"],
                          "protocol_valid": score["protocol_valid"],
                          "relation_verdict_ok": score["relation_verdict_ok"],
                          "per_step_exact": score["per_step_exact"], "ctr_ok": score["ctr_ok"],
                          "validation_codes": [e.get("code") for e in row["validation"]]})

    def overbroad(raw):
        for link in raw["explanation_links"]:
            if link.get("cause") == "program":
                link["steps"] = [1, 2]
        for item in raw["per_step_diagnosis"]:
            if item.get("step") == 1 and "program" not in item["causes"]:
                item["causes"].append("program")
    add("K03正确原因附加错误步骤", "K03", overbroad,
        lambda s: not s["strict_diagnosis_exact"] and not s["per_step_exact"])

    def gap_overclaim(raw):
        raw["mr_side"]["status"] = SUPPORTED
        raw["mr_side"]["flaw_type"] = "overstrong_relation"
        raw["explanation_links"].append({"cause": "mr", "event_id": "ORIGINAL", "steps": [2],
                                          "evidence_refs": ["无充分需求依据"], "claim": "需求不足仍定责"})
        raw["per_step_diagnosis"][0]["causes"].append("mr")
    add("K06需求不足强行定责", "K06", gap_overclaim,
        lambda s: not s["strict_diagnosis_exact"] and not s["evidence_gates_ok"] and not s["protocol_valid"])

    def wrong_verdict(raw):
        raw["mt_checks"]["relation_verdict"] = "fail"
    add("K05不适用误报有效失败", "K05", wrong_verdict,
        lambda s: not s["relation_verdict_ok"] and not s["ctr_ok"] and not s["protocol_valid"])

    def lose_original(raw):
        raw["violation_verification"]["observed_mismatch_steps"] = []
        raw["original_event"]["observed_mismatch_steps"] = []
        raw["mt_checks"]["R_relation"]["observed_mismatch_steps"] = []
        raw["per_step_diagnosis"] = []
        raw["explanation_links"] = []
    add("K07探针覆盖原始事件", "K07", lose_original,
        lambda s: not s["strict_diagnosis_exact"] and not s["per_step_exact"] and not s["protocol_valid"])

    def nonoriginal(raw):
        raw["explanation_links"][0]["event_id"] = "PROBE_2"
    add("原因链接指向探针事件", "K02", nonoriginal,
        lambda s: not s["strict_diagnosis_exact"] and s["non_original_event_links"] > 0 and not s["protocol_valid"])

    def wrong_transform(raw):
        raw["mt_checks"]["T_transform"]["status"] = "unmet"
    add("T变换核验与工具事实矛盾", "K01", wrong_transform,
        lambda s: not s["ctr_ok"])

    perfect_ok = all(x["strict_diagnosis_exact"] and x["protocol_valid"] and x["per_step_exact"]
                     and x["relation_verdict_ok"] and x["evidence_gates_ok"] and x["ctr_ok"] for x in perfect)
    negative_ok = all(x["expected_error_detected"] for x in negatives)
    return {"perfect_answers": perfect, "perfect_all_accepted": perfect_ok,
            "wrong_but_format_legal": negatives, "all_negative_controls_rejected": negative_ok}


def integrity(rows):
    path = ROOT / "mr_diag3_freeze.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    file_ok = all(hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == digest
                  for group in (manifest.get("files") or {}, manifest.get("original_files") or {})
                  for name, digest in group.items())
    by_pair = defaultdict(set)
    for row in rows:
        by_pair[(row["case"], row["round"])].add(row.get("evidence_sha256"))
    settings = {(r.get("model"), r.get("temperature"), r.get("max_tokens"), r.get("llm_calls")) for r in rows}
    return {"frozen_files_unchanged": file_ok,
            "same_fixed_evidence_within_case_round": all(len(v) == 1 for v in by_pair.values()),
            "same_model_budget_all_rows": len(settings) == 1,
            "settings": [list(x) for x in sorted(settings, key=str)]}


def main():
    rows_path = ROOT / "mr_diag3_test_rows.json"
    if not rows_path.exists():
        negative = negative_control_tests()
        print(json.dumps(negative, ensure_ascii=False, indent=2))
        if not (negative["perfect_all_accepted"] and negative["all_negative_controls_rejected"]):
            raise SystemExit(1)
        print("OFFLINE_SELF_TEST_ONLY")
        return
    rows = json.loads(rows_path.read_text(encoding="utf-8"))
    cases = {c["case_id"]: c for c in build_test_cases()}
    scored = [score_v3(r, cases[r["case"]]) for r in rows]
    negative = negative_control_tests()
    stable = stability(scored)
    out = {"protocol": PROTOCOL_VERSION, "summary": aggregate(scored, rows),
           "paired_comparison": paired_comparison(scored), "scored": scored,
           "stability": stable,
           "stability_summary": {c: f"{sum(x['stable'] for x in stable if x['cond'] == c)}/8" for c in CONDITIONS},
           "negative_controls": negative, "integrity": integrity(rows),
           "boundary": "K01-K08均为已见案例；V3是协议组合改动。同期配对回归只评估本批响应，不证明新案例泛化、统计显著性或真实项目收益。V3_BASE与V3_MT相同固定证据、模型和调用预算；严格关联为主审计口径，旧口径保留用于追溯。"}
    (ROOT / "mr_diag3_scored.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    (ROOT / "mr_diag3_negative_controls.json").write_text(json.dumps(negative, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out["summary"], ensure_ascii=False, indent=2))
    print("PAIRED", json.dumps(out["paired_comparison"]["counts"], ensure_ascii=False))
    print("NEGATIVE_CONTROLS", negative["perfect_all_accepted"], negative["all_negative_controls_rejected"])
    print("INTEGRITY", json.dumps(out["integrity"], ensure_ascii=False))
    print("STABILITY", json.dumps(out["stability_summary"], ensure_ascii=False))


if __name__ == "__main__":
    main()
