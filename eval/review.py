"""Review evaluation labels so metrics rest on human-checked ground truth.

    python eval/review.py --reviewer "Jiya"                      # understanding set, unreviewed cases only
    python eval/review.py --dataset scenarios --reviewer "Jiya"   # end-to-end scenarios
    python eval/review.py --stats                                 # how many cases are reviewed

For each case you see the message (and context) and the expected labels, then:
  a = accept as correct    e = edit the labels (JSON)    s = skip    q = save and quit
Accepted or edited cases get labels.human_reviewed = true, the reviewer's name and the date. The file is saved after
every decision, so you can stop at any time. Reports always print how many cases are human-reviewed.
"""

import argparse
import json
import sys
from datetime import date
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "backend" / "app" / "evaluation" / "datasets"
FILES = {"understanding": DATA / "understanding_v2.jsonl", "scenarios": DATA / "scenarios_v1.jsonl"}


def load(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def save(path: Path, rows: list[dict]) -> None:
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")


def show(row: dict) -> None:
    print("\n" + "─" * 72)
    print(f"{row['id']}  [{row.get('category') or ', '.join(row.get('dimensions', []))}]")
    if "text" in row:
        print(f"Message:  {row['text']}")
        if row.get("context"):
            print(f"Context:  {json.dumps(row['context'], ensure_ascii=False)}")
    else:
        print(f"Scenario: {row.get('title')}")
        for i, turn in enumerate(row["turns"], 1):
            print(f"Turn {i}:   {turn}")
        if row.get("setup"):
            print(f"Setup:    {json.dumps(row['setup'], ensure_ascii=False)}")
    print(f"Expected: {json.dumps(row.get('expected') or row.get('expect'), ensure_ascii=False, indent=2)}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", choices=sorted(FILES), default="understanding")
    ap.add_argument("--reviewer", help="Your name, recorded on each reviewed case")
    ap.add_argument("--all", action="store_true", help="Also show cases that are already reviewed")
    ap.add_argument("--stats", action="store_true")
    args = ap.parse_args()
    path = FILES[args.dataset]
    rows = load(path)
    reviewed = sum(r["labels"].get("human_reviewed", False) for r in rows)
    if args.stats:
        for name, p in FILES.items():
            rs = load(p)
            n = sum(r["labels"].get("human_reviewed", False) for r in rs)
            print(f"{name}: {n}/{len(rs)} human-reviewed")
        return
    if not args.reviewer:
        sys.exit("Pass --reviewer with your name.")
    key = "expected" if args.dataset == "understanding" else "expect"
    print(f"{path.name}: {reviewed}/{len(rows)} reviewed so far.")
    for row in rows:
        if row["labels"].get("human_reviewed") and not args.all:
            continue
        show(row)
        while True:
            choice = input("[a]ccept  [e]dit  [s]kip  [q]uit > ").strip().lower()
            if choice in ("a", "e"):
                if choice == "e":
                    raw = input(f"New {key} JSON (blank to cancel): ").strip()
                    if not raw:
                        continue
                    try:
                        row[key] = json.loads(raw)
                    except json.JSONDecodeError as exc:
                        print(f"Not valid JSON: {exc}")
                        continue
                row["labels"].update(
                    human_reviewed=True, reviewed_by=args.reviewer, reviewed_on=date.today().isoformat()
                )
                save(path, rows)
                break
            if choice == "s":
                break
            if choice == "q":
                save(path, rows)
                print("Saved.")
                return
    save(path, rows)
    print(f"Done: {sum(r['labels'].get('human_reviewed', False) for r in rows)}/{len(rows)} reviewed.")


if __name__ == "__main__":
    main()
