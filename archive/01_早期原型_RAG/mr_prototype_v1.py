"""
最小原型 v1：验证 "反例 → 归因 → 补前提 → 再验证" 核心机制
- 不调真实 LLM、不接真实 RAG/Agent（用 mock + 普通函数模拟）
- 被测 SUT：带限幅（饱和）的控制器
- 候选 MR：单调递增（漏了"限幅未触发"这个前提）
"""

# ---------- 1. 被测系统 SUT：带限幅的控制器 ----------
LIMIT = 10

def controller(x, limit=LIMIT):
    """模拟航空控制器：输出随输入增大，但超过 limit 后被限幅、保持不变。"""
    return min(x, limit)


# ---------- 2. 模拟 RAG：返回写死的需求证据（接口预留，以后换真实检索）----------
def get_requirement_evidence(query):
    """现在返回写死证据；以后把函数内部替换为 FAISS/BM25 真实检索，外部不用改。"""
    return "需求条款：当输入达到限幅上限后，输出保持恒定，不再增大。"


# ---------- 3. MR 检查：单调递增 ----------
def check_monotonic(sut, inputs):
    """检查候选 MR：输入递增时，输出应严格递增。返回 (是否成立, 违反列表, 输出列表)。"""
    outputs = [sut(x) for x in inputs]
    violations = []
    for i in range(1, len(inputs)):
        if outputs[i] <= outputs[i - 1]:  # 没有严格递增 → 违反
            violations.append({
                "index": i,
                "input_a": inputs[i - 1],
                "input_b": inputs[i],
                "output_a": outputs[i - 1],
                "output_b": outputs[i],
            })
    return (len(violations) == 0), violations, outputs


# ---------- 4. 归因：判断违反是 MR 漏前提还是 SUT 真 bug ----------
def attribute(violation, evidence):
    """依据需求证据归因：证据解释了限幅行为 → MR 漏前提；否则暂不确定交工程师。"""
    if "限幅" in evidence and "保持恒定" in evidence:
        return "MR漏前提"
    return "暂不确定"


# ---------- 5. 修复：把漏掉的前提写回 MR ----------
def refine_mr_with_precondition(limit):
    """返回修复后的 MR（带前提），这是本原型要产出的'修复后的 MR 对象'。"""
    return f"前提：输入 < {limit}（限幅未触发）；关系：输入增大，输出严格增大。"


# ---------- 6. 再验证：只在前提成立的范围内检查 ----------
def verify_refined(sut, inputs, limit):
    in_scope = [x for x in inputs if x < limit]  # 前提：限幅未触发
    valid, violations, outputs = check_monotonic(sut, in_scope)
    return valid, in_scope, outputs


# ---------- 主流程（模拟 Agent 编排，以后换 function calling）----------
def main():
    test_inputs = [2, 4, 6, 8, 10, 12, 14]

    print("=== 步骤1：用漏前提的候选 MR 检查 ===")
    valid, violations, outputs = check_monotonic(controller, test_inputs)
    print("输入：", test_inputs)
    print("输出：", outputs)
    print("候选 MR（无前提）成立吗？", valid)

    print("\n=== 步骤2：拿到反例，调 RAG 取证据、归因 ===")
    evidence = get_requirement_evidence(violations[0])
    print("需求证据：", evidence)
    print("归因结论：", attribute(violations[0], evidence))

    print("\n=== 步骤3：补前提，修复 MR ===")
    refined = refine_mr_with_precondition(LIMIT)
    print("修复后的 MR：", refined)

    print("\n=== 步骤4：在前提范围内再验证 ===")
    ok, in_scope, scoped_outputs = verify_refined(controller, test_inputs, LIMIT)
    print("前提范围内的输入：", in_scope)
    print("对应输出：", scoped_outputs)
    print("修复后 MR 成立吗？", ok)

    print("\n结论：限幅反例被正确识别为'前提不成立'，而非 SUT bug；补前提后 MR 在范围内成立。")


if __name__ == "__main__":
    main()
