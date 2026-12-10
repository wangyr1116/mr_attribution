# -*- coding: utf-8 -*-
"""冻结前：在限幅器上调通四步流程与三态输出协议。

只验证「提示词 + 输出协议」在另一种规格文本上可用；不评分、不参与滞回验证。
调通后即冻结 mr_diag_proto.py 的提示词/工具/判据，滞回案例不再参与任何调试。
"""
import json
from pathlib import Path

import mr_diag_proto as P
from llm_client import LLMClient

ROOT = Path(__file__).resolve().parent

SPEC_LIM = """规格 L（限幅器，构造案例，非真实模块）
R1：输出不得超过正常上限 n=10。
R2：输入 > 0 时输出必须 > 0（不得存在低端死区）。
R3：维护模式下输出上限为 m=12。
注：需求未声明「输入恰好等于上限」时饱和是否算提前；未给出数值的饱和点不可判定。"""

MR_LIM = """候选 MR（M）
Ri：把输入对 (x, x+1) 整体加 1。
Ro：两条轨迹的输出差应保持一致。"""


def hand_tool_report(kind):
    """按 proto 的工具报告结构手写，模拟限幅器上的工具输出。"""
    if kind == "deadband":
        check = [
            {"trace": "source", "step": 1, "temp": 1, "input_state": "初始", "observed": 0,
             "expected": 1, "verdict": "违反", "clause": "R2",
             "evidence": "第1步 输入1 观察输出0，按R2输入>0时输出应>0"},
            {"trace": "source", "step": 2, "temp": 2, "input_state": "0", "observed": 0,
             "expected": 2, "verdict": "违反", "clause": "R2",
             "evidence": "第2步 输入2 观察输出0，按R2输入>0时输出应>0"},
        ]
        mr = {"verdict": "一致", "clause": "Ro", "evidence": "两条轨迹输出差均为0"}
    else:
        check = [
            {"trace": "source", "step": 1, "temp": 14, "input_state": "初始", "observed": 10,
             "expected": 10, "verdict": "一致", "clause": "R1"},
            {"trace": "source", "step": 2, "temp": 15, "input_state": "10", "observed": 10,
             "expected": 10, "verdict": "一致", "clause": "R1"},
        ]
        mr = {"verdict": "不可判定", "clause": "Ro",
              "missing": "需求未给出上限数值，无法判定饱和是否提前"}
    return {
        "spec_used": "L",
        "check_source": check,
        "check_transformed": check,
        "check_mr": mr,
        "coverage": {"covered": ["正常上限内输出"], "not_covered": ["饱和点归属", "维护模式"]},
        "fixed_probe": {"probe_seq": [3, 4], "from_OFF": [3, 4], "from_ON": [3, 4],
                        "note": "固定探针，输入不可由模型指定"},
        "probe_check": [],
    }


def main():
    client = LLMClient()
    print("proto hash (冻结前):", P.FROZEN_HASH)
    out = []
    for kind in ("deadband", "saturation"):
        ctx = {"spec": SPEC_LIM, "candidate_mr": MR_LIM,
               "init_state": {"source": "OFF", "transformed": "ON"},
               "two_traces": {"source": [{"step": 1, "temp": 1, "out": 0},
                                          {"step": 2, "temp": 2, "out": 0}]
                              if kind == "deadband" else
                              [{"step": 1, "temp": 14, "out": 10},
                               {"step": 2, "temp": 15, "out": 10}],
                              "transformed": []},
               "tool_report": hand_tool_report(kind)}
        try:
            d = client.chat_json(
                [{"role": "system", "content": P.SYS_I2},
                 {"role": "user", "content": P.ASK_I2 + "\n"
                  + json.dumps(ctx, ensure_ascii=False, indent=1)}],
                max_tokens=3000)
        except Exception as e:
            d = {"ERR": str(e)}
        keys = [k for k in ("confirmed_violations", "undetermined", "next_actions", "scope_note")
                if k in d]
        note = str(d.get("scope_note", ""))
        ok = len(keys) == 4 and note.startswith("在已观察轨迹中")
        print(f"\n[{kind}] 协议字段={keys} scope_note前缀正确={note.startswith('在已观察轨迹中')}")
        print("  confirmed:", json.dumps(d.get("confirmed_violations"), ensure_ascii=False)[:260])
        print("  undetermined:", json.dumps(d.get("undetermined"), ensure_ascii=False)[:260])
        print("  next_actions:", json.dumps(d.get("next_actions"), ensure_ascii=False)[:200])
        print("  scope_note:", note[:160])
        out.append({"case": kind, "ok": ok, "data": d})
    with open(ROOT / "run_gate22_smoke.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("\n调通结果:", [(x["case"], x["ok"]) for x in out])


if __name__ == "__main__":
    main()
