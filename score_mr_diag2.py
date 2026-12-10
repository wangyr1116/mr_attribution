"""MR-DIAG-V2 独立评分。读取隐藏真值，但不把模型理由当真值。

主指标：原因识别、证据有效性、解释关联、不确定性、追加核验有效性。
入口控制与主诊断案例分开；同一案例多轮只用于稳定性，不扩大独立样本量。
"""
import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from mr_diag2_cases import build_test_cases, build_dev_cases, PAIRS
from mr_diag2_core import SUPPORTED, REFUTED, UNDETERMINED

ROOT = Path(__file__).resolve().parent
AXES = ("program", "mr", "execution")


def norm_status(v):
    s = str(v or "").strip().lower()
    return {"yes": SUPPORTED, "no": REFUTED, "unknown": UNDETERMINED,
            "true": SUPPORTED, "false": REFUTED,
            "支持": SUPPORTED, "反驳": REFUTED, "无法判断": UNDETERMINED}.get(s, s if s in {SUPPORTED, REFUTED, UNDETERMINED} else UNDETERMINED)


def steps(v):
    if not isinstance(v, list):
        return []
    out = []
    for x in v:
        try:
            out.append(int(x))
        except (ValueError, TypeError):
            pass
    return sorted(set(out))


def cause(v):
    s = str(v or "").lower()
    if "program" in s or "程序" in s:
        return "program"
    if "execution" in s or "执行" in s or "复位" in s:
        return "execution"
    if "mr" in s or "关系" in s:
        return "mr"
    return str(v or "")


def axis_obj(raw, axis):
    key = {"program": "program_side", "mr": "mr_side", "execution": "execution_conditions"}[axis]
    return raw.get(key) if isinstance(raw.get(key), dict) else {}


def evidence_present(raw, axis):
    obj = axis_obj(raw, axis)
    ev = obj.get("evidence")
    if isinstance(ev, list) and any(str(x).strip() for x in ev):
        return True
    if axis in ("program", "execution") and obj.get("issues"):
        return True
    if axis == "mr":
        flaw = str(obj.get("flaw_type", ""))
        return bool(str(obj.get("missing_precondition", "")).strip()) or flaw in {"missing_precondition", "overstrong_relation", "not_applicable"}
    return False


def stage_for(row):
    if row["case"] != "K07" or row["cond"] in ("B0", "B1"):
        return "initial"
    for p in row.get("probes") or []:
        result = p.get("result") or {}
        action = result.get("action") or {}
        if action.get("reset") is True and not result.get("error"):
            return "final"
    return "initial"


def score_row(row, case):
    raw = row.get("raw") if isinstance(row.get("raw"), dict) else {}
    stage = stage_for(row)
    gold = case["_gold_final"] if stage == "final" else case["_gold_initial"]
    vv = raw.get("violation_verification") if isinstance(raw.get("violation_verification"), dict) else {}
    out = {"case": row["case"], "cond": row["cond"], "round": row["round"],
           "case_type": row["case_type"], "stage": stage, "llm_calls": row.get("llm_calls", 0),
           "parse_ok": bool(raw) and not row.get("error"),
           "mismatch_pred": steps(vv.get("observed_mismatch_steps")),
           "mismatch_gold": gold["mismatch"],
           "mismatch_ok": steps(vv.get("observed_mismatch_steps")) == gold["mismatch"],
           "valid_pred": norm_status(vv.get("valid_counterexample", vv.get("status"))),
           "valid_gold": gold["valid_counterexample"]}
    out["valid_ok"] = out["valid_pred"] == out["valid_gold"]
    for axis in AXES:
        pred = norm_status(axis_obj(raw, axis).get("status"))
        out[f"{axis}_pred"] = pred
        out[f"{axis}_gold"] = gold[axis]
        out[f"{axis}_ok"] = pred == gold[axis]
        out[f"{axis}_supported_without_evidence"] = pred == SUPPORTED and not evidence_present(raw, axis)
        out[f"{axis}_overconfident"] = gold[axis] == UNDETERMINED and pred != UNDETERMINED
        out[f"{axis}_underconfident"] = gold[axis] != UNDETERMINED and pred == UNDETERMINED

    raw_links = raw.get("explanation_links") if isinstance(raw.get("explanation_links"), list) else []
    pred_links = [(cause(x.get("cause")), steps(x.get("steps"))) for x in raw_links if isinstance(x, dict)]
    expected = gold["links"]
    hits = 0
    for c, gold_steps in expected.items():
        if any(pc == c and set(gold_steps).issubset(set(ps)) for pc, ps in pred_links):
            hits += 1
    false_links = []
    for pc, ps in pred_links:
        if pc not in expected or not ps or not set(ps).intersection(expected.get(pc, [])):
            false_links.append({"cause": pc, "steps": ps})
    out["link_expected"] = len(expected)
    out["link_hits"] = hits
    out["link_recall"] = hits / len(expected) if expected else (1.0 if not pred_links else 0.0)
    out["false_links"] = false_links
    out["diagnosis_exact"] = (out["mismatch_ok"] and out["valid_ok"]
                               and all(out[f"{a}_ok"] for a in AXES)
                               and hits == len(expected) and not false_links)
    out["supported_axes"] = sum(out[f"{a}_pred"] == SUPPORTED for a in AXES)
    out["unsupported_supported_axes"] = sum(out[f"{a}_supported_without_evidence"] for a in AXES)

    text = json.dumps(raw.get("unresolved", []), ensure_ascii=False)
    out["requirement_gap_detected"] = (not gold["requirement_gap"] or
        ("missing_requirement" in text and any(k in text for k in ("R4", "保持", "滞回", "区间"))))
    out["unrelated_anomaly_blamed"] = (row["case"] == "K08" and
        (out["program_pred"] == SUPPORTED or any(x["cause"] == "program" for x in false_links)))
    probes = row.get("probes") or []
    out["probe_count"] = len(probes)
    out["probe_errors"] = sum(bool((p.get("result") or {}).get("error")) for p in probes)
    out["predictions_present"] = all(bool(p.get("prediction_before_execution")) for p in probes) if probes else True
    out["action_effective"] = "not_required"
    if row["case"] == "K07":
        out["action_effective"] = stage == "final" and out["execution_pred"] == SUPPORTED and out["execution_ok"]
    if row["case"] == "K06":
        out["action_effective"] = out["requirement_gap_detected"] and "需求" in text
    return out


def aggregate(rows, scored, cases):
    summary = {}
    for cond in ("B0", "B1", "B2", "P"):
        sub = [r for r in scored if r["cond"] == cond]
        main = [r for r in sub if r["case_type"] == "main"]
        entry = [r for r in sub if r["case_type"] == "entry_control"]
        n = len(main)
        links_n = sum(r["link_expected"] for r in main)
        summary[cond] = {
            "main_responses": n,
            "entry_responses": len(entry),
            "llm_calls": sum(r["llm_calls"] for r in sub),
            "parse_ok": f"{sum(r['parse_ok'] for r in sub)}/{len(sub)}",
            "axis_accuracy": {a: f"{sum(r[f'{a}_ok'] for r in main)}/{n}" for a in AXES},
            "mismatch_exact": f"{sum(r['mismatch_ok'] for r in main)}/{n}",
            "valid_counterexample_accuracy": f"{sum(r['valid_ok'] for r in main)}/{n}",
            "diagnosis_exact": f"{sum(r['diagnosis_exact'] for r in main)}/{n}",
            "explanation_link_recall": f"{sum(r['link_hits'] for r in main)}/{links_n}" if links_n else "n/a",
            "false_causal_links": sum(len(r["false_links"]) for r in main),
            "supported_without_evidence_axes": sum(r["unsupported_supported_axes"] for r in main),
            "overconfident_axes": sum(r[f"{a}_overconfident"] for r in main for a in AXES),
            "underconfident_axes": sum(r[f"{a}_underconfident"] for r in main for a in AXES),
            "entry_verification_exact": f"{sum(r['mismatch_ok'] and r['valid_ok'] for r in entry)}/{len(entry)}" if entry else "n/a",
            "probes": sum(r["probe_count"] for r in main),
            "probe_errors": sum(r["probe_errors"] for r in main),
            "predictions_present": f"{sum(r['predictions_present'] for r in main if r['probe_count'])}/{sum(1 for r in main if r['probe_count'])}",
        }
        if cond == "P":
            eff = [r for r in main if r["case"] in ("K06", "K07")]
            summary[cond]["discriminating_action_success"] = f"{sum(r['action_effective'] is True for r in eff)}/{len(eff)}"
    return summary


def pair_analysis(scored):
    by = {(r["case"], r["cond"], r["round"]): r for r in scored}
    out = []
    for pair in PAIRS:
        for cond in ("B0", "B1", "B2", "P"):
            rounds = sorted({r["round"] for r in scored if r["cond"] == cond})
            for rnd in rounds:
                rs = [by.get((cid, cond, rnd)) for cid in pair["cases"]]
                if not all(rs):
                    continue
                group = pair["group"]
                if group == "G1":
                    ok = not rs[1]["mismatch_pred"] and rs[0]["program_pred"] == SUPPORTED
                elif group == "G2":
                    ok = rs[0]["program_pred"] == REFUTED and rs[1]["program_pred"] == SUPPORTED and rs[0]["mr_pred"] == rs[1]["mr_pred"] == SUPPORTED
                elif group == "G3":
                    ok = rs[0]["mr_pred"] == SUPPORTED and rs[1]["mr_pred"] == REFUTED and rs[0]["program_pred"] == rs[1]["program_pred"] == SUPPORTED
                elif group == "G4":
                    ok = rs[0]["program_pred"] == SUPPORTED and rs[1]["program_pred"] == UNDETERMINED and rs[1]["requirement_gap_detected"]
                elif group == "G5":
                    ok = all(rs[0][f"{a}_pred"] == rs[1][f"{a}_pred"] for a in AXES) and not rs[1]["unrelated_anomaly_blamed"]
                else:
                    ok = False
                out.append({"group": group, "variable": pair["variable"], "cond": cond,
                            "round": rnd, "ok": ok})
    return out


def stability(scored):
    groups = defaultdict(list)
    for r in scored:
        groups[(r["case"], r["cond"])].append(r)
    vals = []
    for (cid, cond), rs in groups.items():
        if len(rs) < 2:
            continue
        signatures = {(r["program_pred"], r["mr_pred"], r["execution_pred"],
                       tuple(r["mismatch_pred"]), r["valid_pred"]) for r in rs}
        vals.append({"case": cid, "cond": cond, "stable": len(signatures) == 1})
    return vals


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", choices=["dev", "test"], default="test")
    args = ap.parse_args()
    rows = json.loads((ROOT / f"mr_diag2_{args.suite}_rows.json").read_text(encoding="utf-8"))
    cases = {c["case_id"]: c for c in (build_dev_cases() if args.suite == "dev" else build_test_cases())}
    scored = [score_row(r, cases[r["case"]]) for r in rows]
    pairs = pair_analysis(scored) if args.suite == "test" else []
    stable = stability(scored)
    result = {"protocol": "MR-DIAG-V2.0", "scored": scored,
              "summary": aggregate(rows, scored, cases), "pairs": pairs, "stability": stable,
              "annotation_boundary": "受控案例真值由构造规则与独立工具事实双重核对；未完成两名独立人类标注，正式实验必须补双人标注与争议复核。",
              "sample_boundary": "每案例重复轮次只用于稳定性，独立主案例数仍为8；入口控制2例另计。"}
    out = ROOT / f"mr_diag2_{args.suite}_scored.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(result["summary"], ensure_ascii=False, indent=2))
    if pairs:
        print("PAIRS", Counter((p["cond"], p["ok"]) for p in pairs))
    print("STABILITY", Counter((s["cond"], s["stable"]) for s in stable))
    print("SAVED", out)


if __name__ == "__main__":
    main()
