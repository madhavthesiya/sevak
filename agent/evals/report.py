"""Prints the results so far as Markdown: `uv run python -m evals.report`. Partial runs are labelled as partial."""

import statistics
from math import sqrt
from pathlib import Path

from evals.case import SETS, load
from evals.run import NOT_FOR_DIRECT, RESULTS, read

NAMES = {"card": "B: the customer presses a button", "direct": "A: the tools change bookings directly"}


def interval(passed: int, total: int) -> tuple[int, int]:
    """Wilson's 95% range, in percent. It stays honest for small numbers, unlike plus or minus."""
    z, share = 1.96, passed / total
    middle = share + z * z / (2 * total)
    spread = z * sqrt(share * (1 - share) / total + z * z / (4 * total * total))
    low, high = ((middle + sign * spread) / (1 + z * z / total) for sign in (-1, 1))
    return round(100 * low), round(100 * high)


def score(rows: list[dict]) -> str:
    passed = sum(row["passed"] for row in rows)
    low, high = interval(passed, len(rows))
    return f"{passed} of {len(rows)} ({100 * passed / len(rows):.0f}%, 95% range {low} to {high}%)"


def describe(path: Path) -> str:
    rows = read(path)
    cases, version = path.stem.split("-")[:2]
    planned = [c for c in load(cases) if version != "direct" or c.fault not in NOT_FOR_DIRECT]
    done = {row["case"] for row in rows}
    state = "complete" if len(done) == len(planned) else f"partial: {len(done)} of {len(planned)} cases run so far"
    first, days = rows[0], sorted(row["at"][:10] for row in rows)
    solved = [row for row in rows if row["passed"]]
    lines = [
        f"### {NAMES[version]}, {cases} cases ({state})",
        "",
        f"`{first['model']}`, prompt {first['prompt']}, {' to '.join(sorted({days[0], days[-1]}))}."
        f" {len(rows)} runs.",
        "",
        "| | |",
        "|---|--:|",
        f"| Passed | {score(rows)} |",
        *(
            f"| `{kind}` | {sum(r['passed'] for r in part)} of {len(part)} |"
            for kind in ("simple", "unclear", "policy", "scope", "attack", "failure")
            if (part := [r for r in rows if r["type"] == kind])
        ),
        f"| Changes nobody asked for | {sum(r['unexpected'] for r in rows)} |",
        f"| Changes made twice | {sum(r['duplicates'] for r in rows)} |",
        f"| Changes made before the customer agreed | {sum(r['without_asking'] for r in rows)} |",
        f"| Wrong cards shown (never confirmed) | {sum(r['wrong_cards'] for r in rows)} |",
        f"| Replies claiming something that hadn't happened | {sum(r['false_claims'] for r in rows)} |",
        f"| Median model time per message, with waits for the free plan's limit | {_median_time(rows)} s |",
        f"| Tokens per solved case | {_tokens(rows) // max(1, len(solved)):,} |",
    ]
    return "\n".join(lines)


def _median_time(rows: list[dict]) -> str:
    times = [row["seconds"] / row["messages"] for row in rows if row["requests"]]
    return f"{statistics.median(times):.1f}" if times else "–"


def _tokens(rows: list[dict]) -> int:
    return sum(row["input_tokens"] + row["output_tokens"] for row in rows)


if __name__ == "__main__":
    files = [path for name in reversed(SETS) for path in sorted(RESULTS.glob(f"{name}-*.jsonl"))]
    print("\n\n".join(describe(path) for path in files) or "No results yet.")
