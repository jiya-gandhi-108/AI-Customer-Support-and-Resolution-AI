# Phase 6: Multilingual support and knowledge gap detection

## Delivered
### Knowledge gap detection
- **Signals.** Every AI execution is checked for six signals, each stored as an event (`knowledge_gap_events`,
  migration `0004`). Analysing the same message again (a Copilot refresh, for example) doesn't count twice.
  - **No answer found:** a knowledge question with no relevant source.
  - **Weak match:** the best source is just under the relevance bar, or only just over it.
  - **Repeated clarification:** the same question had to be asked twice.
  - **Often escalated:** handed to a person (not counted when the customer asked for a human).
  - **Answer didn't help:** the customer pushed back right after an AI answer. It's attributed to the earlier question.
  - **Documents disagree:** relevant documents give different numbers for the same thing (e.g. 30 vs 14 days)
    in sentences about the question's topic.
- **Topic grouping.** Events are grouped into gaps by stemmed topic words, ignoring identifiers and filler.
  "Do gift cards expire?" and "gift card expiry date?" become one gap; the gift-wrapping FAQ stays separate.
  Each gap tracks affected conversations, sample questions, signals, a suggested category and a plain-language
  recommendation. With Gemini embeddings, retrieval also matches across languages; offline grouping is per language.
- **Dashboard** (Knowledge Base → Knowledge gaps):
  - totals: open gaps, affected conversations, unanswered questions
  - knowledge coverage (the share of knowledge questions with a relevant source), with a daily trend computed
    from executions
  - gap list with signal and status filters
  - frequently unanswered questions, recommended FAQ additions, suggested articles, missing document categories
- **Review workflow:**
  - Generate a draft from the customers' real questions. Offline it's a template; with Gemini the AI drafts the
    wording but leaves every fact as a `[CONFIRM: …]` placeholder.
  - Edit, then approve and publish. Publishing needs `knowledge:publish` and an explicit "accurate company policy"
    confirmation, and is refused while any placeholder remains.
  - The new FAQ or article is indexed, linked to the gap and audited. The gap becomes resolved.
- **Impact tracking.** Questions in the 14 days before publishing vs since, plus "Recheck coverage", which runs
  the AI's retrieval over the sample questions. Dismiss and reopen are available.
- **General policy questions** ("how many days do I have to return an item?", "who pays for return shipping?")
  are now answered from the knowledge base without first asking for an order number.

### Multilingual
- **Reply language switching.** A confidently detected new language switches the reply language. Short or
  ambiguous messages ("ok", an order number) keep the conversation's language, then the customer's preferred
  language, then the workspace default. Only enabled languages are used.
- **Internal summaries** are written in the workspace language: the prompt asks for it, and the offline mode
  stays in English.
- **Translate for agents** on non-workspace-language messages. It's model-only: without a key it says so plainly.
  Translations are stored beside the untouched original, and IDs and product names are preserved.
- **Add languages** beyond the initial seven (Settings → Languages). They start disabled and are marked
  "Needs AI model" when the rule-based detector doesn't know them.
- **Per-language quality** on the AI Quality page: drafts, average score, pass rate and wrong-language drafts for
  each language. Per-language intent accuracy is still reported by `eval/run_understanding.py`.
- **Demo data.** The demo workspace runs 20 questions (some unanswerable, one in Spanish) through the real
  pipeline at seed time. Gaps, coverage and quality there are what the system actually computed, then dated
  across three weeks.
- **Inbox search** now updates as you type.

## Verification
- Backend: 180 tests pass, 5 skipped (pgvector migration tests, CI only). New tests cover:
  - topic grouping
  - contradiction detection
  - signal rules
  - two conversations producing one gap with honest summaries and coverage
  - no double counting
  - the full draft → placeholder refusal → edit → confirmation → publish → indexed → recheck → AI now answers →
    impact flow
  - documents that disagree, and dismissing a gap
  - reply-language switching and staying
  - translation (honest offline, cached, original preserved)
  - adding a language, and permissions
  - per-language quality
  - policy questions
- Frontend: lint, typecheck, 22 Vitest tests (3 new), production build.
- Browser walkthrough of the demo:
  - five real gaps
  - a 37% coverage trend
  - the price-matching gap drafted, filled in, approved and published, after which recheck showed 3 of 3 questions covered
  - the Spanish message's translate button explaining that it needs a model
  - Italian added
  - the per-language quality table
- Heuristic understanding eval unchanged (intent top-1 0.775).

## Honest limits
- Offline, gap grouping uses word stems, so paraphrases with no shared words (or different languages) form
  separate gaps until Gemini embeddings are configured.
- Contradiction detection compares numbers with units (days, weeks, hours, %). Conflicts written only in words
  aren't caught.
