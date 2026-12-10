"""开发集调通且负例自检通过后，冻结补充回归协议；正式运行后只读校验。"""
import hashlib
import json
from pathlib import Path
from mr_diag2_cases import build_test_cases
from mr_diag2_core import public_case

ROOT = Path(__file__).resolve().parent
FILES = ["run_mr_diag2_regression.py", "score_mr_diag2_regression.py"]
original = json.loads((ROOT / "mr_diag2_freeze.json").read_text(encoding="utf-8"))
assert all(hashlib.sha256((ROOT / f).read_bytes()).hexdigest() == h
           for f, h in original["files"].items())
manifest = {
    "protocol": "MR-DIAG-V2.1-REGRESSION",
    "frozen_after": "D01/D02开发集调通、标准答案与错误负例评分自检；K01-K08均为已见回归案例",
    "files": {f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest() for f in FILES},
    "original_v2_files": original["files"],
    "public_cases": {c["case_id"]: hashlib.sha256(
        json.dumps(public_case(c), ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        for c in build_test_cases() if c["_case_type"] == "main"},
    "conditions": {
        "B2_PROMPT": "原始B2固定证据+通用强化提示；每响应1次调用，无自动纠错",
        "B2_STRUCT": "相同固定证据+相同通用提示+事件分账+通用证据核验；最多1次纠错",
    },
    "boundary": "不宣称新案例泛化；组合机制不做单项归因；不覆盖原MR-DIAG-V2.0正式结果。",
}
(ROOT / "mr_diag2_regression_freeze.json").write_text(
    json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
print(json.dumps(manifest["files"], ensure_ascii=False, indent=1))
print("FROZEN", ROOT / "mr_diag2_regression_freeze.json")
