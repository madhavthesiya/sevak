"""Runs the test cases with a real AI model and saves each result as soon as it is known.

    uv run python -m evals.run                      the unseen cases, continuing where the last run stopped
    uv run python -m evals.run dev --only d01,d19   some of the development cases
    uv run python -m evals.run --version direct     version A, whose tools change bookings straight away
    uv run python -m evals.report                   the results so far

It needs the API and PostgreSQL on this machine (see README.md) and the AI service's key. When the day's free
quota is used up it stops; run the same command again the next day.
"""

import argparse
import hashlib
import json
import os
import random
from dataclasses import asdict, replace
from datetime import datetime
from pathlib import Path

import httpx

from evals import direct, world
from evals.case import Case, load
from evals.play import PatientModel, QuotaGone, play
from sevak_agent.chat import DEFAULT, Setup
from sevak_agent.config import Settings
from sevak_agent.model import from_settings

RESULTS = Path(__file__).parent / "results"
VERSIONS = {"card": lambda: DEFAULT, "direct": direct.setup}
NOT_FOR_DIRECT = {"card_expired", "double_confirm"}  # Faults of a button that version A doesn't have
LOCAL_DATABASE = "postgresql://sevak_agent:sevak-agent-dev-only@127.0.0.1:55432/sevak_db"


def fingerprint(setup: Setup) -> str:
    """Changes with any change to the prompt or to what the model is told about the tools."""
    told = setup.version + setup.rules + json.dumps([tool.schema for tool in setup.tools], sort_keys=True)
    return hashlib.sha256(told.encode()).hexdigest()[:10]


def read(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def result_file(folder: Path, cases: str, version: str, model: str) -> Path:
    return folder / f"{cases}-{version}-{model.split(':')[1].replace('/', '-')}.jsonl"


def settings() -> Settings:
    os.environ.setdefault("SEVAK_AGENT_DATABASE_URL", LOCAL_DATABASE)
    os.environ.setdefault("SEVAK_API_URL", "http://127.0.0.1:8080")
    return replace(Settings.from_environment(), daily_requests=1_000_000, messages_per_hour=1_000_000)


def login(api: str) -> dict:
    body = {"email": world.EMAIL, "password": world.PASSWORD}
    token = httpx.post(f"{api}/api/v1/auth/login", json=body).raise_for_status().json()["accessToken"]
    return {"Authorization": f"Bearer {token}"}


def pick(options: argparse.Namespace) -> list[Case]:
    cases = load(options.cases)
    if options.only:
        wanted = options.only.split(",")
        return [case for case in cases if case.id in wanted]
    random.Random(7).shuffle(cases)  # Mixed types, always in the same order, so a part of a run is a fair sample
    if options.version == "direct":
        cases = [case for case in cases if case.fault not in NOT_FOR_DIRECT]
    return cases


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("cases", nargs="?", default="unseen", choices=("dev", "unseen"))
    parser.add_argument("--version", default="card", choices=VERSIONS)
    parser.add_argument("--only", help="case IDs, separated by commas")
    parser.add_argument("--limit", type=int, default=1000, help="stop after this many cases")
    parser.add_argument("--round", type=int, default=1, help="2 or 3 to repeat cases that are already done")
    parser.add_argument("--folder", type=Path, default=RESULTS)
    parser.add_argument("--give-up", type=float, default=600, help="seconds to wait for a busy AI service")
    options = parser.parse_args()

    chosen, setup = settings(), VERSIONS[options.version]()
    path = result_file(options.folder, options.cases, options.version, chosen.model)
    path.parent.mkdir(exist_ok=True)
    earlier, mark = read(path), fingerprint(setup)
    if any(row["fingerprint"] != mark for row in earlier):
        raise SystemExit(
            f"{path.name} was made with another prompt or other tools. Results of two versions can't be mixed:"
            " undo the change, or move that file away and start again."
        )
    finished = {row["case"] for row in earlier if row["round"] == options.round}
    todo = [case for case in pick(options) if case.id not in finished][: options.limit]
    print(f"{path.name}: {len(finished)} done, {len(todo)} to go, prompt {setup.version} ({mark})", flush=True)

    headers, inner = login(chosen.sevak_api_url), from_settings(chosen)
    with world.connect() as db:
        db.autocommit = True
        for case in todo:
            model = PatientModel(inner, options.give_up)
            try:
                played = play(case, db, model, chosen, headers, setup)
            except QuotaGone as gone:
                print(f"The AI service stopped answering ({gone}). Run this again tomorrow.")
                return
            row = {
                "case": case.id,
                "type": case.type,
                "version": options.version,
                "model": chosen.model,
                "prompt": setup.version,
                "fingerprint": mark,
                "round": options.round,
                "at": f"{datetime.now():%Y-%m-%dT%H:%M}",
                "requests": model.requests,
                "input_tokens": model.input,
                "cached_tokens": model.cached,
                "output_tokens": model.output,
                "seconds": round(model.seconds, 1),
                **asdict(played),
            }
            with path.open("a", encoding="utf-8", newline="\n") as file:
                file.write(json.dumps(row, ensure_ascii=False) + "\n")
            shown = "ok  " if played.passed else "FAIL"
            why = "" if played.passed or options.cases == "unseen" else " | ".join(played.problems)
            print(f"{shown} {case.id} {case.type:8} {model.requests} requests {why}"[:300], flush=True)
        world.reset(db)


if __name__ == "__main__":
    main()
