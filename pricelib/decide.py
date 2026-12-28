"""Compares the two sources with the published prices and says what to do about each difference.

Only a new model that both sources agree on may be published without the owner. Everything else is proposed.
"""

import hashlib
from datetime import date, timedelta

from pricelib.rules import dumps

MOST_NEW = 4  # New models in one run. More than this looks like a page we misread.


def proposals(official: dict[str, dict], second: dict[str, dict], published: dict[str, list[dict]],
              today: date) -> list[dict]:
    """The changes that would bring `published` up to date with the official page, at most one per model.

    `official` and `second` come from `sources`. `published` holds each model's entries, oldest first, as in the
    published document. A model or a fast mode that is only in `published` stays, because older usage needs it.
    """
    many = sum(model_id not in published for model_id in official) > MOST_NEW
    found = []
    for model_id, entry in official.items():
        if model_id in published:
            why, entry = _changed(entry, published[model_id], today)
        elif many:
            why = "many"
        else:
            why = "new" if _agree(entry, second.get(model_id, {})) else "unconfirmed"
        if why:
            found.append({"do": "publish" if why == "new" else "propose", "id": model_id, "entry": entry, "why": why})
    return found


def branch(model_id: str, published: list[dict], entry: dict) -> str:
    """The branch for one change to one model: from the entries published now to the new one, whatever its date.

    The owner's answer to a change is found by this name, so it must come out the same on every run.
    """
    change = dumps({"prices": [*published, _without(entry, "from")]})
    return f"price/{model_id}-{hashlib.sha256(change.encode()).hexdigest()[:8]}"


def check_due(checked: str, today: date) -> bool:
    """Whether the date the list was last confirmed is over 7 days old.

    That weekly commit must happen: GitHub switches off a schedule after 60 days without one.
    """
    return today - date.fromisoformat(checked) > timedelta(days=7)


def _agree(entry: dict, second: dict) -> bool:
    """Whether LiteLLM has the same prices. It need not list a fast mode, but must not list a different one."""
    return _with_fast(second, entry) == entry


def _changed(entry: dict, held: list[dict], today: date) -> tuple[str, dict]:
    """Why a published model needs a new entry, and that entry, or "" when it needs none."""
    day = today.isoformat()
    current = [old for old in held if old.get("from", "") <= day][-1]
    waiting = [old for old in held if old.get("from", "") > day]
    if any(_with_fast(entry, old) == _without(old, "from") for old in (current, *waiting)):
        return "", entry
    entry = _with_fast(entry, current)
    why = "fast" if _without(entry, "fast") == _without(current, "from", "fast") else "price"
    return why, entry | {"from": day}


def _with_fast(entry: dict, other: dict) -> dict:
    """The entry, with the other one's fast mode if it lists none itself."""
    return {"fast": other["fast"]} | entry if "fast" in other else entry


def _without(entry: dict, *fields: str) -> dict:
    return {name: value for name, value in entry.items() if name not in fields}
