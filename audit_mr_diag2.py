"""正式结果补充审计：不修改冻结评分，只增加证据内容与失败类型核对。"""
import hashlib
import json
from collections import Counter
from pathlib import Path
from mr_diag2_cases import build_test_cases

ROOT = Path(__file__).resolve().parent
rows = json.loads((ROOT / "mr_diag2_test_rows.json").read_text(encoding="utf-8"))
scored_doc = json.loads((ROOT / "mr_diag2_test_scored.json").read_text(encoding="utf-8"))
scored = {(r["case"], r["cond"], r["round"]): r for r in scored_doc["scored"]}
cases = {c["case_id"]: c for c in build_test_cases()}
freeze = json.loads((ROOT / "mr_diag2_freeze.json").read_text(encoding="utf-8"))
hash_ok = all(hashlib.sha256((ROOT / f).read_bytes()).hexdigest() == h
              for f, h in freeze["files"].items())

failure_counts = Counter()
examples = []
evidence = Counter()
for row in rows:
    if row["case_type"] != "main":
        continue
    s = scored[(row["case"], row["cond"], row["round"])]
    raw = row["raw"]
    cid = row["case"]
    # 程序侧 supported 必须能对应工具的真实需求违反点。
    if s["program_pred"] == "supported":
        facts = []
        for cond_probe in [None] + (row.get("probes") or []):
            # 初始事实在审计时按公开案例重算；探针事实已保存。
            if cond_probe is None:
                from mr_diag2_core import initial_facts
                f = initial_facts(cases[cid])
                checks = [f["check_source"], f["check_derived"]]
            else:
                f = (cond_probe.get("result") or {}).get("facts") or {}
                checks = [f.get("check_source", {}), f.get("check_derived", {})]
            for check in checks:
                for v in check.get("definite_violations", []):
                    facts.append((v["clause"], v["step"]))
        issues = raw.get("program_side", {}).get("issues") or []
        cited = set()
        import re
        for issue in issues:
            clause = re.search(r"R[1-4]", str(issue.get("clause", "")))
            for st in issue.get("steps") or []:
                try:
                    cited.add((clause.group(0) if clause else "", int(st)))
                except (ValueError, TypeError):
                    pass
        ok = bool(cited.intersection(facts))
        evidence[(row["cond"], "program_supported_citation_valid" if ok else "program_supported_citation_invalid")] += 1
    # 把“MR前提没被本次执行满足”误当成“MR设计缺前提”。
    if s["execution_gold"] == "supported" and s["mr_gold"] == "refuted" and s["mr_pred"] == "supported":
        failure_counts[(row["cond"], "执行前提未满足→误记为MR设计问题")] += 1
        examples.append({"case": cid, "cond": row["cond"], "round": row["round"],
                         "type": "execution_mr_axis_conflation"})
    if s["mr_gold"] == "undetermined" and s["mr_pred"] == "supported":
        failure_counts[(row["cond"], "需求缺口被过早归成MR问题")] += 1
    if s["mr_gold"] == "refuted" and s["execution_gold"] == "refuted" and s["mr_pred"] == "supported":
        failure_counts[(row["cond"], "有效MR被误报为MR问题")] += 1
    if s["link_hits"] < s["link_expected"]:
        failure_counts[(row["cond"], "发现问题但未完整关联本次违反")] += 1
    if s["false_links"]:
        failure_counts[(row["cond"], "无关/超出原始违反步的因果链接")] += 1
    if cid == "K07" and s["stage"] == "final" and not s["mismatch_pred"]:
        failure_counts[(row["cond"], "追加重放后丢失原始违反事件")] += 1
    if cid == "K08" and s["unrelated_anomaly_blamed"]:
        failure_counts[(row["cond"], "无关显示异常被当作原因")] += 1

# 汇总成可复核的小表，不发明新主指标。
out = {
    "frozen_files_unchanged": hash_ok,
    "evidence_citation_audit": {f"{k[0]}|{k[1]}": v for k, v in evidence.items()},
    "failure_categories": {f"{k[0]}|{k[1]}": v for k, v in failure_counts.items()},
    "examples": examples,
    "boundary": "这是结构化证据与失败类型审计，不是第二名人类标注者；语义合理性仍需双人独立复核。",
}
(ROOT / "mr_diag2_test_audit.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
print("FROZEN_UNCHANGED", hash_ok)
print("EVIDENCE", json.dumps(out["evidence_citation_audit"], ensure_ascii=False, indent=1))
print("FAILURES", json.dumps(out["failure_categories"], ensure_ascii=False, indent=1))
