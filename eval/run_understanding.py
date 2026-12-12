"""Evaluate the understanding engine on the labelled dataset.

    cd backend && python ../eval/run_understanding.py --provider heuristic
    cd backend && GEMINI_API_KEY=... python ../eval/run_understanding.py --provider gemini

The scoring code lives in `backend/app/evaluation/understanding.py` (also used by Analytics → AI → Run evaluation).
Writes a JSON report to eval/reports/. Labels are drafts until `human_reviewed` is true.
"""

import argparse
import asyncio
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "backend"))

from app.ai.providers.heuristic import HeuristicProvider  # noqa: E402
from app.evaluation.understanding import DEFAULT_DATASET, run  # noqa: E402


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


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--provider", default="heuristic", choices=["heuristic", "gemini"])
    ap.add_argument("--dataset", default=str(DEFAULT_DATASET))
    ap.add_argument("--intent-min", type=float, default=0.5)
    ap.add_argument("--concurrency", type=int, default=4)
    args = ap.parse_args()
    report = await run(make_provider(args.provider), Path(args.dataset), args.intent_min, args.concurrency)
    report = {"provider": args.provider, **report}
    out = ROOT / "reports" / f"understanding_{args.provider}_{datetime.now(UTC):%Y%m%d}.json"
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    reviewed = report["human_reviewed_cases"]
    print(f"# Understanding eval — {args.provider} — {report['cases']} cases ({reviewed} human-reviewed)\n")
    for k, v in report["metrics"].items():
        print(f"- {k}: {v['value']} (n={v['n']})")
    print("\nPer-language intent accuracy:", {k: v["value"] for k, v in report["per_language_intent_accuracy"].items()})
    print("Recommended intent_min:", report["recommended_intent_min"])
    print(f"Failures: {len(report['failures'])}  ·  report: {out.relative_to(ROOT.parent)}")


if __name__ == "__main__":
    asyncio.run(main())
