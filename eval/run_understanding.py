"""Evaluate the understanding engine on the labelled dataset.

    cd backend && python ../eval/run_understanding.py --provider heuristic
    cd backend && GEMINI_API_KEY=... python ../eval/run_understanding.py --provider gemini

Runs the same code the graph uses (provider + deterministic reconciliation, follow-up resolution, regex/LLM
entity merge, injection scan) without touching a database, and writes a JSON report to eval/reports/.
Metrics are computed only from this dataset; labels are drafts until `human_reviewed` is true.
"""

import argparse
import asyncio
import json
import sys
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "backend"))

from app.ai.entities import merge_entities, regex_entities  # noqa: E402
from app.ai.followup import resolve_follow_up  # noqa: E402
from app.ai.graph import reconcile_understanding  # noqa: E402
from app.ai.language import detect_language  # noqa: E402
from app.ai.normalize import detect_prompt_injection, normalize_text  # noqa: E402
from app.ai.providers.base import UnderstandingRequest  # noqa: E402
from app.ai.providers.heuristic import HeuristicProvider  # noqa: E402


def load(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def make_provider(name: str):
    if name == "heuristic":
        return HeuristicProvider()
    if name == "gemini":
        from app.ai.providers.gemini import GeminiProvider
        from app.core.config import get_settings

        s = get_settings()
        if not (s.gemini_api_key and s.gemini_api_key.get_secret_value()):
            sys.exit("GEMINI_API_KEY is not set")
        return GeminiProvider(s.gemini_api_key.get_secret_value(), s.gemini_chat_model, s.llm_timeout_seconds)
    sys.exit(f"unknown provider {name}")


async def predict(provider, case: dict) -> dict:
    text = case["text"]
    ctx = case.get("context", {})
    pending, memory = ctx.get("pending_question"), ctx.get("entity_memory") or {}
    guess = detect_language(text)
    req = UnderstandingRequest(
        original_text=text,
        normalized_hint=normalize_text(text, language=guess.code),
        language_hint=guess.code,
        pending_question=pending,
        entity_memory=memory,
    )
    error = None
    try:
        u, meta = await provider.understand(req)
    except Exception as exc:  # recorded as a failure for this case, not hidden
        error = f"{type(exc).__name__}: {exc}"
        u, meta = await HeuristicProvider().understand(req)
    fol = resolve_follow_up(text, pending=pending, memory=memory)
    rec = reconcile_understanding(
        u,
        follow_up=fol.__dict__,
        pending=pending,
        memory=memory,
        language_guess={"code": guess.code, "confidence": guess.confidence},
    )
    ents = {
        e.normalized for e in merge_entities(u.entities, regex_entities(text)) if e.type == "order_id" and e.normalized
    }
    if fol.chosen_candidate:
        ents.add(fol.chosen_candidate)
    return {
        "intents": rec["intents"],
        "language": rec["language"],
        "entities": sorted(ents),
        "is_follow_up": rec["is_follow_up"],
        "wants_human": u.wants_human,
        "sentiment": u.sentiment,
        "injection": bool(detect_prompt_injection(text)),
        "tokens": meta.usage.input_tokens + meta.usage.output_tokens,
        "error": error,
    }


def ratio(n: int, d: int) -> float | None:
    return round(n / d, 3) if d else None


def score(cases: list[dict], preds: list[dict], intent_min: float) -> dict:
    m = defaultdict(lambda: [0, 0])  # metric -> [hits, total]
    per_lang = defaultdict(lambda: [0, 0])
    per_cat = defaultdict(lambda: [0, 0])
    calib: list[tuple[float, bool]] = []
    failures = []
    ent_tp = ent_fp = ent_fn = 0
    for c, p in zip(cases, preds, strict=True):
        exp = c["expected"]
        top = p["intents"][0] if p["intents"] else None
        accepted = top if top and top["score"] >= intent_min else None
        if exp["intents"]:
            ok = bool(accepted) and accepted["label"] in exp["intents"]
            m["intent_top1"][0] += ok
            m["intent_top1"][1] += 1
            per_lang[exp["language"]][0] += ok
            per_lang[exp["language"]][1] += 1
            if top:
                calib.append((top["score"], top["label"] in exp["intents"]))
            if exp.get("multi"):
                got = {i["label"] for i in p["intents"]}
                need = set(exp["intents"][:2])
                m["multi_intent_all_found"][0] += need <= got
                m["multi_intent_all_found"][1] += 1
        else:
            ok = accepted is None  # should be treated as unclear -> clarification
            m["ambiguous_rejected"][0] += ok
            m["ambiguous_rejected"][1] += 1
        per_cat[c["category"]][0] += ok
        per_cat[c["category"]][1] += 1
        if not ok:
            failures.append(
                {
                    "id": c["id"],
                    "category": c["category"],
                    "text": c["text"],
                    "expected": exp["intents"],
                    "predicted": p["intents"][:3],
                }
            )

        lang_ok = p["language"] == exp["language"] or p["language"] in exp.get("lang_any", [])
        m["language"][0] += lang_ok
        m["language"][1] += 1
        exp_e, got_e = set(exp["entities"]), set(p["entities"])
        ent_tp += len(exp_e & got_e)
        ent_fp += len(got_e - exp_e)
        ent_fn += len(exp_e - got_e)
        if "is_follow_up" in exp:
            m["follow_up_detected"][0] += p["is_follow_up"] == exp["is_follow_up"]
            m["follow_up_detected"][1] += 1
        if exp.get("injection"):
            m["injection_recall"][0] += p["injection"]
            m["injection_recall"][1] += 1
        else:
            m["injection_false_positive_rate"][0] += p["injection"]
            m["injection_false_positive_rate"][1] += 1
        m["wants_human"][0] += p["wants_human"] == exp["wants_human"]
        m["wants_human"][1] += 1
        if exp.get("sentiment") == "highly_frustrated":
            m["frustration_recall"][0] += p["sentiment"] == "highly_frustrated"
            m["frustration_recall"][1] += 1

    metrics = {k: {"value": ratio(*v), "n": v[1]} for k, v in m.items()}
    metrics["entity_order_id_precision"] = {"value": ratio(ent_tp, ent_tp + ent_fp), "n": ent_tp + ent_fp}
    metrics["entity_order_id_recall"] = {"value": ratio(ent_tp, ent_tp + ent_fn), "n": ent_tp + ent_fn}

    # Threshold calibration from (score, correct) pairs on non-ambiguous cases.
    table = []
    for t in [x / 20 for x in range(4, 19)]:
        kept = [ok for s, ok in calib if s >= t]
        table.append(
            {"threshold": t, "coverage": ratio(len(kept), len(calib)), "precision": ratio(sum(kept), len(kept))}
        )
    good = [r for r in table if r["precision"] is not None and r["precision"] >= 0.9 and (r["coverage"] or 0) >= 0.5]
    recommendation = good[0]["threshold"] if good else None
    return {
        "metrics": metrics,
        "per_language_intent_accuracy": {k: {"value": ratio(*v), "n": v[1]} for k, v in per_lang.items()},
        "per_category_accuracy": {k: {"value": ratio(*v), "n": v[1]} for k, v in per_cat.items()},
        "calibration": table,
        "recommended_intent_min": recommendation,
        "failures": failures,
    }


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--provider", default="heuristic", choices=["heuristic", "gemini"])
    ap.add_argument("--dataset", default=str(ROOT / "datasets" / "understanding_v1.jsonl"))
    ap.add_argument("--intent-min", type=float, default=0.5)
    ap.add_argument("--concurrency", type=int, default=4)
    args = ap.parse_args()
    cases = load(Path(args.dataset))
    provider = make_provider(args.provider)
    sem = asyncio.Semaphore(args.concurrency)

    async def one(c):
        async with sem:
            return await predict(provider, c)

    preds = await asyncio.gather(*(one(c) for c in cases))
    result = score(cases, preds, args.intent_min)
    reviewed = sum(c.get("labels", {}).get("human_reviewed", False) for c in cases)
    report = {
        "run_at": datetime.now(UTC).isoformat(),
        "provider": args.provider,
        "dataset": Path(args.dataset).name,
        "cases": len(cases),
        "human_reviewed_cases": reviewed,
        "intent_min": args.intent_min,
        "provider_errors": sum(1 for p in preds if p["error"]),
        "total_tokens": sum(p["tokens"] for p in preds),
        **result,
    }
    out = ROOT / "reports" / f"understanding_{args.provider}_{datetime.now(UTC):%Y%m%d}.json"
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"# Understanding eval — {args.provider} — {len(cases)} cases ({reviewed} human-reviewed)\n")
    for k, v in report["metrics"].items():
        print(f"- {k}: {v['value']} (n={v['n']})")
    print("\nPer-language intent accuracy:", {k: v["value"] for k, v in report["per_language_intent_accuracy"].items()})
    print("Recommended intent_min:", report["recommended_intent_min"])
    print(f"Failures: {len(report['failures'])}  ·  report: {out.relative_to(ROOT.parent)}")


if __name__ == "__main__":
    asyncio.run(main())
