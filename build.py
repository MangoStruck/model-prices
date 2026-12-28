"""Builds the site: `python3 build.py --out out`. Cloudflare Pages runs it on every commit to `main`.

A failure exits with status 1 and leaves no output, so the version already online stays.
"""

import argparse
import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from pricelib.rules import Problem, dumps, joined

ROOT = Path(__file__).resolve().parent
MODELS = "v1/models.json"
SITE = ("404.html", "_headers")


def build(repo: Path, out: Path, today: date) -> dict:
    """Writes the site to `out` and returns the published document."""
    clear(out, repo / "site")
    for name in ("functions", "_worker.js"):
        if os.path.lexists(repo / name):
            raise Problem(f"{name}: must not exist. Cloudflare would run it as code, and bill for requests")
    document = joined(repo, today)
    files = read_site(repo / "site") | {MODELS: dumps(document).encode()}
    try:
        for name, data in files.items():
            (out / name).parent.mkdir(parents=True, exist_ok=True)
            (out / name).write_bytes(data)
    except BaseException:
        for name in files:
            (out / name).unlink(missing_ok=True)
        raise
    return document


def clear(out: Path, site: Path) -> None:
    """Removes an earlier build. Refuses a folder that holds anything else, since that would be published too."""
    if out.resolve() == site.resolve():
        raise Problem(f"{out}: holds the site's sources, so it cannot be the output")
    (out / MODELS).unlink(missing_ok=True)
    for path in out.rglob("*"):
        name = path.relative_to(out).as_posix()
        if path.is_symlink() or not (name in SITE or name == "v1" and path.is_dir()):
            raise Problem(f"{path}: is not from an earlier build. Remove it, or choose another output folder")
    for name in SITE:
        (out / name).unlink(missing_ok=True)


def read_site(site: Path) -> dict[str, bytes]:
    """The files served beside the prices: exactly the ones in `SITE`."""
    for path in sorted(site.iterdir()):
        if path.name not in SITE or path.is_symlink() or not path.is_file():
            raise Problem(f"{f'site/{path.name}'!r}: only plain files named {' and '.join(SITE)} belong here")
    return {name: (site / name).read_bytes() for name in SITE}


def main() -> int:
    parser = argparse.ArgumentParser(description="Builds the site.")
    parser.add_argument("--out", required=True, type=Path, help="the folder to write")
    out = parser.parse_args().out
    try:
        document = build(ROOT, out, datetime.now(timezone.utc).date())
    except (Problem, OSError) as error:
        print(f"Not built. {error}", file=sys.stderr)
        return 1
    print(f"Built {out / MODELS}: {len(document['models'])} models, revised {document['revised']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
