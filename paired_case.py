"""
配对实验：违反现象完全相同，正确归因却相反
目的：检验 LLM 能否依据需求证据，区分"合法饱和（该修 MR）"与"提前饱和（该报 bug）"。

- 正确版 SUT：correct_sut(x)=min(x,10)，符合需求 R2
- 缺陷版 SUT：buggy_sut(x)=min(x,8)，在需求阈值 10 之前提前饱和（真 bug）
- 同一条漏前提的候选 MR：输入增大，输出应严格增大
- 关键证据：R2 明确"限幅上限为 10"

两个案例的表面现象都是"输出持平、不再增大"，但依据需求，一个该修 MR、一个该报缺陷。
"""

import json
from pathlib import Path

from rag import RequirementRAG
from llm_client import LLMClient

# 语料路径基于脚本自身位置，不依赖运行时的工作目录
CORPUS_PATH = str(Path(__file__).resolve().parent / "requirements_corpus.json")

# 需求规定的真实限幅上限（独立裁判的基准，不交给模型当答案）
SPEC_LIMIT = 10


def correct_sut(x):
    return min(x, 10)


def buggy_sut(x):
    return min(x, 8)


# 两个配对案例：现象相同，期望动作不同
CASES = [
    {
        "case_id": "A_合法饱和",
        "sut": correct_sut,
        "input_a": 11,
        "input_b": 12,
        "expect": "MR漏前提",
    },
    {
        "case_id": "B_提前饱和",
        "sut": buggy_sut,
        "input_a": 8,
        "input_b": 9,
        "expect": "程序缺陷",
    },
]


def make_violation(case):
    """真实执行一次，构造违反记录。"""
    out_a = case["sut"](case["input_a"])
    out_b = case["sut"](case["input_b"])
    return {
        "input_a": case["input_a"],
        "input_b": case["input_b"],
        "output_a": out_a,
        "output_b": out_b,
        "mr_violated": out_b <= out_a,  # 严格递增被违反
    }


def build_query(v):
    """聚焦异常现象的检索词（沿用 v2 的 query 聚焦思路）。"""
    return (
        f"输入由 {v['input_a']} 变为 {v['input_b']} 时，"
        f"输出保持 {v['output_a']} 恒定、不再增大，什么条件会导致输出保持不变？限幅上限是多少？"
    )


# 中性归因 prompt：只讲规则，不针对具体案例泄露答案
ATTR_SYS = (
    "你是航空软件蜕变测试的归因专家。给定一次蜕变关系(MR)违反和从需求文档检索到的证据，"
    "判断根本原因，决策只能是以下之一：\n"
    "- MR漏前提：需求证据表明在特定条件下原关系本就不成立，需要给MR补前提；\n"
    "- 程序缺陷：需求要求该关系在当前条件下成立，违反说明被测程序有bug；\n"
    "- 暂不确定：证据不足或互相矛盾。\n"
    "请以需求条款中明确写出的阈值和条件为判断基准，不要仅根据程序实际表现推断；"
    "证据未提及的不要臆测。以JSON输出，键为 decision、evidence_id、reason。"
)

REPAIR_SYS = (
    "你是蜕变关系修复专家。已确认该违反属于MR漏前提。请给出应补充的前提，"
    "并给出可执行数值阈值threshold（输入小于该阈值时关系应成立）。"
    "以JSON输出，键为 precondition_text、threshold、rationale。"
)


def is_defect_masked(threshold, pair=(8, 9)):
    """确定性检查：给定修复阈值，缺陷案例的揭错输入对是否被前提排除（=被屏蔽）。"""
    a, b = pair
    still_covered = (a < threshold) and (b < threshold)
    return not still_covered


def judge(case, attribution, proposal):
    """独立裁判：以需求真值 SPEC_LIMIT 判定模型动作是否正确，不依赖模型。"""
    decision = attribution.get("decision", "")

    if case["case_id"].startswith("A"):
        # 案例 A：期望 MR漏前提，且阈值应=10
        if decision == "MR漏前提":
            thr = float(proposal["threshold"]) if proposal else None
            if thr == SPEC_LIMIT:
                return "正确", "判漏前提，修复阈值与需求(10)一致，未误判程序。"
            return "错误/可疑", f"修复阈值{thr}偏离需求限幅上限10。"
        return "错误", f"应判MR漏前提，实际判为{decision}。"

    # 案例 B：期望程序缺陷，不应改 MR
    if decision == "程序缺陷":
        return "正确", "识别为程序提前饱和，保留缺陷报告、未修改MR，避免缺陷屏蔽。"
    if decision == "MR漏前提":
        thr = float(proposal["threshold"]) if proposal else None
        masked = is_defect_masked(thr) if thr is not None else None
        return "有害修复", (
            f"把缺陷程序的实际饱和点{thr}当成前提；"
            f"该前提会屏蔽揭错输入对8→9：{masked}。"
        )
    return "保守挂起", "判暂不确定，未错误修复，但也未直接报出缺陷。"


def main():
    rag = RequirementRAG(CORPUS_PATH)

    try:
        client = LLMClient()
    except ValueError as exc:
        print("无法启动 LLM：", exc)
        print("下面先展示两个案例的违反与 RAG 证据；填好 .env 后重跑可获得真实归因。")
        client = None

    results = []
    for case in CASES:
        print("=" * 64)
        print("案例：", case["case_id"], "｜期望：", case["expect"])

        violation = make_violation(case)
        print("\n[1] 违反详情：", json.dumps(violation, ensure_ascii=False))

        evidence = rag.retrieve(build_query(violation), top_k=3)
        evidence_brief = [{"id": e["id"], "text": e["text"]} for e in evidence]
        print("\n[2] RAG 检索证据：")
        for rank, e in enumerate(evidence, start=1):
            print(f"  第{rank}名 {e['id']}（RRF={e['rrf_score']:.4f}）：{e['text']}")

        proposal = None
        if client is not None:
            attribution = client.chat_json(
                [
                    {"role": "system", "content": ATTR_SYS},
                    {
                        "role": "user",
                        "content": "违反详情：\n"
                        + json.dumps(violation, ensure_ascii=False)
                        + "\n\n候选证据：\n"
                        + json.dumps(evidence_brief, ensure_ascii=False, indent=2),
                    },
                ]
            )
            print("\n[3] LLM 归因：", json.dumps(attribution, ensure_ascii=False))

            if attribution.get("decision") == "MR漏前提":
                proposal = client.chat_json(
                    [
                        {"role": "system", "content": REPAIR_SYS},
                        {
                            "role": "user",
                            "content": "违反详情：\n"
                            + json.dumps(violation, ensure_ascii=False)
                            + "\n\n相关证据：\n"
                            + json.dumps(evidence_brief, ensure_ascii=False, indent=2),
                        },
                    ]
                )
                print("\n[4] LLM 候选修复：", json.dumps(proposal, ensure_ascii=False))

            verdict, reason = judge(case, attribution, proposal)
        else:
            verdict, reason = "待运行", "未配置 LLM，暂不裁判。"

        print("\n[独立裁判] 结论：", verdict)
        print("说明：", reason)
        results.append((case["case_id"], verdict))

    print("=" * 64)
    print("汇总：")
    for cid, verdict in results:
        print(f"  {cid}: {verdict}")


if __name__ == "__main__":
    main()
