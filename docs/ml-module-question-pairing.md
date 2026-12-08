# ML for module → question pairing

Status: idea, 2026-12-08. Not scheduled yet; the rules version in [ingest-design.md](ingest-design.md) comes first. This doc covers the learned version: what it is, what it costs, and when it's worth building.

**In short:** train a classifier on the answers whose question text was present (free labels), then pick the most likely question sequence per portfolio with a hidden Markov model that only allows forward order. For a new program type with no labels yet, score answers against question text with the reranker instead. Compute cost is negligible and no new packages are needed. The real costs are a new pipeline step and about 200 lines of code, so it's worth building before the second FYA program, not now.

## The problem

Ingest must tie every module to the question it answers. Text matching plus unambiguous gap filling places almost all modules. In the current scrape, about 15 modules in 4 portfolios stay ambiguous: deleted questions, missing modules, unlabelled modules next to each other. As more programs are ingested, hand-labelling these stops scaling.

## Why not pure unsupervised clustering

Clustering answer embeddings into 9 groups and mapping groups to questions looks natural, but:

1. **Embeddings cluster by topic, not by question.** A music student's answers to Q2 (interests), Q4 (activities) and Q8 (growth) may all be about music and land in one cluster.
2. **Close questions merge.** Q1/Q9 (goals), Q7/Q8 (growth) and Q2/Q4 (interests/activities) overlap in content, and those are exactly the pairs that need separating.
3. **It ignores free labels.** About 90% of modules kept their question text, so their question is already known for certain.

This is a semi-supervised problem, not an unsupervised one.

## Approach

### 1. Classifier trained on free labels

- Training data: every module matched by question text, with the question stripped off. That's about 400 answers in the current scrape.
- Features: the answer's embedding, which `make embed` computes anyway for retrieval. For an answer split into several chunks, average its chunk embeddings.
- Model: logistic regression, or nearest question centroid. 400 examples × 384 dimensions × 9 classes is small.
- Retrain from scratch on every run. It takes milliseconds, so no model files need storing or versioning, and an embedding model change is picked up automatically.
- Every ingest adds more labelled answers, so the classifier improves with data and needs no hand labelling.

### 2. Order as a hidden Markov model

Each portfolio is a sequence of modules. The hidden states are the program's questions (plus a "skip" state for Academic Planning and anything after the last question), and the observations are the classifier's probabilities.

- Transitions only go forward, and can skip a question (Q6 is missing in about half of the portfolios, Q2/Q3 in a few).
- Viterbi decoding finds the most likely question sequence for the whole portfolio.
- The classifier says what each module looks like; the order rules out what's impossible. Most Q1/Q9 and Q7/Q8 confusions disappear, because Q9 can't come before Q7.
- Modules matched by question text are fixed in the decoding, not re-predicted.

### 3. Confidence and review

- Each assigned module gets a confidence (its probability from the decoding) and the runner-up question.
- Below a threshold, it goes to the review queue: label it by hand in the overrides file, or optionally ask the local LLM, giving it only the 2–3 questions the order allows.
- Q6 (upload) is expected to look unlike every question. A module with low similarity to all questions, in a position where Q6 is allowed, is Q6. Mistakes there cost little, since Q6 isn't queried.

### 4. Cold start: a new program type

A new type (e.g. micro-internships) has no labelled answers until some are ingested. Until then, score each answer against each question's text directly:
- The reranker (`bge-reranker-base`, a cross-encoder) is built for "how well does this text answer this question?".
- The order model applies on top, as before.
- Once enough text-matched modules exist for that type, switch it to its own classifier.

### 5. Where unsupervised methods still help

- **New wordings:** cluster module openings that match no known question, to flag a reworded question for a cohort.
- **Anomalies:** answers far from every question (upload text, filler, pasted content).
- **Self-training at scale:** add confident predictions on unlabelled modules as extra training data, once there's enough data for it to matter.

| Stage | Method | Labels needed |
|---|---|---|
| New program type | Zero-shot question/answer scoring (reranker) + order | None |
| Some data | Classifier on text-matched answers + order (HMM) | Free, from text matches |
| Lots of data | The same, plus self-training; clustering to catch new wordings | Free |
| Always | Review queue for low-confidence assignments | A few by hand |

## Measuring accuracy

The text-matched modules double as a test set:
- Hold out whole portfolios (not random modules, so the test resembles real use), hide their labels, assign, and compare.
- Report accuracy with and without the order model, to see how much order contributes.
- Run it on every ingest, per program, and warn when accuracy drops below a threshold.

**Caveat:** the labels all come from students who kept the question text. Students who deleted it might write differently (shorter, less context). Check this by labelling the answers-only portfolio by hand and scoring it separately.

## Cost

### Compute, memory, disk

Estimates for the current scrape (47 portfolios, ~480 modules) on the M1 Pro, not measured:

| Piece | Time | RAM | Disk |
|---|---|---|---|
| Embedding answers | 0 extra: reuses `make embed` vectors | — | — |
| Training the classifier | Milliseconds | Tiny | None if retrained every run (~14 KB of weights otherwise) |
| Viterbi decoding (47 × ~10 modules × 9 questions) | Milliseconds | Tiny | — |
| Accuracy check | About a second | Tiny | — |
| Reranker, cold start only | ~30–60 s for ~4,000 pairs; fewer once order rules out pairs | ~1 GB while loaded | ~1 GB model download |
| New Python packages | — | — | **None**: scikit-learn (47 MB) and scipy (98 MB) are already installed as `sentence-transformers` dependencies |

At 10× the data, everything except the reranker still runs in seconds.

### Pipeline change

Assignment now needs embeddings, so it moves after embedding and becomes its own step:

```
make ingest   →  text match only; modules + chunks written, prompt_id set where text matched
make embed    →  vectors for every answered module (unassigned ones included)
make assign   →  classifier + HMM; fills the remaining prompt_id, confidence, runner-up
```

`prompt_id` is incomplete until `make assign` runs. `make all` becomes db → ingest → embed → assign.

### Code

| Component | Approx. size |
|---|---|
| Rules version (text match + gap fill), for comparison | ~50 lines |
| Classifier + training on text-matched answers | ~40 lines |
| Viterbi with forward-only, skip-allowed transitions | ~60 lines |
| Accuracy check on held-out portfolios | ~60 lines |
| `make assign`, summary output, writing confidence to `modules` | ~40 lines |

About 200 extra lines, roughly one focused session.

### Schema

`modules` gains:
- `prompt_confidence REAL`
- `runner_up_prompt_id INTEGER`
- `prompt_match` values extended: `text`, `position`, `model`, `zero_shot`, `llm`, `manual`, `none`

### Ongoing costs

- **Harder debugging.** "0.71 for Q7 vs 0.22 for Q8" is harder to explain than "matched the Q7 wording". Storing the confidence and runner-up keeps it inspectable.
- **Settings to tune.** The skip probability in the transitions and the review threshold, per program type, checked with the accuracy check.
- **The accuracy check has to stay maintained.** Without it, there's no way to tell whether a new program or a new embedding model made things worse.

## When to build it

Not yet. On the current program, the rules leave about 15 ambiguous modules, a few minutes of hand labelling. The model pays off with several FYA programs, where its accuracy improves each time and the review queue shrinks without more hand labelling.

1. **Now:** rules version (text match → gap fill → unassigned), with the method stored per module. See [ingest-design.md](ingest-design.md).
2. **Before the second FYA program:** build the accuracy check first, since it also measures the rules. Then add the classifier and HMM as `make assign`.
3. **When micro-internships arrive:** add zero-shot reranker scoring for cold start.

## Todo

- [ ] Experiment on the current scrape: train on text-matched answers, hold out portfolios, measure accuracy with and without order. Decide from the result whether phase 2 is worth it.
- [ ] Accuracy check as a reusable script, usable on the rules version too.
- [ ] `rag/assign.py`: classifier, Viterbi decoding, confidence and runner-up written to `modules`.
- [ ] `make assign`; add it to `make all`.
- [ ] Schema: `prompt_confidence`, `runner_up_prompt_id`, extended `prompt_match` values.
- [ ] Hand-label the answers-only portfolio, to check the "students who deleted the question write differently" caveat.
- [ ] Cold start: reranker scoring for a program type with no labels.
- [ ] Later: new-wording clustering, self-training.
