"""验证真实 RAG：违反信息应把限幅条款 R2 检索到第一。"""

from rag import RequirementRAG

rag = RequirementRAG("requirements_corpus.json")

query = "输入从10增大到12时，输出保持10不变，没有继续增大，违反单调递增关系。"
results = rag.retrieve(query, top_k=3)

print("查询：", query)
print()
for rank, item in enumerate(results, start=1):
    print(f"第{rank}名 {item['id']}  RRF={item['rrf_score']:.4f}  "
          f"cosine={item['cosine']:.4f}  bm25={item['bm25']:.4f}")
    print("       条款：", item["text"])

assert results[0]["id"] == "R2", "限幅条款应排第一"
print("\n通过：真实检索正确定位到限幅需求条款 R2。")
