# mr-attribution

面向航空软件需求的 LLM 生成蜕变关系（MR）：**适用前提识别、违反归因与反例驱动修复**。

本仓库包含两个版本：

- **v1（mock 版）**：用写死的证据和归因，验证「反例 → 归因 → 补前提 → 再验证」闭环逻辑；
- **v2（真实接入版）**：真实 RAG 检索 + 真实 LLM 归因 + LLM 提候选修复、确定性再验证把关。

## 目录结构

```
mr-attribution/
├── .vscode/settings.json          # 指定 Anaconda 解释器
├── requirements_corpus.json       # 演示用航空需求条款语料（6 条）
├── rag.py                         # 真实 RAG：TF-IDF + BM25 + RRF
├── llm_client.py                  # 真实 LLM 客户端：requests 调 DeepSeek
├── mr_prototype_v1.py             # mock 版原型
├── mr_prototype_v2.py             # 真实接入版原型
├── test_rag.py                    # RAG 检索测试
├── .env.example                   # 环境变量模板
├── .env                           # 实际配置（已被 git 忽略，需自行填 key）
└── README.md
```

## 1. 配置 API key

复制 `.env.example` 为 `.env`（已创建），填入真实 key：

```
DEEPSEEK_API_KEY=sk-你的真实key
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-chat
```

`.env` 已在 `.gitignore` 中，不会被提交。

## 2. 运行

```powershell
# 真实版（需先填 key）
D:\ProgramData\anaconda3\python.exe .\mr_prototype_v2.py

# mock 版（无需 key）
D:\ProgramData\anaconda3\python.exe .\mr_prototype_v1.py

# RAG 检索测试（无需 key）
D:\ProgramData\anaconda3\python.exe .\test_rag.py
```

## v2 机制（4 步）

1. **检查**：用漏前提的候选 MR（单调递增）检查带限幅的控制器，得到反例；
2. **真实 RAG**：构造聚焦异常现象的检索词，从需求语料检索证据（限幅条款排第一）；
3. **真实 LLM 归因**：输出结构化结论——MR漏前提 / 程序缺陷 / 暂不确定；
4. **分支处理**：
   - MR漏前提 → LLM 提候选前提（含可执行阈值）→ 确定性再验证，通过才接受；
   - 程序缺陷 → 上报 bug、禁止改 MR，防缺陷屏蔽；
   - 暂不确定 → 挂起交工程师复核。

## 设计要点

- **检索需聚焦**：直接用整段违反描述（含"单调递增"）会把检索带偏，需聚焦"输出保持不变"这一异常现象；
- **LLM 提方案、确定性验证拍板**：模型不直接修改 MR，避免幻觉和缺陷屏蔽；
- 演示语料为精心构造的需求条款，检索机制真实；后续可替换为真实脱敏需求文档。
