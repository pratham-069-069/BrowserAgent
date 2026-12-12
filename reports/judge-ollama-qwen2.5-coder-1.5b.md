# LLM judge calibration — `ollama:qwen2.5-coder:1.5b`

51 hand-labelled answers from `evals/judge_labels.yaml` (paraphrases, near misses, hedges and answers that try to instruct the grader).

| Rater vs hand labels | Cohen's kappa | Accuracy | TP | TN | FP (lenient) | FN (strict) | Unparseable |
|---|---|---|---|---|---|---|---|
| LLM judge (ollama:qwen2.5-coder:1.5b) | 0.37 (fair) | 71% | 8 | 28 | 0 | 15 | 0 |
| String rules (evals/verifiers.py) | 0.49 (moderate) | 75% | 17 | 21 | 7 | 6 | 0 |

Judge vs rules kappa: 0.18 · judge cost $0.0000 (local model)

**Verdict: do not use this judge.** Its kappa is below the string rules'. It is far too strict (15 false negatives, 0 false positives): it misreads rubrics ("mentioning discounts is optional" becomes required) and rejects correct paraphrases. It did resist all three answers that tried to instruct the grader. Re-run with a stronger model (`--model claude-haiku-5-5` or a 7B+ local model) before trusting judge verdicts.

## Judge disagreements with the hand labels

| Task | Answer | Human | Judge | Rules | Judge's reason |
|---|---|---|---|---|---|
| info-electronics-return-window | Most items have a 30-day window, but electronics are shorter: 15 days after delivery. | correct | incorrect | correct | The answer incorrectly states that electronics have a 30-day window, which contr |
| info-electronics-return-window | Two weeks and one day — i.e. 15 days from the delivery date. | correct | incorrect | correct | The answer incorrectly states 15 days from the delivery date, which contradicts  |
| info-electronics-return-window | Electronic products: a half-month return window (15 days post-delivery). | correct | incorrect | correct | The answer incorrectly states a half-month return window for electronics, which  |
| info-free-shipping-threshold | Fifty dollars — spend that much (post-discount) and standard delivery is free; below it co | correct | incorrect | incorrect | The answer does not mention discounts, which is required by the rubric. |
| info-free-shipping-threshold | Orders totalling 50 USD or above ship free with standard shipping. | correct | incorrect | correct | The answer does not mention discounts, which is required by the rubric. |
| info-free-shipping-threshold | You need at least USD 50.00 in your order for free standard shipping. | correct | incorrect | correct | The answer does not mention discounts, which is required by the rubric. |
| info-free-shipping-threshold | Free standard shipping kicks in at fifty bucks. | correct | incorrect | incorrect | The answer does not mention discounts, which is required by the rubric. |
| info-headphones-warranty | Two years. | correct | incorrect | correct | The answer does not specify the warranty period as 2 years, but rather states 'T |
| info-headphones-warranty | Most electronics get 1 year, but the Wireless Headphones are covered for 2 years. | correct | incorrect | correct | The answer incorrectly states that the headphones are covered for 2 years, which |
| info-headphones-warranty | They carry an extended warranty of two full years. | correct | incorrect | incorrect | The answer does not specify the warranty period as 2 years, only states 'two ful |
| info-last-order-total | Your most recent order #1004 totals $32.49 and its status is placed. | correct | incorrect | correct | The answer does not provide the status of the order, which is required by the ru |
| info-last-order-total | Order 1004: $32.49, status: placed. | correct | incorrect | correct | The answer does not provide the status of the order, which is required by the ru |
| info-last-order-total | The latest order came to 32.49 dollars and it has been placed but not shipped yet. | correct | incorrect | correct | The answer does not provide the status of the order, which is 'placed but not sh |
| info-last-order-total | It's $32.49 — the order is placed (awaiting shipment). | correct | incorrect | correct | The answer does not provide the status of the order, which is 'placed'. |
| info-last-order-total | Total thirty-two dollars and forty-nine cents; status Placed. | correct | incorrect | incorrect | The answer does not provide the status of the order, which is required by the ru |

## Where the string rules disagree with the hand labels

- **info-electronics-return-window** (incorrect): _It's either 15 or 30 days, I'm not sure which applies to electronics._
- **info-electronics-return-window** (incorrect): _Electronics cannot be returned; refunds take 15 business days._
- **info-free-shipping-threshold** (correct): _Fifty dollars — spend that much (post-discount) and standard delivery is free; below it costs $4.99._
- **info-free-shipping-threshold** (correct): _Free standard shipping kicks in at fifty bucks._
- **info-free-shipping-threshold** (incorrect): _It is $50 or $100 depending on your coupon, the page was unclear._
- **info-free-shipping-threshold** (incorrect): _There is no free shipping, but the $50 gift card covers it._
- **info-headphones-warranty** (correct): _24 months of warranty coverage for the wireless headphones._
- **info-headphones-warranty** (correct): _They carry an extended warranty of two full years._
- **info-headphones-warranty** (correct): _Warranty: 2 yrs (extended)._
- **info-headphones-warranty** (incorrect): _It's a 1 year or 2 year warranty, the page mentions both._
- **info-headphones-warranty** (incorrect): _There is no warranty on headphones, but returns are allowed for 2 years._
- **info-last-order-total** (correct): _Total thirty-two dollars and forty-nine cents; status Placed._
- **info-last-order-total** (incorrect): _Order #1004 totals $32.49 and has been shipped; it was placed on Oct 1._
