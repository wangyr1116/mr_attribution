"""补充对照 S：显式竞争解释 + 与 B2 完全相同的固定证据。

用于区分证据综合（B2 vs S）与证据获取（S vs P）。
不修改 MR-DIAG-V2 冻结文件；作为预先说明的补充对照单独报告。
"""
import json
from pathlib import Path
from llm_client import LLMClient
from mr_diag2_core import public_case, initial_facts, fixed_probes, execute_probe
from mr_diag2_cases import build_test_cases
from run_mr_diag2 import BASE_ROLE, P_PLAN_CONTRACT, ask, PROTOCOL_VERSION

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "mr_diag2_synthesis_rows.json"
rows = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else []
done = {(r["case"], r["round"]) for r in rows}
client = LLMClient()
for rnd in range(1, 3):
    for case in build_test_cases():
        if case["_case_type"] != "main" or (case["case_id"], rnd) in done:
            continue
        print("RUN S", case["case_id"], rnd, flush=True)
        try:
            pub = public_case(case)
            base = "初始材料：\n" + json.dumps(pub, ensure_ascii=False, indent=1)
            facts = initial_facts(case)
            plan = ask(client, P_PLAN_CONTRACT,
                       base + "\n\n第一步工具事实：\n" + json.dumps(facts, ensure_ascii=False, indent=1)
                       + "\n只提出竞争解释；本补充对照不执行你自主选择的动作。", max_tokens=2200)
            probes = []
            for action, prediction in fixed_probes(case):
                probes.append({"prediction_before_execution": prediction,
                               "result": execute_probe(case, action)})
            final_user = (base + "\n\n第一步工具事实：\n" + json.dumps(facts, ensure_ascii=False, indent=1)
                          + "\n\n竞争解释计划：\n" + json.dumps(plan, ensure_ascii=False, indent=1)
                          + "\n\n与 B2 完全相同的固定追加证据（不是你自主选择的）：\n"
                          + json.dumps(probes, ensure_ascii=False, indent=1)
                          + "\n请综合相同证据给出最终诊断。")
            raw = ask(client, BASE_ROLE + "\n本条件先提竞争解释，但追加证据固定，用于评价证据综合。",
                      final_user)
            error = ""
            calls = 2
        except Exception as exc:
            plan, raw, probes = None, {}, []
            error = f"{type(exc).__name__}: {exc}"
            calls = 0
        rows.append({"suite": "synthesis", "case": case["case_id"], "cond": "S", "round": rnd,
                     "protocol": PROTOCOL_VERSION, "case_type": "main", "raw": raw,
                     "plan": plan, "probes": probes, "llm_calls": calls, "error": error})
        OUT.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
        print(" saved", error[:100], flush=True)
print("ROWS", len(rows), "CALLS", sum(r["llm_calls"] for r in rows))
