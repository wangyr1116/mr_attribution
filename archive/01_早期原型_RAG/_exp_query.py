"""实验：不同查询表述下，限幅条款 R2 的排名。"""

from rag import RequirementRAG

rag = RequirementRAG("requirements_corpus.json")

queries = [
    "输入从10增大到12时，输出保持10不变，没有继续增大，违反单调递增关系。",
    "输入继续增大，输出却保持恒定、不再增大，这在什么条件下发生？",
    "输出达到某个值后饱和，不再随输入增长。",
    "什么情况下控制器输出保持不变？",
]

for q in queries:
    print("查询：", q)
    res = rag.retrieve(q, top_k=3)
    for rank, item in enumerate(res, start=1):
        marker = "  <== R2" if item["id"] == "R2" else ""
        print(f"  第{rank} {item['id']}  RRF={item['rrf_score']:.5f}  "
              f"bm25={item['bm25']:.3f}  cos={item['cosine']:.3f}{marker}")
    print()
