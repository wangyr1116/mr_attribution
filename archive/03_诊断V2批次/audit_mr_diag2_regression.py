"""补充回归的严格关联与证据引用审计；不改写冻结评分。

冻结 score_row 允许“正确步骤+额外步骤”的链接。本审计另报严格口径：
同一原因的所有原始事件链接取步号并集，必须与隐藏真值的原因-步骤集合完全一致。
"""
import copy
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

from mr_diag2_cases import build_test_cases
from mr_diag2_core import initial_facts
from score_mr_diag2_regression import perfect_report, synthetic_row
from score_mr_diag2 import score_row
from run_mr_diag2_regression import all_requirement_violations, fixed_evidence, _steps

ROOT = Path(__file__).resolve().parent


def strict_link_audit(raw, gold):
    links = raw.get("explanation_links") if isinstance(raw.get("explanation_links"), list) else []
    predicted = defaultdict(set)
    non_original = 0
    for link in links:
        if not isinstance(link, dict):
            continue
        cause = link.get("cause")
        # 旧 B2 合同没有 event_id 字段；严格步骤比较时把缺省视为原始事件。
        # 新增两条件若显式填成探针事件，仍单独计数。
        if "event_id" in link and link.get("event_id") != "ORIGINAL":
            non_original += 1
        predicted[cause].update(_steps(link.get("steps")))
    expected = {cause: set(steps) for cause, steps in gold["links"].items()}
    causes = set(predicted) | set(expected)
    extra = {cause: sorted(predicted.get(cause, set()) - expected.get(cause, set()))
             for cause in causes if predicted.get(cause, set()) - expected.get(cause, set())}
    missing = {cause: sorted(expected.get(cause, set()) - predicted.get(cause, set()))
               for cause in causes if expected.get(cause, set()) - predicted.get(cause, set())}
    return {"strict_link_ok": not extra and not missing and not non_original,
            "extra_link_steps": extra, "missing_link_steps": missing,
            "non_original_event_links": non_original}


def citation_audit(raw, facts, probes):
    program = raw.get("program_side") or {}
    if program.get("status") != "supported":
        return "not_applicable"
    actual = all_requirement_violations(facts, probes)
    cited = set()
    for issue in program.get("issues") or []:
        if not isinstance(issue, dict):
            continue
        for step in _steps(issue.get("steps")):
            cited.add((issue.get("clause"), issue.get("trace"), step))
    return "valid" if cited.intersection(actual) else "invalid"


def overbroad_link_control():
    case = next(c for c in build_test_cases() if c["case_id"] == "K03")
    raw = perfect_report(case)
    for link in raw["explanation_links"]:
        if link["cause"] == "program":
            link["steps"] = [1, 2]  # 正确第2步之外混入无关第1步
    frozen_score = score_row(synthetic_row(case, raw), case)
    strict = strict_link_audit(raw, case["_gold_initial"])
    return {"case": "K03", "mutation": "程序链接由[2]改为[1,2]",
            "frozen_diagnosis_exact": frozen_score["diagnosis_exact"],
            "strict_link_ok": strict["strict_link_ok"],
            "extra_link_steps": strict["extra_link_steps"],
            "detected_by_strict_audit": not strict["strict_link_ok"]}


def main():
    cases = {c["case_id"]: c for c in build_test_cases()}
    old_rows = json.loads((ROOT / "mr_diag2_test_rows.json").read_text(encoding="utf-8"))
    baseline = [r for r in old_rows if r["cond"] == "B2" and r["case_type"] == "main"]
    new_rows = json.loads((ROOT / "mr_diag2_regression_test_rows.json").read_text(encoding="utf-8"))
    rows = baseline + new_rows
    scored_doc = json.loads((ROOT / "mr_diag2_regression_scored.json").read_text(encoding="utf-8"))
    scores = {(r["case"], r["cond"], r["round"]): r for r in scored_doc["scored"]}
    audited = []
    citations = Counter()
    for row in rows:
        key = (row["case"], row["cond"], row["round"])
        score = scores[key]
        case = cases[row["case"]]
        gold = case["_gold_final"] if score["stage"] == "final" else case["_gold_initial"]
        strict = strict_link_audit(row["raw"], gold)
        strict_exact = (score["mismatch_ok"] and score["valid_ok"]
                        and all(score[f"{a}_ok"] for a in ("program", "mr", "execution"))
                        and strict["strict_link_ok"])
        facts, probes = fixed_evidence(case)
        citation = citation_audit(row["raw"], facts, probes)
        citations[(row["cond"], citation)] += 1
        audited.append({"case": row["case"], "cond": row["cond"], "round": row["round"],
                        "frozen_diagnosis_exact": score["diagnosis_exact"],
                        "strict_diagnosis_exact": strict_exact,
                        "program_citation": citation, **strict})
    summary = {}
    for cond in ("B2", "B2_PROMPT", "B2_STRUCT"):
        sub = [r for r in audited if r["cond"] == cond]
        summary[cond] = {
            "frozen_diagnosis_exact": f"{sum(r['frozen_diagnosis_exact'] for r in sub)}/{len(sub)}",
            "strict_diagnosis_exact": f"{sum(r['strict_diagnosis_exact'] for r in sub)}/{len(sub)}",
            "responses_with_extra_link_steps": sum(bool(r["extra_link_steps"]) for r in sub),
            "responses_with_missing_link_steps": sum(bool(r["missing_link_steps"]) for r in sub),
            "non_original_event_links": sum(r["non_original_event_links"] for r in sub),
            "program_supported_citation_valid": sum(r["program_citation"] == "valid" for r in sub),
            "program_supported_citation_invalid": sum(r["program_citation"] == "invalid" for r in sub),
        }
    freeze = json.loads((ROOT / "mr_diag2_regression_freeze.json").read_text(encoding="utf-8"))
    integrity = {
        "original_files": all(hashlib.sha256((ROOT / f).read_bytes()).hexdigest() == h
                              for f, h in freeze["original_v2_files"].items()),
        "supplement_files": all(hashlib.sha256((ROOT / f).read_bytes()).hexdigest() == h
                                for f, h in freeze["files"].items()),
    }
    out = {"summary": summary, "audited": audited,
           "overbroad_link_negative_control": overbroad_link_control(),
           "citation_counts": {f"{k[0]}|{k[1]}": v for k, v in citations.items()},
           "integrity": integrity,
           "boundary": "严格关联是冻结评分之外的敏感性审计，保留原口径以便比较；不据此改写原正式实验。语义证据仍需独立人工标注。"}
    (ROOT / "mr_diag2_regression_audit.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print("OVERBROAD_CONTROL", json.dumps(out["overbroad_link_negative_control"], ensure_ascii=False))
    print("INTEGRITY", integrity)


if __name__ == "__main__":
    main()
