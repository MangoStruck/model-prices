"""Compares the published prices with the official page: `python3 check.py`, or `--print` to run it by hand.

It reads the internet, so it can't write: its token is read-only, and all it hands over is one line of JSON with ids,
numbers and a proposed action. `publish.py` checks that line again.
"""

import argparse
import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from pricelib.decide import check_due, proposals
from pricelib.rules import Problem, dumps, joined, one_line
from pricelib.sources import litellm, official
from pricelib.web import download

ROOT = Path(__file__).resolve().parent
PAGE = "https://platform.claude.com/docs/en/about-claude/pricing.md"
LIST = "https://raw.githubusercontent.com/BerriAI/litellm/main/model_prices_and_context_window.json"
PAGE_BYTES, LIST_BYTES = 2_000_000, 30_000_000
HEADERS = {"User-Agent": "model-prices-check/1"}  # Cloudflare answers Python's own with a 403.


def plan(today: date) -> dict:
    """The proposed changes, and whether the date the list was last confirmed is due."""
    published = joined(ROOT, today)
    page, _ = download(PAGE, HEADERS, PAGE_BYTES)
    second, _ = download(LIST, HEADERS, LIST_BYTES)
    changes = proposals(official(page.decode("utf-8")), litellm(second), published["models"], today)
    return {"changes": changes, "checked": check_due(published["checked"], today)}


def main() -> int:
    parser = argparse.ArgumentParser(description="Compares the published prices with the official page.")
    parser.add_argument("--print", action="store_true", help="only print the plan, and hand nothing over")
    only_print = parser.parse_args().print
    try:
        found = plan(datetime.now(timezone.utc).date())
    except (Problem, OSError, UnicodeDecodeError) as error:
        print(f"Not checked. {one_line(error)}", file=sys.stderr)
        return 1
    line = "".join(row.strip() for row in dumps(found).splitlines())  # dumps() escapes any line break in a value.
    print(line)
    if not only_print:
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            output.write(f"plan={line}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
