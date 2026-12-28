"""Checks that the current commit can replace an older one: `python3 follows.py --base <commit>`.

A Mac refuses a price file dated before the one it holds. So undoing a price with GitHub's Revert button, which
brings the old date back, would leave every Mac on the wrong price. This fails first and says which date to set.
Both commits are read through git, so nothing is checked out.
"""

import argparse
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from pricelib.rules import MODEL_ID, Problem, check_follows, check_recent, parse_json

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


def model_files(commit: str) -> dict[str, bytes]:
    """Each model file in a commit, by model id. Empty when the commit has no `prices/` folder."""
    found = {}
    for path in git("ls-tree", "-z", "--name-only", commit, "prices/").decode(errors="replace").split("\0"):
        model_id = path.removeprefix("prices/").removesuffix(".json")
        if path == f"prices/{model_id}.json" and MODEL_ID.fullmatch(model_id):
            found[model_id] = git("show", f"{commit}:{path}")
    return found


def dates_before(commit: str, today: date) -> dict[str, str]:
    """Each model's `revised`, or "" for a date the build refuses. That one was never published."""
    dates = {}
    for model_id, data in model_files(commit).items():
        file = f"prices/{model_id}.json"
        try:
            dates[model_id] = parse_json(data, file).get("revised")
            check_recent(file, "revised", dates[model_id], today)
        except Problem:
            dates[model_id] = ""
    return dates


def dates_after(commit: str) -> dict[str, str]:
    """Each model's `revised` as written. `check_follows` refuses one it cannot read."""
    return {model_id: parse_json(data, f"prices/{model_id}.json").get("revised")
            for model_id, data in model_files(commit).items()}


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
