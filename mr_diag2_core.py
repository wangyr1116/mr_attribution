"""MR 违反后的原因诊断原型 v2。

工具只计算可核对事实，不返回案例级原因标签。
模型看不到程序源码或隐藏真值，只能看到需求、MR、轨迹和工具事实。
"""
from copy import deepcopy

SUPPORTED = "supported"
REFUTED = "refuted"
UNDETERMINED = "undetermined"
STATUSES = {SUPPORTED, REFUTED, UNDETERMINED}


def region(spec, temp):
    rules = spec["rules"]
    if temp >= rules["high"]:
        return "high"
    if temp <= rules["low"]:
        return "low"
    return "band"


def spec_expected_options(spec, temps, reset, initial_state):
    """按公开需求推演期望输出；初始化或规则不足时保留多种可能。"""
    rules = spec["rules"]
    initials = [rules["reset_state"]] if reset else ([initial_state] if initial_state else ["OFF", "ON"])
    options = []
    for init in initials:
        state = init
        rows = []
        for idx, temp in enumerate(temps, 1):
            if temp >= rules["high"]:
                expected, clause = "ON", "R2"
            elif temp <= rules["low"]:
                expected, clause = "OFF", "R3"
            elif rules.get("hold_present", True):
                expected, clause = state, "R4"
            else:
                expected, clause = None, "R4-missing"
            rows.append({"step": idx, "temp": temp, "input_state": state,
                         "expected": expected, "clause": clause})
            if expected is not None:
                state = expected
        options.append({"initial_state": init, "rows": rows})
    return options


def run_program(program, temps, reset, initial_state):
    """隐藏的被测程序执行接口。program 永不进入模型上下文。"""
    state = program["reset_state"] if reset else initial_state
    outputs = []
    for temp in temps:
        output_override = None
        if temp >= program["high"]:
            state = "ON"
        elif temp <= program["low"]:
            state = "OFF"
        else:
            hold = program.get("hold", "hold")
            if hold == "hold":
                pass
            elif hold == "on":
                state = "ON"
            elif hold == "off":
                state = "OFF"
            elif hold == "spike":
                if temp == program.get("spike_temp"):
                    output_override = "ON"  # 单步瞬态异常，不改变后续内部状态
            else:
                raise ValueError(hold)
        if temp == program.get("dropout_temp"):
            state = "OFF"
        outputs.append(output_override if output_override is not None else state)
    return outputs


_PUBLIC_UNSET = object()


def make_trace(program, temps, reset, initial_state, public_reset=_PUBLIC_UNSET, public_initial=_PUBLIC_UNSET):
    """实际执行与公开日志分开；公开日志可缺少复位元数据。"""
    outputs = run_program(program, temps, reset, initial_state)
    return {
        "temps": list(temps),
        "reset": reset if public_reset is _PUBLIC_UNSET else public_reset,
        "initial_state": (initial_state if public_initial is _PUBLIC_UNSET else public_initial),
        "outputs": outputs,
    }


def _status_from_flags(flags):
    if any(v is False for v in flags):
        return REFUTED
    if any(v is None for v in flags):
        return UNDETERMINED
    return SUPPORTED


def verify_mr(spec, mr, source, derived):
    """重算变换、结构化前提、轨迹对齐和输出关系，不作语义归因。"""
    n = len(source["temps"])
    aligned = n == len(derived["temps"]) and n == len(source["outputs"]) and n == len(derived["outputs"])
    delta = mr["transform"].get("delta")
    transform_rows = []
    for i in range(min(n, len(derived["temps"]))):
        expected = source["temps"][i] + delta
        transform_rows.append({"step": i + 1, "source": source["temps"][i],
                               "derived": derived["temps"][i], "expected_derived": expected,
                               "match": derived["temps"][i] == expected})
    transform_ok = aligned and all(x["match"] for x in transform_rows)

    if source["reset"] is None or derived["reset"] is None:
        same_reset = None
    elif source["reset"] != derived["reset"]:
        same_reset = False
    elif source["reset"]:
        same_reset = True
    elif source["initial_state"] and derived["initial_state"]:
        same_reset = source["initial_state"] == derived["initial_state"]
    else:
        same_reset = None

    preconditions = []
    compared_steps = list(range(1, n + 1)) if aligned else []
    for pre in mr.get("preconditions", []):
        kind = pre["type"]
        if kind == "same_reset":
            value = same_reset
            detail = "两次执行复位/初始状态条件一致"
        elif kind == "band_only":
            value = all(region(spec, t) == "band"
                        for t in source["temps"] + derived["temps"])
            detail = "源与衍生轨迹所有温度均位于滞回区间"
        elif kind == "same_region":
            mask = [region(spec, a) == region(spec, b)
                    for a, b in zip(source["temps"], derived["temps"])]
            compared_steps = [i + 1 for i, ok in enumerate(mask) if ok]
            value = bool(compared_steps)
            detail = "仅比较源/衍生输入处于同一需求区域的步骤"
        else:
            raise ValueError(kind)
        preconditions.append({"type": kind, "status": value, "detail": detail})

    mismatch_steps = [i for i in compared_steps
                      if source["outputs"][i - 1] != derived["outputs"][i - 1]] if aligned else []
    applicability = _status_from_flags([p["status"] for p in preconditions]) if preconditions else SUPPORTED
    if not aligned or not transform_ok:
        applicability = REFUTED
    if mismatch_steps and applicability == SUPPORTED:
        valid = SUPPORTED
    elif not mismatch_steps or applicability == REFUTED:
        valid = REFUTED
    else:
        valid = UNDETERMINED
    return {
        "aligned": aligned,
        "transform_ok": transform_ok,
        "transform_rows": transform_rows,
        "same_reset": same_reset,
        "preconditions": preconditions,
        "compared_steps": compared_steps,
        "observed_mismatch_steps": mismatch_steps,
        "mismatch_facts": [{"step": i, "source_output": source["outputs"][i - 1],
                            "derived_output": derived["outputs"][i - 1]} for i in mismatch_steps],
        "applicability": applicability,
        "valid_counterexample": valid,
        "relation": mr["output_relation"],
    }


def check_requirements(spec, trace_name, trace):
    """模块通用需求检查器；只依据公开形式化规则，不读隐藏程序。"""
    options = spec_expected_options(spec, trace["temps"], trace["reset"], trace["initial_state"])
    rows = []
    for step, observed in enumerate(trace["outputs"], 1):
        candidates = []
        for option in options:
            row = option["rows"][step - 1]
            candidates.append({"initial_state": option["initial_state"], **row})
        nonnull = [c for c in candidates if c["expected"] is not None]
        if len(nonnull) < len(candidates):
            status = UNDETERMINED
        elif nonnull and all(c["expected"] == observed for c in nonnull):
            status = "match"
        elif nonnull and all(c["expected"] != observed for c in nonnull):
            status = "violation"
        else:
            status = UNDETERMINED
        base = candidates[0]
        rows.append({"trace": trace_name, "step": step, "temp": base["temp"],
                     "observed": observed, "status": status,
                     "clause": base["clause"],
                     "expected_options": [{"initial_state": c["initial_state"],
                                           "expected": c["expected"]} for c in candidates]})
    return {"trace": trace_name, "rows": rows,
            "definite_violations": [r for r in rows if r["status"] == "violation"],
            "undetermined_steps": [r["step"] for r in rows if r["status"] == UNDETERMINED]}


def initial_facts(case):
    spec, mr = case["spec"], case["mr"]
    source, derived = case["source"], case["derived"]
    return {
        "scope": "只重算 MR 前提/关系与公开需求规则；不包含原因标签或程序源码。",
        "verify_mr": verify_mr(spec, mr, source, derived),
        "check_source": check_requirements(spec, "source", source),
        "check_derived": check_requirements(spec, "derived", derived),
    }


def execute_probe(case, action):
    """执行追加重放/探测。action 只含公开输入，不含隐藏缺陷信息。"""
    if action.get("action") == "common_reset_replay":
        temps = case["source"]["temps"]
        delta = case["mr"]["transform"]["delta"]
    elif action.get("action") == "custom_probe":
        temps = action.get("source_temps")
        delta = action.get("delta")
        if not isinstance(temps, list) or not temps or not all(isinstance(x, (int, float)) for x in temps):
            return {"error": "custom_probe 需要非空数值 source_temps"}
        if not isinstance(delta, (int, float)):
            return {"error": "custom_probe 需要数值 delta"}
        if len(temps) > 8:
            return {"error": "单个探针最多 8 步"}
    else:
        return {"error": "未知 action；只允许 common_reset_replay 或 custom_probe"}
    derived_temps = [x + delta for x in temps]
    program = case["_program"]
    source = make_trace(program, temps, True, program["reset_state"])
    derived = make_trace(program, derived_temps, True, program["reset_state"])
    probe_case = {"spec": case["spec"], "mr": case["mr"], "source": source, "derived": derived}
    return {"action": {"action": action.get("action"), "source_temps": temps, "delta": delta,
                       "reset": True, "initial_state": program["reset_state"]},
            "source": source, "derived": derived, "facts": initial_facts(probe_case)}


def fixed_probes(case):
    """B2 固定预算：原轨迹共同复位重放 + 固定跨区域输入。与案例标签无关。"""
    return [
        ({"action": "common_reset_replay"},
         "若原违反由复位差异造成，共同复位后关系应恢复；若程序/MR本身有问题，差异应按相同机制保留。"),
        ({"action": "custom_probe", "source_temps": [70, 75, 85],
          "delta": case["mr"]["transform"]["delta"]},
         "若 MR 只在同区域成立，跨阈值步骤应暴露关系过强；若程序有需求违反，需求检查应在相应步骤报出。"),
    ]


def public_case(case):
    """严格白名单，防止隐藏程序、真值或案例答案泄漏。"""
    return deepcopy({k: case[k] for k in
                     ("case_id", "module", "spec", "mr", "source", "derived", "logs", "tool_scope")})


def assert_no_truth_leak(case):
    import json
    blob = json.dumps(public_case(case), ensure_ascii=False)
    for forbidden in ("_program", "_gold", "dropout_temp", "spike_temp", "true_cause", "hold_spike"):
        assert forbidden not in blob, (case["case_id"], forbidden)
