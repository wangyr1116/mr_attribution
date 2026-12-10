"""开发集调通后冻结 MR-DIAG-V2。正式运行只读校验，不自动更新。"""
import hashlib
import json
from pathlib import Path
from mr_diag2_cases import build_test_cases, build_dev_cases, PAIRS
from mr_diag2_core import public_case

ROOT = Path(__file__).resolve().parent
FILES = ["mr_diag2_core.py", "mr_diag2_cases.py", "run_mr_diag2.py", "score_mr_diag2.py"]
manifest = {
    "protocol": "MR-DIAG-V2.0",
    "frozen_after": "D01/D02 开发集调通；正式 K/N 案例未运行",
    "files": {f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest() for f in FILES},
    "public_cases": {c["case_id"]: hashlib.sha256(json.dumps(public_case(c), ensure_ascii=False, sort_keys=True).encode()).hexdigest()
                     for c in build_test_cases()},
    "hidden_gold": {c["case_id"]: hashlib.sha256(json.dumps({"initial": c["_gold_initial"], "final": c["_gold_final"]}, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
                    for c in build_test_cases()},
    "pairs": PAIRS,
    "model_visibility": "无程序源码、无隐藏程序参数、无案例原因标签",
    "budget": "B0无工具；B1仅初始机械检查；B2固定2探针；P自适应最多2探针",
    "annotation_boundary": "构造真值+独立工具核对，未声称双人独立人类标注",
}
(ROOT / "mr_diag2_freeze.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
print(json.dumps(manifest["files"], indent=1))
print("FROZEN", ROOT / "mr_diag2_freeze.json")
