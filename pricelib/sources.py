"""Reads Anthropic's pricing page and LiteLLM's public list into price entries, written as in `prices/`.

The page decides, so anything on it that is not understood stops the run. LiteLLM's list can only confirm a price,
so a row of it that cannot be used is skipped.
"""

import json
import re
from datetime import date
from decimal import Decimal
from itertools import groupby

from pricelib.rules import Problem, check_model

_PAGE_PRICES = "## Model pricing"
_PAGE_COLUMNS = {"input": "Base input tokens", "cacheWrite5m": "5m cache writes", "cacheWrite1h": "1h cache writes",
                 "cacheRead": "Cache hits and refreshes", "output": "Output tokens"}
_PAGE_FAST = "### Fast mode pricing"

_MARKUP = re.compile(r"```|~~~|<(?!/?(?:sup|Note|Tip)\b)[A-Za-z/!?]")  # All but the three tags the page uses today.
_EXPLAINED = ("* **MTok:**", "*<sup>")  # The legend and the footnotes, which mention prices but list none.
_MARKS = re.compile(r"(?:<sup>[0-9]+</sup>)+(?= |$)")  # Footnote marks, but never inside a price or a version.
_NAME = re.compile(r"Claude(?: (?:[A-Z][A-Za-z]*|[0-9]+(?:\.[0-9]+)*))+")  # Not "Claude Opus 5.6 and Claude Opus 5.5".
# Words that say when a price starts or ends. In small letters, "may" is not a month.
_TIMED = re.compile(r"\b(?:(?i:from|through|until|starting|jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|june?|"
                    r"july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)|May|MAY)\b")
_PROMPTS = re.compile(r"\(for prompts (up to|over) ([0-9]{1,3}(?:,[0-9]{3})*) tokens\)")
_PRICE = re.compile(r"\$([0-9]{1,9}(?:\.[0-9]{1,9})?)(?: USD)? / MTok")

_LISTED = {"input": "input_cost_per_token", "cacheWrite5m": "cache_creation_input_token_cost",
           "cacheWrite1h": "cache_creation_input_token_cost_above_1hr", "cacheRead": "cache_read_input_token_cost",
           "output": "output_cost_per_token"}
_LISTED_LONG = re.compile(rf"(?:{'|'.join(_LISTED.values())})_above_([0-9]+)k_tokens")
_LISTED_OTHER = re.compile(r"tiered_pricing|_above_.+_tokens(?!_batches$)")  # Unless it is one of the above.
_DATED = re.compile(r"-[0-9]{8}$")  # A snapshot, which is priced as the model it belongs to.


def official(markdown: str) -> dict[str, dict]:
    """Each model on Anthropic's pricing page, by id."""
    lines = markdown.split("\n")  # Not splitlines(), which also breaks lines at characters Markdown does not.
    fast_section = _section(lines, _PAGE_FAST)  # Taken out first, in case it is inside the other section.
    prices_section = _section(lines, _PAGE_PRICES)
    # Models could move to a table of their own. The fast mode table's column names are too common to look for.
    for header in _headers(lines):
        if _PAGE_COLUMNS["input"] in _cells(header):
            raise Problem(f"{_PAGE_PRICES}: a table outside this section also has the column "
                          f"{_PAGE_COLUMNS['input']!r}: {header!r}")
    rows = {}  # By id, then by the prompts a row is for.
    for name, *cells in _table(prices_section, _PAGE_PRICES, ["Model", *_PAGE_COLUMNS.values()]):
        model_id, prompts, limit = _model(_PAGE_PRICES, name)
        if prompts in rows.setdefault(model_id, {}):
            raise Problem(f"{_PAGE_PRICES}: {name!r} is there twice")
        prices = {field: _dollars(_PAGE_PRICES, name, cell) for field, cell in zip(_PAGE_COLUMNS, cells)}
        rows[model_id][prompts] = limit, prices
    found = {model_id: _joined(model_id, kinds) for model_id, kinds in rows.items()}
    for name, *cells in _table(fast_section, _PAGE_FAST, ["Model", "Input", "Output"]):
        model_id, prompts, _ = _model(_PAGE_FAST, name)
        entry = found.get(model_id)
        if prompts or entry is None or "fast" in entry:
            raise Problem(f"{_PAGE_FAST}: {name!r} must be the one row of a model that has a price")
        price_in, price_out = (_dollars(_PAGE_FAST, name, cell) for cell in cells)
        entry["fast"] = price_in / entry["input"]
        if entry["fast"] != price_out / entry["output"]:
            raise Problem(f"{_PAGE_FAST}: {name!r} multiplies input and output differently")
        _check(_PAGE_FAST, model_id, entry)
    return found


def litellm(data: bytes) -> dict[str, dict]:
    """Each Claude model in LiteLLM's list that can be used, by id."""
    source = "LiteLLM's list"
    try:
        # Not `rules.parse_json`: a key repeated in some other provider's row is no reason to stop.
        rows = json.loads(data.decode("utf-8"), parse_int=Decimal, parse_float=Decimal)
    except (ValueError, ArithmeticError, RecursionError) as error:
        raise Problem(f"{source}: is not readable JSON: {error}") from None
    if not isinstance(rows, dict):
        raise Problem(f"{source}: must be a JSON object")
    found = {}
    for model_id, row in rows.items():
        if _DATED.search(model_id) or not isinstance(row, dict) or row.get("litellm_provider") != "anthropic":
            continue
        try:
            entry = _listed(row)
            _check(source, model_id, entry)
        except (Problem, ArithmeticError):
            continue
        found[model_id] = entry
    if not found:
        raise Problem(f"{source}: has no Claude model that can be used")
    return found


def _section(lines: list[str], heading: str) -> list[str]:
    """Takes a heading and all that is under it out of the page's lines. Returns what was under it.

    Smaller headings are under it too, so a table moved below one is still found.
    """
    places = [index for index, line in enumerate(lines) if line.strip() == heading]
    if len(places) != 1:
        raise Problem(f"{heading}: must be on the page once, not {len(places)} times")
    start = places[0]
    next_heading = re.compile(f" {{0,3}}#{{1,{heading.count('#')}}} ")  # Of the same size or bigger.
    end = next((index for index in range(start + 1, len(lines)) if next_heading.match(lines[index])), len(lines))
    section = [line.strip() for line in lines[start + 1:end]]
    del lines[start:end]
    return section


def _table(section: list[str], heading: str, columns: list[str]) -> list[list[str]]:
    """The rows of the one table in a section, as cells without footnote marks. Prices anywhere else are refused."""
    for line in section:
        if _MARKUP.search(line):
            raise Problem(f"{heading}: {line!r} is HTML or code, which could hide a price")
        if "$" in line and "|" not in line and not line.startswith(_EXPLAINED):
            raise Problem(f"{heading}: {line!r} has a price outside the table")
    tables = _tables(section)
    if len(tables) != 1:
        raise Problem(f"{heading}: must have one table under it, smaller headings included, not {len(tables)}")
    rows = []
    for line in tables[0]:
        cells = _cells(line)
        if len(cells) != len(columns) + 2 or cells[0] or cells[-1]:
            raise Problem(f"{heading}: {line!r} is not a row of {len(columns)} cells")
        rows.append(cells[1:-1])
    if rows[0] != columns:
        raise Problem(f"{heading}: the columns must be {columns}, not {rows[0]}")
    if len(rows) < 3 or not all(re.fullmatch(":?-+:?", cell) for cell in rows[1]):
        raise Problem(f"{heading}: the table must have a line of dashes and at least one row")
    return rows[2:]


def _tables(lines: list[str]) -> list[list[str]]:
    """The tables in some lines, each as its lines."""
    # Only an empty line ends a table, and a row may have lost its first "|", so any "|" counts.
    blocks = [list(block) for filled, block in groupby((line.strip() for line in lines), key=bool) if filled]
    return [block for block in blocks if any("|" in line for line in block)]


def _headers(lines: list[str]) -> list[str]:
    """Every line that could be the header of a table: the first of each in `_tables`, and any above a line of dashes.

    A table can start right below another one, a heading or a sentence, so the first is not enough.
    """
    found = [next(line for line in table if "|" in line) for table in _tables(lines)]
    for line, below in zip(lines, lines[1:]):
        if "|" in line and "-" in below and not below.strip("|:-> \t\r"):
            found.append(line.strip())
    return found


def _cells(line: str) -> list[str]:
    """What is between the "|"s of a line, without footnote marks."""
    return [_MARKS.sub("", " ".join(cell.split())) for cell in line.split("|")]


def _model(heading: str, cell: str) -> tuple[str, str, Decimal]:
    """The id a name stands for, and the prompts its row is for: "up to" or "over" some tokens, or "" and 0 for all."""
    name, before = cell, None
    while name != before:  # Notes can hold notes, so the innermost go first.
        name, before = re.sub(r"\([^()]*\)", " ", name), name
    name = " ".join(name.split())
    if not _NAME.fullmatch(name):
        raise Problem(f"{heading}: {cell!r} is not the name of one Claude model")
    if _TIMED.search(cell):
        raise Problem(f"{heading}: {cell!r} says when its price starts or ends, which this can't read")
    limits = _PROMPTS.findall(cell)
    if len(limits) > 1 or not limits and re.search("prompt|token", cell, re.IGNORECASE):
        raise Problem(f"{heading}: {cell!r} does not say in known words which prompts it is for")
    prompts, limit = limits[0] if limits else ("", "0")
    return re.sub("[ .]", "-", name.lower()), prompts, Decimal(limit.replace(",", ""))


def _dollars(heading: str, name: str, cell: str) -> Decimal:
    price = _PRICE.fullmatch(cell)
    if not price:
        raise Problem(f"{heading}: {name!r} has {cell!r}, which is not a price like '$4 / MTok'")
    return Decimal(price[1])


def _joined(model_id: str, rows: dict[str, tuple[Decimal, dict]]) -> dict:
    """One price entry from a model's one row, or from its two rows for shorter and longer prompts."""
    if set(rows) == {""}:
        _, entry = rows[""]
    elif set(rows) == {"up to", "over"} and rows["up to"][0] == rows["over"][0]:
        _, entry = rows["up to"]
        limit, longer = rows["over"]
        entry["longPrompt"] = {"over": limit} | longer
    else:
        raise Problem(f"{_PAGE_PRICES}: {model_id} needs either one row, or one for prompts up to and one for prompts "
                      f"over the same number of tokens")
    _check(_PAGE_PRICES, model_id, entry)
    return entry


def _listed(row: dict) -> dict:
    """The price entry in a row of LiteLLM's list."""
    if any(_LISTED_OTHER.search(field) and not _LISTED_LONG.fullmatch(field) for field in row):
        raise Problem("a long-prompt price is written in a way that is not known")
    entry = _per_million(row)
    limits = {field[1] for field in map(_LISTED_LONG.fullmatch, row) if field}
    if len(limits) > 1:
        raise Problem("there is more than one long-prompt price")
    for limit in limits:
        entry["longPrompt"] = {"over": Decimal(limit) * 1000} | _per_million(row, f"_above_{limit}k_tokens")
    other = row.get("provider_specific_entry")
    if isinstance(other, dict) and "fast" in other:
        entry["fast"] = other["fast"]
    return entry


def _per_million(row: dict, suffix: str = "") -> dict[str, Decimal]:
    prices = {}
    for name, field in _LISTED.items():
        price = row.get(field + suffix)
        if not isinstance(price, Decimal):
            raise Problem(f"{field}{suffix} is not a number")
        prices[name] = price * 1_000_000
    return prices


def _check(source: str, model_id: str, entry: dict) -> None:
    """Applies the rules a price file must pass. Its date plays no part, so any will do."""
    try:
        check_model(model_id, {"revised": date.min.isoformat(), "prices": [entry]}, date.min)
    except Problem as error:
        raise Problem(f"{source}: {error}") from None
