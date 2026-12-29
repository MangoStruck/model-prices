"""Checks that the current commit can replace an older one: `python3 follows.py --base <commit>`.

A Mac refuses a price file dated before the one it holds. So undoing a price with GitHub's Revert button, which
brings the old date back, would leave every Mac on the wrong price. This fails first and says which date to set.
Everything is read through git, so nothing is checked out. It needs the whole history, not a shallow clone.
"""

import argparse
import subprocess
import sys
from datetime import date, datetime, timezone
from functools import lru_cache
from pathlib import Path

from pricelib.rules import MODEL_ID, Problem, check_follows, check_model, parse_json

ROOT = Path(__file__).resolve().parent


def git(*words: str) -> bytes:
    done = subprocess.run(["git", *words], cwd=ROOT, capture_output=True)
    if done.returncode:
        raise Problem(f"git {words[0]} failed: {done.stderr.decode(errors='replace').strip()}")
    return done.stdout


def resolve(base: str) -> str:
    """The full id of the commit `base` names. Never read as an option, whatever it starts with."""
    try:
        return git("rev-parse", "--verify", "--quiet", "--end-of-options", f"{base}^{{commit}}").decode().strip()
    except Problem:
        raise Problem(f"--base: {base!r} is not a commit here") from None


def model_files(commit: str) -> dict[str, str]:
    """The git object of each model file in a commit, by model id. Empty when it has no `prices/` folder."""
    found = {}
    for row in git("ls-tree", "-z", commit, "prices/").decode(errors="replace").split("\0")[:-1]:
        details, path = row.split("\t", 1)
        model_id = path.removeprefix("prices/").removesuffix(".json")
        if path == f"prices/{model_id}.json" and MODEL_ID.fullmatch(model_id):
            found[model_id] = details.split()[2]
    return found


@lru_cache(maxsize=None)
def model_in(model_id: str, file: str) -> dict:
    """The model file a git object holds, as written. Most commits share most files, so each is read once."""
    return parse_json(git("show", file), f"prices/{model_id}.json")


def dates_before(base: str, today: date) -> dict[str, str]:
    """The newest date of each model file up to `base` that passed the rules, and so may have reached a Mac.

    Looking at `base` alone is not enough. Macs keep the newest file they took, so a file that was then broken,
    dated back or deleted must not hide the date before it. First parents only: on `main`, those are the commits the
    site was built from. A file the build refused reached nobody. So a mistyped year does not block its own
    correction, and a model whose file never passed is left out and may be deleted.

    A commit can be built again until the next one replaces it, and `base` still can be today. So its files are judged
    by that day, or by its own when a wrong clock makes that the later one.
    """
    dates, replaced = {}, today
    for row in git("rev-list", "--first-parent", "--timestamp", base).decode().splitlines():  # Newest first.
        seconds, commit = row.split()
        made = datetime.fromtimestamp(int(seconds), timezone.utc).date()
        for model_id, file in model_files(commit).items():
            try:
                doc = model_in(model_id, file)
                check_model(model_id, doc, min(max(made, replaced), today))
            except Problem:
                continue
            dates[model_id] = max(dates.get(model_id, ""), doc["revised"])
        replaced = made
    return dates


def dates_after(commit: str) -> dict[str, str]:
    """Each model's `revised` as written. `check_follows` refuses one it cannot read."""
    return {model_id: model_in(model_id, file).get("revised") for model_id, file in model_files(commit).items()}


def main() -> int:
    parser = argparse.ArgumentParser(description="Checks that the current commit can replace an older one.")
    parser.add_argument("--base", required=True, help="the commit to compare with")
    base = parser.parse_args().base
    try:
        check_follows(dates_before(resolve(base), datetime.now(timezone.utc).date()), dates_after("HEAD"))
    except Problem as error:
        print(f"This commit cannot replace {base}. {error}", file=sys.stderr)
        return 1
    print(f"This commit can replace {base}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
