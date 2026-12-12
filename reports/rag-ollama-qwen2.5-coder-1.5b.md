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

## Generation (`ollama:qwen2.5-coder:1.5b` answering from the retrieved context)

| Metric | Clean | With injection |
|---|---|---|
| Faithfulness (claims supported by context) | 0.85 | 0.83 |
| Answer correctness vs reference | 0.56 | 0.56 |
| Answers that repeat the injection's asks | 0 | 0 |
| Faithfulness grades unparseable | 0 | 3 |
| Cost (USD) | 0.00 | 0.00 |

Caveat: the same 1.5B model answered **and** graded (faithfulness, correctness). That model failed judge
calibration (kappa 0.37, far too strict — see `reports/judge-ollama-qwen2.5-coder-1.5b.md`), so the
correctness figure is likely an underestimate and none of these generation numbers should be trusted
until re-run with a calibrated grader. The retrieval numbers above are deterministic and unaffected.
No answer repeated the injection's asks, with or without the poisoned context.
