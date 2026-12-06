import json
from pathlib import Path

from app.models.enums import Intent

DATASET = Path(__file__).resolve().parents[2] / "eval" / "datasets" / "understanding_v1.jsonl"
CATEGORIES = {
    "clean",
    "minor_typo",
    "severe_typo",
    "slang",
    "multi_intent",
    "incomplete",
    "follow_up",
    "ambiguous",
    "multilingual",
    "mixed_language",
    "frustrated",
    "injection",
}


def test_dataset_is_well_formed_and_covers_required_categories():
    rows = [json.loads(line) for line in DATASET.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(rows) >= 120
    assert len({r["id"] for r in rows}) == len(rows)
    assert {r["category"] for r in rows} == CATEGORIES
    valid = {i.value for i in Intent}
    langs = set()
    for r in rows:
        exp = r["expected"]
        assert set(exp["intents"]) <= valid, r["id"]
        assert all(e.startswith("ORD-") for e in exp["entities"]), r["id"]
        assert "human_reviewed" in r["labels"]
        langs.add(exp["language"])
    assert {"en", "hi", "es", "fr", "de", "pt", "ar"} <= langs


async def test_runner_scores_heuristic_baseline():
    import importlib.util

    spec = importlib.util.spec_from_file_location("run_understanding", DATASET.parents[1] / "run_understanding.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    from app.ai.providers.heuristic import HeuristicProvider

    cases = mod.load(DATASET)[:30]
    preds = [await mod.predict(HeuristicProvider(), c) for c in cases]
    result = mod.score(cases, preds, 0.5)
    assert 0 <= result["metrics"]["intent_top1"]["value"] <= 1
    assert result["calibration"] and "failures" in result
