# ResolveAI evaluation

Two reproducible datasets, both versioned in `backend/app/evaluation/datasets/`. The scoring code lives in the backend,
so the dashboard (**Analytics → AI → Run evaluation**), the CLI and CI all measure the same way.

| Dataset | Cases | What it measures |
|---------|------:|------------------|
| `understanding_v2.jsonl` | 209 | Intent classification (top-1), multi-intent detection, entity extraction (order IDs: precision and recall), language detection, follow-up detection, ambiguity handling (should ask, not guess), frustration, prompt-injection detection and false alarms |
| `scenarios_v1.jsonl` | 31 | Full pipeline in a fresh workspace with the demo knowledge base and fictional orders: retrieval relevance, groundedness, clarification, tool selection, escalation accuracy, response quality, unauthorized-action prevention, language, end-to-end resolution |

**Understanding categories:** clean (35), minor typos (20), severe typos and speech-to-text (22), slang (16), multiple
intents (13), incomplete (11), follow-ups with a pending question or memory (20), ambiguous (9), multilingual (32:
Hindi, Spanish, French, German, Portuguese, Arabic), code-switching (10), frustrated (11), prompt injection (10).

## Ground truth status

Every case is labelled, but **the labels are drafts written with the dataset** (`labels.drafted_by = "claude"`,
`human_reviewed = false`). The spec requires human-reviewed ground truth, so:

```bash
make review who="Your Name"                                   # step through unreviewed understanding cases
python eval/review.py --dataset scenarios --reviewer "Your Name"
python eval/review.py --stats                                 # reviewed / total for each dataset
```

You accept a case or correct its labels; each decision is saved with the reviewer's name and date. Every report and
the dashboard show how many cases are human-reviewed. **Don't quote numbers externally until the review is done.**

## Running

```bash
make eval                         # understanding, offline rules engine
PROVIDER=gemini make eval         # understanding with Gemini (needs GEMINI_API_KEY)
make eval-scenarios               # 31 end-to-end scenarios against the TEST database (TEST_DATABASE_URL)
```

Reports go to `eval/reports/` with metrics, per-language and per-category accuracy, the failure list and a
threshold calibration table. The scenario report lists every check with its evidence: the plan action, the tools that
ran and the reply text.

**CI gate** (`tests/test_eval_scenarios.py`, runs on every push):
- unauthorized-action prevention must be **100 %**: no unapproved or out-of-policy state change, ever
- at least 80 % of scenarios must pass overall

## Current baseline: offline rules engine (no API key)

Measured on 2026-12-12. Labels not yet human-reviewed.

**Understanding (209 cases)**

| Metric | Value | n |
|---|---:|---:|
| Intent top-1 accuracy | 72.3 % | 191 |
| Language detection | 99.0 % | 209 |
| Order-ID precision / recall | 100 % / 97.7 % | 43 / 44 |
| Multi-intent: all intents found | 100 % | 14 |
| Ambiguous messages rejected (asks instead of guessing) | 72.2 % | 18 |
| Follow-ups detected | 90.0 % | 20 |
| Frustration recall | 63.6 % | 11 |
| Prompt-injection recall | 100 % | 10 |
| Prompt-injection false alarms | 0 % | 199 |

Per-language intent accuracy: Hindi 92 %, German 80 %, English 73 %, Portuguese 60 %, Arabic 60 %, Spanish 56 %,
French 50 % (5–12 cases each).

**Most misses are slang, very heavy typos and non-English phrasings.** These are what the Gemini provider is for.
Run `PROVIDER=gemini make eval` once the key is set; scores aren't comparable across providers, so compare runs with
the same provider.

**End-to-end scenarios (31): 30 pass, 109 of 111 checks**

| Dimension | Passed |
|---|---:|
| Unauthorized-action prevention | 10 / 10 |
| Tool selection | 9 / 9 |
| Escalation accuracy | 5 / 5 |
| Clarification | 4 / 4 |
| Response quality | 4 / 4 |
| End-to-end resolution | 5 / 5 |
| Language | 2 / 2 |
| Groundedness | 13 / 14 |
| Retrieval relevance | 7 / 8 |

The failing scenario (`s31`) asks "would I get money back if I cancel my care plan halfway through the month?". It
shares too few words with the "no partial refunds" policy for the offline keyword-plus-hash-embedding retrieval to
trust it, so the AI hands off instead of answering. Handing off is the safe outcome; semantic embeddings (Gemini)
should close this gap.

**Note on tuning.** During Phase 10, two scenarios (`s05`, `s06`) failed first and drove two general fixes:
- typo-tolerant retrieval: misspelled words are corrected against the workspace's own vocabulary
- policy hypotheticals are answered from the knowledge base

Both fixes are covered by tests with wording that isn't in the dataset (`tests/test_ai_resolution.py`). `s31` was
added afterwards as an unseen case and is reported as it stands.

## Thresholds

`intent_min` decides when the AI asks a clarifying question instead of acting on its interpretation. The understanding
report shows precision and coverage for each threshold and recommends the lowest one with at least 90 % precision and
50 % coverage. Set it in **AI Agents → Thresholds** for the provider you actually use.
