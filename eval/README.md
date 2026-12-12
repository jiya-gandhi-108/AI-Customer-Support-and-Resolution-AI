# ResolveAI evaluation

## Datasets
| File | Cases | Covers |
|------|------:|--------|
| `backend/app/evaluation/datasets/understanding_v1.jsonl` | 120 | clean, minor and severe typos, slang and speech-to-text, multi-intent, incomplete, follow-ups (with pending question / memory context), ambiguous, 7 languages, code-switching, frustration, prompt injection |

Each case has `expected` labels (`intents`: acceptable labels with the primary first; `language`; `entities`: canonical order IDs;
plus optional `is_follow_up`, `wants_human`, `injection`, `sentiment`, `multi`, `ambiguous`).

**Ground truth status:** labels are drafts written with the dataset (`labels.drafted_by = "claude"`,
`human_reviewed = false`). Before quoting any number externally, have a person review each case and flip
`human_reviewed` to `true`. Reports always print how many cases are human-reviewed.
The dataset grows to 200+ cases and adds retrieval, tool selection and end-to-end resolution in Phase 10.

## Running
From the dashboard: **Analytics → AI → Run evaluation** runs the same scoring with the workspace's configured provider and
stores the result, which is where the measured intent and entity accuracy figures come from.

From the command line:
```bash
cd backend
python ../eval/run_understanding.py --provider heuristic          # offline baseline
python ../eval/run_understanding.py --provider gemini             # needs GEMINI_API_KEY in .env
```
The runner uses the same code as the graph (provider call, follow-up resolution, deterministic reconciliation, regex + LLM
entity merge, injection scan) and writes `reports/understanding_<provider>_<date>.json` with metrics, per-language and
per-category accuracy, the failure list and a threshold calibration table.

## Thresholds
`intent_min` decides when the AI asks a clarifying question instead of acting on its interpretation. The runner reports
precision and coverage for each threshold value and recommends the lowest one with ≥ 0.9 precision and ≥ 50 % coverage.
Set the chosen value in **AI Agents → Thresholds**. Use the provider you actually run in production, because scores are not
comparable across providers.

## Baseline (heuristic provider, 2026-12-06, 0/120 human-reviewed)
| Metric | Value |
|---|---|
| Intent top-1 (n=111) | 0.775 |
| Language (n=120) | 0.992 |
| Order-ID precision / recall (n=27) | 1.0 / 1.0 |
| Follow-up detection (n=12) | 1.0 |
| Injection recall / false-positive rate | 1.0 / 0.0 |
| Frustration recall (n=6) | 0.83 |

Frustration recall was 1.0 until a bug was found that counted every 4-letter word as shouting; the honest figure is 0.83.
Read these with caution. The rule baseline and this dataset were written together, so the baseline is likely
optimistic on the patterns it was tuned for. It is weakest on slang, non-English intents (es 0.50, ar 0.33) and
implicit phrasing, which is exactly where the LLM provider is expected to help. No Gemini numbers are reported yet,
because none have been measured.
