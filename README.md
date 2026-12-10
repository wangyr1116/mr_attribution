# MR 违反原因诊断：原型与受控实验

一次蜕变测试（Metamorphic Testing）发现输出关系不一致后，需要判断责任归属：是程序缺陷、MR 设计过强、执行条件不一致，还是证据不足无法定论。本项目把这个问题定义成一个可判定的诊断任务，设计了一套带证据门槛的协议，并实现了可运行原型。核心做法是把工具能确定核验的部分（前提检查、需求逐步核对、共同复位重放）与模型负责的语义归因分开，结论必须关联到原始失败步骤，证据不够时挂起而不是猜测。

项目独立完成：问题定义、协议设计、原型实现、案例构造、受控实验与评分分析。技术上的主要难点是三轴状态判定（何时该定责、何时该挂起）、原始事件与追加探针的分账，以及隐藏真值与模型上下文的隔离。

**当前状态**：探索性项目，实验已封版，研究方向已调整；代码与数据保留作方法记录。

> 定位：**问题预研 + 可运行原型 + 带对照的初步验证记录**。
> 本仓库不是成果方法，不宣称有效性、泛化或真实项目收益。实验于 2026-12-08 封版，组会前不再新增实验。

## 1. 这个原型做什么

从一条**已经观察到输出关系不一致的 MR（蜕变关系）记录**出发，判断这次违反该由谁负责：

- **程序**（被测程序违反需求）
- **MR 设计**（前提缺失、关系过强、本次不适用）
- **执行条件**（复位/初始化/对齐/变换不一致）
- **证据不足** 时挂起，并列出缺什么证据

每项结论取 `supported / refuted / undetermined`，并**关联到原始失败的具体步骤**。核心约束：发现的问题必须能解释本次失败，不能用无关异常凑答案；追加探针只能新增证据，不能覆盖原始失败事件。

### MR 的三段结构

| 记号 | 含义 | 例子 |
|---|---|---|
| C | 适用前提 | `same_reset`、`band_only`、`same_region` |
| T | 输入变换 | 温度序列的整体偏移 |
| R | 输出关系 | 两侧输出应相等 / 满足阈值关系 |

### 职责分工

- **工具层**（确定性）：执行程序、核验 MR 前提与轨迹对齐、逐步核对需求、重放探针。
- **模型层**（语义综合）：在工具给出的事实上给出三轴判断、逐步归因和未决信息。
- **校验器**：检查报告结构与部分一致性（如逐步覆盖、证据门槛对齐）。
- **隐藏真值评分器**：仅离线评价，程序源码与真值不进入模型上下文（`assert_no_truth_leak()`）。

## 2. 环境配置

核心链路依赖 Python 3 + `requests`（`llm_client.py` 用它调 OpenAI 兼容接口），其余为标准库。归档中的早期 RAG 原型另需 `scikit-learn`。可一次性安装：

```bash
pip install -r requirements.txt
```

复制 `.env.example` 为 `.env`，填入真实 key：

```
DEEPSEEK_API_KEY=sk-你的真实key
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-chat
```

`.env` 已在 `.gitignore` 中，不会被提交。

## 3. 复现命令

### 3.1 离线评分与自检（无需 key）

```bash
python score_mr_diag3.py
```

这一条命令的行为取决于响应文件是否存在：

- **`mr_diag3_test_rows.json` 存在**（当前仓库状态）：复算全部汇总数字，**不调用模型**，输出 `summary / PAIRED / NEGATIVE_CONTROLS / INTEGRITY / STABILITY`，并重写 `mr_diag3_scored.json` 与 `mr_diag3_negative_controls.json`。这是核对结论的标准方式。
- **响应文件不存在**：只跑负例自检——10 个标准答案必须全接受、6 个错误负例必须全拒绝，通过后输出 `OFFLINE_SELF_TEST_ONLY`。

无论哪种，都会执行负例自检（结果写入 `mr_diag3_negative_controls.json`）：`perfect_all_accepted` 与 `all_negative_controls_rejected` 都应为 `True`。

### 3.2 重新采集模型响应（需要 key，会产生 API 调用）

```bash
python run_mr_diag3.py --suite test --rounds 2
python score_mr_diag3.py
```

- `--suite test` 会先校验冻结文件哈希（`mr_diag3_freeze.json`），不一致直接报错；
- 脚本按 `(case, cond, round)` 增量写 `mr_diag3_test_rows.json`，已完成的组合自动跳过，不会覆盖；
- 采集完再执行评分命令复算。

> 注意：采集会调用外部模型并计费。若只需核对已有结论，用 3.1 离线复算即可，无需 key。

## 4. 核心文件（可交付部分）

V3 冻结链路，这 10 个文件的哈希写在 `mr_diag3_freeze.json` 中，改动任何一个都会让正式回归拒绝运行：

| 文件 | 作用 |
|---|---|
| `mr_diag2_cases.py` | K01–K08 案例构造、结构化需求/MR、隐藏真值 |
| `mr_diag2_core.py` | `run_program()` / `verify_mr()` / `check_requirements()` / `execute_probe()` |
| `run_mr_diag3.py` | V3 协议、报告校验器、两条件运行入口 |
| `score_mr_diag3.py` | 隐藏真值评分、负例自检 |
| `freeze_mr_diag3.py` | 生成冻结哈希清单 |
| `llm_client.py` | LLM 客户端 |
| `mr_diag3_freeze.json` | 冻结哈希与实验配置 |
| `mr_diag3_test_rows.json` | 32 份原始模型响应 |
| `mr_diag3_scored.json` | 评分结果与汇总 |
| `mr_diag3_negative_controls.json` | 负例自检结果 |

关键函数位置：

- `mr_diag2_core.py:71-72` — 程序缺陷分支（`temp == dropout_temp → OFF`）
- `mr_diag2_core.py:112-113` — `same_reset` 三值（元数据缺失时为 `None`，不等于 MR 有错）
- `mr_diag2_core.py:181-182` — 需求缺条款时 `undetermined`，不判定违反
- `mr_diag2_core.py:229-230` — 共同复位重放（两侧从同一 `reset_state` 起跑）
- `run_mr_diag3.py:200-202 / 213-216` — 逐步覆盖校验与证据门槛对齐

## 5. 实验设计与结果

**设计**：8 个已见构造案例 × 2 轮 × 2 条件，共 32 份响应、32 次模型调用、0 传输错误。两条件使用相同固定证据与调用预算：

- `V3_BASE`：基础诊断协议
- `V3_MT`：增加结构化前提、逐步诊断与证据门槛的完整协议

**汇总**（严格完整诊断为主口径）：

| 指标 | V3_BASE | V3_MT |
|---|---|---|
| 严格完整诊断 | 10/16 | 12/16 |
| 程序轴 | 14/16 | 14/16 |
| MR 轴 | 11/16 | 13/16 |
| 执行条件轴 | 16/16 | 16/16 |
| 有效反例判定 | 14/16 | 15/16 |
| 两轮一致案例 | 7/8 | 6/8 |

同批配对：2 改善、0 退步、14 相同。

**三个代表案例**：

- **K03**（做对）：一次违反两个原因分别落在不同步骤——第 1 步归 MR（关系跨越阈值边界，过强），第 2 步归程序（衍生输出违反明文需求）。四次响应三轴全对。
- **K06**（判错）：需求缺滞回区条款时，程序轴正确挂起，但 MR 轴四次中三次错误定为 `supported`——**该挂起却定了责**。
- **K07**（判错）：执行条件轴正确定责，但程序与 MR 两轴四次一致错误挂起——**该反驳却挂起了**。

两者共性是三轴状态选错，不是证据不足；当前证据门槛约束了 `supported/refuted` 的自洽，但没管住"何时必须给确定结论"。

## 6. 边界与不可宣称事项

- K01–K08 均为**已见构造案例**；两轮不是 16 个独立案例。
- V3 是协议组合改动；同期配对只评估本批响应，**不证明**新案例泛化、统计显著性或真实项目收益。
- 缺陷由人工注入，需求/MR 为手工结构化；**未使用 RAG**，未做自动修复。
- 原始失败事件与探针事件分账；探针只新增证据。
- 早期 5/16 与当前 10/16 来自不同响应批次、提示合同和评分实现，不能作纵向提升比较。
- 本工作不与七条件作统一排名；`V3_BASE / V3_MT` 的比较是内部对照，不证明整体外部优势或单项机制收益。

## 7. 目录结构与历史过程稿

根目录只保留**可运行的 V3 冻结链路**：

```
mr-attribution/
├── README.md                      # 本文件
├── .env.example / .gitignore      # 配置模板与忽略规则
├── mr_diag2_cases.py              # ┐
├── mr_diag2_core.py               # │
├── run_mr_diag2.py                # │
├── score_mr_diag2.py              # │ V3 冻结的 10 个 py 文件
├── run_mr_diag2_regression.py     # │（哈希写入 mr_diag3_freeze.json）
├── score_mr_diag2_regression.py   # │
├── run_mr_diag3.py                # │
├── score_mr_diag3.py              # │
├── freeze_mr_diag3.py             # │
├── llm_client.py                  # ┘
├── mr_diag3_freeze.json           # ┐
├── mr_diag3_test_rows.json        # │ V3 数据（脚本按根目录相对路径读写）
├── mr_diag3_scored.json           # │
└── mr_diag3_negative_controls.json# ┘

archive/
├── 01_早期原型_RAG/       # v1/v2 原型、RAG、候选构造等早期尝试
├── 02_Gate实验/           # gate_v1–gate23、消融、baseline 等机制拆分实验（76 文件）
├── 03_诊断V2批次/         # 诊断 v2 的开发/综合/回归批次与审计记录
├── 04_语料与候选配置/     # 需求语料、候选集与阈值配置
└── README_legacy_v1v2_旧版_1210.md   # 旧版 README（v1/v2 RAG 原型说明）
```

`archive/` 下的文件属于早期机制拆分、消融和诊断 v2 的历史记录，**不在 V3 冻结链路中**，保留作追溯，不作为交付结论依据。使用它们需注意两点：

- 这些脚本多 import 根目录的核心模块，运行时需从仓库根目录执行（或把根目录加入 `PYTHONPATH`）；
- 移动文件后，v1/v2 各自的冻结校验（如 `mr_diag2_freeze.json`）因相对路径变化不再直接适用，如需复现请以对应 `archive/` 子目录为工作目录重建。

交付与复现一律以第 4 节的 10 个核心文件和第 3 节的命令为准。
