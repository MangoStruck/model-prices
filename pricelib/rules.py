"""The rules a price must pass before it is published, and the one document the site serves.

GaugeGlass applies the same rules to what it downloads and drops what fails them. Here a failure stops the
build instead, so the version already online stays. Three rules are only here: an unknown field is an error, because
it is a typo, so is a field written twice, and so is a number of over 20 digits, because a few very long ones could
fill the file.

Values are quoted with repr() in messages, so text from a file cannot start a new line in a job's log.
"""

import json
import re
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

# Without a snapshot date: the app drops the date from an id before it looks up the price, so it would never find one.
MODEL_ID = re.compile(r"^(?!.*-[0-9]{8}$)claude-[a-z0-9-]{1,60}$")
PRICES = ("input", "cacheWrite5m", "cacheWrite1h", "cacheRead", "output")
MAX_BYTES = 262_144  # The app stops reading here.
MOST_DIGITS = 20

_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


class Problem(Exception):
    """A refusal. The message names the file and the field."""


def one_line(message: object) -> str:
    """A message as one short line for a job's log, which GitHub can't take for a command.

    GitHub runs a line that starts with "::", and one that has "##[" anywhere.
    """
    return " ".join(str(message).split())[:2000].replace("::", ": :").replace("##[", "# #[")


def check_model(model_id: str, doc: dict, today: date) -> None:
    """Refuses a model's file, `{"revised": day, "prices": [entry, ...]}`, unless every rule holds."""
    if not (isinstance(model_id, str) and MODEL_ID.fullmatch(model_id)):
        raise Problem(f"{f'prices/{model_id}.json'!r}: the name must be a Claude model's id without a snapshot date")
    file = f"prices/{model_id}.json"
    _check_fields(file, "", doc, required=("revised", "prices"))
    check_recent(file, "revised", doc["revised"], today)
    entries = doc["prices"]
    if not isinstance(entries, list) or not entries:
        raise Problem(f"{file}: prices must be a list with at least one entry")
    previous = ""
    for index, entry in enumerate(entries):
        where = f"prices[{index}]"
        _check_fields(file, where, entry, required=PRICES, optional=("from", "fast", "longPrompt"))
        _check_prices(file, where, entry)
        if "fast" in entry and not (_is_number(entry["fast"]) and 1 <= entry["fast"] <= 10):
            raise Problem(f"{file}: {where}.fast must be a number from 1 to 10 in at most {MOST_DIGITS} digits, not "
                          f"{entry['fast']!r}")
        if "longPrompt" in entry:
            _check_long_prompt(file, f"{where}.longPrompt", entry["longPrompt"])
        if index == 0:
            if "from" in entry:
                raise Problem(f"{file}: {where}.from must be left out: the first price covers all earlier usage")
            continue
        start = entry.get("from")
        _check_day(file, f"{where}.from", start)
        if start <= previous:
            raise Problem(f"{file}: {where}.from is {start}, which must be later than {previous}, the entry before it")
        previous = start


def check_recent(file: str, field: str, value: object, today: date) -> None:
    """Refuses anything but a day no more than 2 days ahead, so a mistyped year cannot block later corrections."""
    _check_day(file, field, value)
    if date.fromisoformat(value) > today + timedelta(days=2):
        raise Problem(f"{file}: {field} is {value}, more than 2 days after today, {today}")


def check_follows(before: dict[str, str], after: dict[str, str]) -> None:
    """Refuses a change that Macs holding the older file would not take. Both map a model id to its `revised`.

    `before` holds what was published. Anything there that is not a date, such as "", holds nothing back, so a caller
    that finds an unreadable date must first look for the one published before it, as `follows.py` does.
    """
    for model_id, revised in after.items():
        _check_day(f"prices/{model_id}.json", "revised", revised)
    newest = max((revised for revised in before.values() if _is_day(revised)), default="")
    fix = f"Set revised to today's date, or to {newest} if that is later." if newest else "Set revised to today's date."
    for model_id in before:
        if model_id not in after:
            raise Problem(f"prices/{model_id}.json: the file is gone, but models are never removed. "
                          f"Put it back with the right price. {fix}")
    if max(after.values(), default="") < newest:
        files = ", ".join(f"prices/{model_id}.json" for model_id in before if before[model_id] == newest)
        raise Problem(f"{files}: revised went back from {newest}, so every Mac that has the newer file would refuse "
                      f"this one. {fix}")


def joined(repo: Path, today: date) -> dict:
    """The whole published document, from `prices/` and `checked.json`."""
    folder = repo / "prices"
    if folder.is_symlink() or not folder.is_dir():
        raise Problem("prices: must be a folder")
    models, revised = {}, ""
    for path in sorted(folder.iterdir()):
        if path.suffix != ".json" or not MODEL_ID.fullmatch(path.stem):
            raise Problem(f"{f'prices/{path.name}'!r}: only <model id>.json belongs here, without a snapshot date")
        doc = read_json(path)
        check_model(path.stem, doc, today)
        models[path.stem] = doc["prices"]
        revised = max(revised, doc["revised"])
    if not models:
        raise Problem("prices: holds no model")
    checked = read_json(repo / "checked.json")
    _check_fields("checked.json", "", checked, required=("checked",))
    check_recent("checked.json", "checked", checked["checked"], today)
    document = {"schema": 1, "revised": revised, "checked": checked["checked"], "models": models}
    size = len(dumps(document).encode())
    if size > MAX_BYTES:
        raise Problem(f"v1/models.json: is {size} bytes, over the {MAX_BYTES} the app reads")
    return document


def read_json(path: Path) -> dict:
    """A JSON object from a plain file. Numbers are exact `Decimal`s, and a repeated key is refused."""
    if path.is_symlink() or not path.is_file():
        raise Problem(f"{path.name}: is missing or is not a plain file")
    return parse_json(path.read_bytes(), path.name)


def parse_json(data: bytes, name: str) -> dict:
    """What `read_json` does, for bytes already read. `name` is the file to blame."""
    try:
        found = json.loads(data.decode("utf-8"), parse_int=Decimal, parse_float=Decimal,
                           parse_constant=_refuse_constant, object_pairs_hook=_refuse_repeats)
    except (ValueError, ArithmeticError, RecursionError) as error:
        raise Problem(f"{name}: is not readable JSON: {error}") from None
    if not isinstance(found, dict):
        raise Problem(f"{name}: must be a JSON object")
    return found


def dumps(doc: dict) -> str:
    """JSON with sorted keys, two-space indents, a final newline and plain decimals: `0.2`, never `2E-1`."""
    return _written(doc, "\n") + "\n"


def _written(value: object, newline: str) -> str:
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise Problem(f"{value} is not a number JSON can hold")
        text = format(value, "f")
        return text.rstrip("0").rstrip(".") if "." in text else text
    if value is None or isinstance(value, (str, int)):
        return json.dumps(value)
    inner = newline + "  "
    if isinstance(value, dict):
        rows, ends = [f"{json.dumps(key)}: {_written(value[key], inner)}" for key in sorted(value)], "{}"
    elif isinstance(value, list):
        rows, ends = [_written(item, inner) for item in value], "[]"
    else:
        raise TypeError(f"cannot write a {type(value).__name__}")
    return ends[0] + inner + ("," + inner).join(rows) + newline + ends[1] if rows else ends


def _refuse_constant(name: str) -> None:
    raise ValueError(f"{name} is not a number")


def _refuse_repeats(pairs: list[tuple[str, object]]) -> dict:
    found = {}
    for key, value in pairs:
        if key in found:
            raise ValueError(f"{key!r} appears twice")
        found[key] = value
    return found


def _is_day(value: object) -> bool:
    """A real day written exactly YYYY-MM-DD. `fromisoformat` alone also takes 20261225 and 2026-W52-5."""
    if not (isinstance(value, str) and _DAY.fullmatch(value)):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _is_number(value: object) -> bool:
    """A finite number that takes at most 20 digits to write out."""
    if not (isinstance(value, Decimal) and value.is_finite() and abs(value.adjusted()) < MOST_DIGITS):
        return False  # So one like 1E+999999999 is never written out to count its digits.
    return sum(map(str.isdigit, _written(value, ""))) <= MOST_DIGITS


def _check_day(file: str, field: str, value: object) -> None:
    if not _is_day(value):
        raise Problem(f"{file}: {field} must be a real date written YYYY-MM-DD, not {value!r}")


def _check_fields(file: str, where: str, value: object, required: tuple, optional: tuple = ()) -> None:
    if not isinstance(value, dict):
        raise Problem(f"{file}: {where or 'the file'} must be a JSON object")
    prefix = f"{where}." if where else ""
    for name in required:
        if name not in value:
            raise Problem(f"{file}: {prefix}{name} is missing")
    for name in value:
        if name not in required and name not in optional:
            raise Problem(f"{file}: {f'{prefix}{name}'!r} is not a known field")


def _check_prices(file: str, where: str, entry: dict) -> None:
    for name in PRICES:
        value = entry[name]
        if not (_is_number(value) and 0 < value <= 1000):
            raise Problem(f"{file}: {where}.{name} must be a number above 0 and at most 1000, in at most {MOST_DIGITS} "
                          f"digits, not {value!r}")
    if entry["cacheRead"] > entry["input"]:
        raise Problem(f"{file}: {where}.cacheRead is {entry['cacheRead']}, above the input price, {entry['input']}")


def _check_long_prompt(file: str, where: str, value: object) -> None:
    _check_fields(file, where, value, required=("over", *PRICES))
    over = value["over"]
    # The app reads the token count as a 64-bit whole number.
    if not (_is_number(over) and 0 < over < 2**63 and over == over.to_integral_value()):
        raise Problem(f"{file}: {where}.over must be a whole number of tokens above 0, in at most {MOST_DIGITS} "
                      f"digits, not {over!r}")
    _check_prices(file, where, value)
