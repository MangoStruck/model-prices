"""Checks that the published address serves what `main` holds: `python3 live.py`.

This is what notices a failed Cloudflare build, a lapsed domain, or a setting there that blocks the file.
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from follows import git
from pricelib.rules import MAX_BYTES, Problem, joined, one_line, parse_json
from pricelib.web import download

ROOT = Path(__file__).resolve().parent
URL = "https://prices.mangostruck.com/v1/models.json"
# Exactly what the app sends, so whatever blocks the app fails here too.
HEADERS = {"Accept": "application/json", "Accept-Language": "en", "User-Agent": "GaugeGlass"}
WAIT = timedelta(minutes=30)  # A commit takes a few minutes to reach the address.


def served() -> bytes:
    """What the address serves. Raises `Problem` for an answer the app would refuse, such as a redirect."""
    body, kind = download(URL, HEADERS, MAX_BYTES, redirects=False)
    if kind != "application/json":
        raise Problem(f"{URL}: answered with {kind!r}, not JSON")
    return body


def same(found: bytes | None, expected: dict) -> bool:
    try:
        return found is not None and parse_json(found, URL) == expected
    except Problem:
        return False


def verdict(found: bytes | None, expected: dict, main_age: timedelta) -> str | None:
    """Why the job must fail, or None. `found` is None when there was no answer to use."""
    # A commit dated ahead by a wrong clock counts by its distance, or it would hide every failure until that day.
    if same(found, expected) or abs(main_age) < WAIT:
        return None
    return (f"{URL} does not serve what main holds, and main has not changed for 30 minutes or more. Look at "
            "Cloudflare's last build, then at the domain, then at its bot settings.")


def main() -> int:
    now = datetime.now(timezone.utc)
    try:
        expected = joined(ROOT, now.date())  # What build.py publishes.
        newest = datetime.fromtimestamp(int(git("log", "-1", "--first-parent", "--format=%ct")), timezone.utc)
    except (Problem, OSError) as error:
        print(f"main can't be published. {one_line(error)}", file=sys.stderr)
        return 1
    try:
        found = served()
    except Problem as error:
        print(f"No answer the app would take. {one_line(error)}", file=sys.stderr)
        found = None
    failure = verdict(found, expected, now - newest)
    if failure:
        print(failure, file=sys.stderr)
        return 1
    if same(found, expected):
        print(f"{URL} serves what main holds.")
    else:
        print(f"{URL} does not serve what main holds yet. main changed under 30 minutes ago, so this pass proves "
              "nothing. The next run decides.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
