"""
真实 RAG 检索模块（轻量、可离线复现）
- 向量通道：sklearn TF-IDF（字符 ngram，适配中文）+ 余弦相似度
- 关键词通道：纯 Python 实现的 BM25（字符 unigram+bigram 分词）
- 融合：RRF（常数 60，与现有 rag-qa-system 风格一致）
不依赖 embedding API，也不依赖 faiss/openai SDK。
"""

import json
import math
from pathlib import Path

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity


def _char_ngrams(text):
    """中文友好的简单分词：字符 unigram + bigram，忽略空白。"""
    chars = [c for c in text if not c.isspace()]
    grams = list(chars)
    for i in range(len(chars) - 1):
        grams.append(chars[i] + chars[i + 1])
    return grams


class SimpleBM25:
    def __init__(self, docs, k1=1.5, b=0.75):
        self.k1 = k1
        self.b = b
        self.n = len(docs)
        self.doc_tokens = [_char_ngrams(d) for d in docs]
        self.doc_len = [len(t) for t in self.doc_tokens]
        self.avgdl = sum(self.doc_len) / self.n if self.n else 0.0

        self.df = {}
        self.tf = []
        for tokens in self.doc_tokens:
            freq = {}
            for term in tokens:
                freq[term] = freq.get(term, 0) + 1
            self.tf.append(freq)
            for term in freq:
                self.df[term] = self.df.get(term, 0) + 1

    def scores(self, query):
        query_terms = set(_char_ngrams(query))
        result = []
        for i in range(self.n):
            score = 0.0
            for term in query_terms:
                if term not in self.df:
                    continue
                idf = math.log(
                    1 + (self.n - self.df[term] + 0.5) / (self.df[term] + 0.5)
                )
                freq = self.tf[i].get(term, 0)
                denom = freq + self.k1 * (
                    1 - self.b + self.b * self.doc_len[i] / (self.avgdl or 1.0)
                )
                score += idf * (freq * (self.k1 + 1)) / denom
            result.append(score)
        return result


def _rank_desc(scores):
    return sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)


class RequirementRAG:
    def __init__(self, corpus_path):
        data = json.loads(Path(corpus_path).read_text(encoding="utf-8"))
        self.ids = [item["id"] for item in data]
        self.texts = [item["text"] for item in data]

        self.vectorizer = TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4))
        self.tfidf_matrix = self.vectorizer.fit_transform(self.texts)
        self.bm25 = SimpleBM25(self.texts)

    def retrieve(self, query, top_k=3):
        query_vec = self.vectorizer.transform([query])
        cosine = cosine_similarity(query_vec, self.tfidf_matrix)[0].tolist()
        bm25 = self.bm25.scores(query)

        rrf = {}
        for rank, idx in enumerate(_rank_desc(cosine), start=1):
            rrf[idx] = rrf.get(idx, 0.0) + 1.0 / (60 + rank)
        for rank, idx in enumerate(_rank_desc(bm25), start=1):
            rrf[idx] = rrf.get(idx, 0.0) + 1.0 / (60 + rank)

        ordered = sorted(rrf, key=lambda i: rrf[i], reverse=True)
        return [
            {
                "id": self.ids[i],
                "text": self.texts[i],
                "rrf_score": rrf[i],
                "cosine": cosine[i],
                "bm25": bm25[i],
            }
            for i in ordered[:top_k]
        ]
