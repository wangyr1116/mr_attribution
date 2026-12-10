"""冻结 MR-DIAG-V3，正式模型调用前运行；不会修改旧 V2/V2.1 清单。"""
import hashlib
import json
from datetime import datetime
from pathlib import Path

from mr_diag2_cases import build_test_cases
from run_mr_diag3 import CONDITIONS, PROTOCOL_VERSION, fixed_evidence
from run_mr_diag2_regression import evidence_digest
from score_mr_diag3 import negative_control_tests

ROOT = Path(__file__).resolve().parent
FILES = ["run_mr_diag3.py", "score_mr_diag3.py", "freeze_mr_diag3.py"]
ORIGINAL_FILES = [
    "mr_diag2_core.py", "mr_diag2_cases.py", "run_mr_diag2.py", "score_mr_diag2.py",
    "run_mr_diag2_regression.py", "score_mr_diag2_regression.py", "llm_client.py",
]


def digest_file(name):
    return hashlib.sha256((ROOT / name).read_bytes()).hexdigest()


def main():
    for old_manifest in ("mr_diag2_freeze.json", "mr_diag2_regression_freeze.json"):
        old = json.loads((ROOT / old_manifest).read_text(encoding="utf-8"))
        for group_name in ("files", "original_v2_files"):
            for name, expected in (old.get(group_name) or {}).items():
                actual = digest_file(name)
                if actual != expected:
                    raise RuntimeError(f"旧冻结文件已变化：{name}")
    negative = negative_control_tests()
    if not (negative["perfect_all_accepted"] and negative["all_negative_controls_rejected"]):
        raise RuntimeError("V3 离线评分自检未通过，禁止冻结和调用模型")
    cases = [c for c in build_test_cases() if c["_case_type"] == "main"]
    evidence = {}
    for case in cases:
        facts, probes = fixed_evidence(case)
        evidence[case["case_id"]] = evidence_digest(facts, probes)
    manifest = {
        "protocol": PROTOCOL_VERSION,
        "created_at": datetime.now().astimezone().isoformat(),
        "frozen_after": "10个标准答案与6个错误负例离线自检通过；尚未进行任何V3模型调用",
        "files": {name: digest_file(name) for name in FILES},
        "original_files": {name: digest_file(name) for name in ORIGINAL_FILES},
        "cases": [c["case_id"] for c in cases],
        "rounds": 2,
        "conditions": {
            "V3_BASE": "同期V2.1强提示；标准化固定证据；每响应1次调用",
            "V3_MT": "相同证据与提示基础+C/T/R+关系级verdict+逐失配步诊断+证据门槛；每响应1次调用",
        },
        "fixed_evidence_sha256": evidence,
        "model": "deepseek-chat",
        "temperature": 0.1,
        "max_tokens": 5000,
        "planned_successful_calls": 32,
        "primary_audit": "strict_diagnosis_exact：三轴、原始失配、有效反例和原因—步骤集合完全一致",
        "secondary_metrics": [
            "旧冻结diagnosis_exact（追溯用）", "关系级verdict", "逐失配步原因精确匹配",
            "证据门槛", "错误定责与无依据挂起", "两轮稳定性",
        ],
        "no_repair": "两组均无自动纠错；V3验证器只记录合同错误，不追加调用",
        "boundary": "K01-K08均为已见案例；只作最后协议回归，不是独立泛化或统计显著性验证；真实项目收益未评价。",
        "negative_controls": {
            "perfect_answers_accepted": negative["perfect_all_accepted"],
            "wrong_answers_detected": negative["all_negative_controls_rejected"],
            "negative_names": [x["name"] for x in negative["wrong_but_format_legal"]],
        },
    }
    (ROOT / "mr_diag3_freeze.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    print("FROZEN", PROTOCOL_VERSION, "cases", len(cases), "rounds", 2, "planned_calls", 32)
    print("NEGATIVE_CONTROLS", negative["perfect_all_accepted"], negative["all_negative_controls_rejected"])


if __name__ == "__main__":
    main()
