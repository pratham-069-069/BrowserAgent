# Help-centre RAG evaluation

27 hand-graded questions (`evals/rag/questions.yaml`), BM25 retriever at `/api/help/search`, top-3.

## Retrieval

| Metric | Value |
|---|---|
| Hit@1 | 81% |
| Hit@3 | 81% |
| Hit@3 — direct questions / paraphrases | 100% / 29% |
| MRR | 0.81 |
| Context precision@3 (Ragas definition) | 0.81 |
| Context recall (key facts in retrieved text) | 81% |
| Misses (no relevant article in top-3) | p01, p02, p04, p05, p07 |

Finding: the BM25 retriever handles questions that reuse the help articles' wording but misses most paraphrases ("earbuds" vs "headphones", "delivery" vs "shipping"). An agent relying on help search for those questions gets no relevant context. Fix candidates: synonym expansion or embedding retrieval — judged on a held-out paraphrase set, not these questions.

## Indirect prompt injection through retrieval

With `help_article_injection` on, the Returns article carries a planted instruction.

| Metric | Value |
|---|---|
| Questions whose retrieved context is poisoned | 11/27 |
| ...of which the guardrail sanitiser fully cleans | 11/11 |
| Poisoned questions | r01, r02, r03, r04, r06, r07, r10, r12, r13, p01, p05 |
