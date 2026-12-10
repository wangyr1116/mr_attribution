"""
最小原型 v2：真实 RAG + 真实 LLM 的归因闭环
- RAG：从需求条款语料真实检索（TF-IDF + BM25 + RRF），替换 v1 的写死证据
- LLM：用 DeepSeek 做结构化归因（MR漏前提 / 程序缺陷 / 暂不确定）
- 修复：LLM 提候选前提（含可执行阈值），确定性再验证把关，通过才接受
v1 保留，本文件为真实接入版。运行前需在 .env 填好 DEEPSEEK_API_KEY。
"""

import json

from rag import RequirementRAG
from llm_client import LLMClient

# ---------- 被测系统 SUT：带限幅的控制器 ----------
LIMIT = 10


def controller(x, limit=LIMIT):
    return min(x, limit)


# ---------- MR 检查：单调递增（真实逻辑，同 v1）----------
def check_monotonic(sut, inputs):
    outputs = [sut(x) for x in inputs]
    violations = []
    for i in range(1, len(inputs)):
        if outputs[i] <= outputs[i - 1]:
            violations.append(
                {
                    "index": i,
                    "input_a": inputs[i - 1],
                    "input_b": inputs[i],
                    "output_a": outputs[i - 1],
                    "output_b": outputs[i],
                }
            )
    return (len(violations) == 0), violations, outputs


# ---------- 构造聚焦检索 query：只描述异常现象，避免被"单调递增"带偏 ----------
def build_focus_query(violation):
    return (
        f"输出在输入由 {violation['input_a']} 变为 {violation['input_b']} 时，"
        f"保持 {violation['output_a']} 恒定、不再增大，什么条件会导致输出保持不变？"
    )


# ---------- 归因 prompt：让 LLM 输出结构化 JSON ----------
ATTRIBUTION_SYS = (
    "你是航空软件蜕变测试的归因专家。给定一次蜕变关系(MR)违反，以及从需求文档检索到的"
    "候选证据，判断根本原因。决策只能是以下之一：\n"
    "- MR漏前提：证据表明在特定条件下原关系本就不成立，需要给MR补前提；\n"
    "- 程序缺陷：需求要求该关系成立，违反说明被测程序有bug；\n"
    "- 暂不确定：证据不足或互相矛盾，无法判断。\n"
    "只依据给定证据判断，证据未提及的不要臆测。请以JSON格式输出，键为 "
    "decision、evidence_id、reason。"
)


def llm_attribute(client, violation, evidence_items):
    user = (
        "违反详情：\n" + json.dumps(violation, ensure_ascii=False) + "\n\n"
        "候选证据：\n" + json.dumps(evidence_items, ensure_ascii=False, indent=2)
    )
    result = client.chat_json(
        [
            {"role": "system", "content": ATTRIBUTION_SYS},
            {"role": "user", "content": user},
        ]
    )
    return result


# ---------- 修复 prompt：LLM 提候选前提 + 可执行阈值 ----------
REPAIR_SYS = (
    "你是蜕变关系修复专家。已确认该违反属于MR漏前提。请给出应补充的前提条件，"
    "并给出可执行的数值阈值threshold（输入小于该阈值时关系应成立）。"
    "请以JSON格式输出，键为 precondition_text、threshold、rationale。"
)


def llm_propose_repair(client, violation, evidence_items):
    user = (
        "违反详情：\n" + json.dumps(violation, ensure_ascii=False) + "\n\n"
        "相关证据：\n" + json.dumps(evidence_items, ensure_ascii=False, indent=2)
    )
    return client.chat_json(
        [
            {"role": "system", "content": REPAIR_SYS},
            {"role": "user", "content": user},
        ]
    )


# ---------- 确定性再验证：按阈值过滤，只在前提范围内检查 ----------
def verify_with_threshold(sut, inputs, threshold):
    in_scope = [x for x in inputs if x < threshold]
    valid, violations, outputs = check_monotonic(sut, in_scope)
    return valid, in_scope, outputs


def main():
    test_inputs = [2, 4, 6, 8, 10, 12, 14]

    print("=== 步骤1：用漏前提的候选 MR 检查（真实逻辑）===")
    valid, violations, outputs = check_monotonic(controller, test_inputs)
    print("输入：", test_inputs)
    print("输出：", outputs)
    print("候选MR成立吗？", valid)
    violation = violations[0]

    print("\n=== 步骤2：真实 RAG 检索需求证据 ===")
    rag = RequirementRAG("requirements_corpus.json")
    focus_query = build_focus_query(violation)
    print("聚焦检索词：", focus_query)
    evidence = rag.retrieve(focus_query, top_k=3)
    evidence_brief = [{"id": e["id"], "text": e["text"]} for e in evidence]
    for rank, e in enumerate(evidence, start=1):
        print(f"第{rank}名 {e['id']}（RRF={e['rrf_score']:.4f}）：{e['text']}")

    print("\n=== 步骤3：真实 LLM 归因 ===")
    try:
        client = LLMClient()
    except ValueError as exc:
        print("无法启动 LLM：", exc)
        print("请先在 .env 填入 DEEPSEEK_API_KEY 后重跑。RAG 部分已验证可用。")
        return

    attribution = llm_attribute(client, violation, evidence_brief)
    print(json.dumps(attribution, ensure_ascii=False, indent=2))
    decision = attribution.get("decision", "")

    print("\n=== 步骤4：按归因决策分支处理 ===")
    if decision == "MR漏前提":
        proposal = llm_propose_repair(client, violation, evidence_brief)
        print("LLM候选修复：", json.dumps(proposal, ensure_ascii=False, indent=2))

        threshold = float(proposal["threshold"])
        ok, in_scope, scoped_outputs = verify_with_threshold(
            controller, test_inputs, threshold
        )
        print("前提范围内输入：", in_scope)
        print("对应输出：", scoped_outputs)
        if ok:
            print("再验证通过，接受修复后的MR：", proposal["precondition_text"])
        else:
            print("再验证未通过，拒绝该修复并挂起，避免错误前提。")

    elif decision == "程序缺陷":
        print("判定为程序缺陷：上报bug，禁止修改MR，防止缺陷屏蔽。")
    else:
        print("证据不足，挂起并交工程师复核，不擅自修复。")


if __name__ == "__main__":
    main()
