"""Carries out the plan `check.py` made: `PLAN=<its line of JSON> python3 publish.py`.

This is the one job that can write here, so it trusts nothing it is handed. `accept` checks every id and number again
and decides for itself what may reach `main` without the owner: a model with no price file, at most 4 in a run.
Everything else becomes a pull request, which only the owner merges.

It never forces, edits, reopens or deletes anything, so it is safe to start again after a run that died half way.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from functools import partial
from pathlib import Path

from follows import dates_after, dates_before, git
from pricelib.decide import MOST_NEW, branch, check_due
from pricelib.rules import MODEL_ID, Problem, check_follows, check_model, dumps, joined, one_line, parse_json

ROOT = Path(__file__).resolve().parent
OWNER, REPOSITORY = "MangoStruck", "MangoStruck/model-prices"
BOT = "github-actions[bot]", "41898282+github-actions[bot]@users.noreply.github.com"
MAIN = "refs/remotes/origin/main"
MOST_CHANGES = 40
PAGE = "https://platform.claude.com/docs/en/about-claude/pricing"

# Why a change waits for the owner: the title of its pull request, and what that says first.
REASONS = {
    "unconfirmed": ("Add prices for {}", "This model is new on the official page, and LiteLLM's list lacks it or has "
                    "other prices. If the two agree while this is open and its prices are unedited, the job publishes "
                    "the model and closes this."),
    "many": ("Add prices for {}", "This model is new on the official page. It waits for you because there were more "
             "than 4 new ones at once, which a misread page looks like, or because an earlier run stopped half way."),
    "price": ("Change the price of {}", "The official page has a new price for this model."),
    "fast": ("Change the fast mode of {}", "The official page has a new fast mode for this model."),
}
NEEDS_FILE = ("price", "fast")  # The others need a model without one.
KINDS = (("publish", "new"), *(("propose", why) for why in REASONS))


def accept(plan: str, repo: Path, today: date) -> dict:
    """The plan, without the changes that are already published. Raises `Problem` before anything is written."""
    found = parse_json(plan.encode(errors="surrogatepass"), "the plan")
    if set(found) != {"changes", "checked"} or not isinstance(found["checked"], bool):
        raise Problem("the plan must hold changes, checked (true or false), and nothing else")
    if not isinstance(found["changes"], list) or len(found["changes"]) > MOST_CHANGES:
        raise Problem(f"the plan's changes must be a list of at most {MOST_CHANGES}")
    published = joined(repo, today)
    kept, ids = [], set()
    for change in found["changes"]:
        if not isinstance(change, dict) or set(change) != {"do", "id", "entry", "why"}:
            raise Problem("a change in the plan must hold do, id, entry, why, and nothing else")
        model_id, entry = change["id"], change["entry"]
        if not (isinstance(model_id, str) and MODEL_ID.fullmatch(model_id)) or model_id in ids:
            raise Problem(f"the plan: {model_id!r} is not a model id, or is there twice")
        ids.add(model_id)
        if (change["do"], change["why"]) not in KINDS or not isinstance(entry, dict):
            raise Problem(f"the plan: the change to {model_id} is not of a known kind")
        held = published["models"].get(model_id, [])
        if held and prices(held[-1]) == prices(entry):
            continue
        if bool(held) != (change["why"] in NEEDS_FILE):
            raise Problem(f"the plan: {model_id} has {'a' if held else 'no'} price file, so it can't be a "
                          f"{change['why']!r} change")
        if bool(held) != ("from" in entry):
            raise Problem(f"the plan: {model_id} must have a from if it has a price file, and none if not")
        # Yesterday, because a run can cross midnight. Any other day could replace an old price.
        if held and entry["from"] not in (today.isoformat(), (today - timedelta(days=1)).isoformat()):
            raise Problem(f"the plan: {model_id} must start today or yesterday, not {entry['from']!r}")
        check_model(model_id, {"revised": today.isoformat(), "prices": placed(held, entry)}, today)
        kept.append(change)
    added = sum(change["why"] not in NEEDS_FILE for change in kept)
    if added > MOST_NEW and any(change["do"] == "publish" for change in kept):
        raise Problem(f"the plan publishes a model, but has {added} new ones. Over {MOST_NEW}, all wait for the owner")
    return {"changes": kept, "checked": found["checked"] and check_due(published["checked"], today)}


def prices(entry: dict) -> dict:
    """An entry without the day it starts."""
    return {name: value for name, value in entry.items() if name != "from"}


def placed(held: list[dict], entry: dict) -> list[dict]:
    """A model's entries with a new one in date order, in place of one that starts the same day."""
    day = entry.get("from", "")
    return [*(old for old in held if old.get("from", "") < day), entry,
            *(old for old in held if old.get("from", "") > day)]


def own_pulls(answer: list[dict]) -> list[dict]:
    """The pull requests from this repository's own branches, as `step` wants them. Anyone can open one from a fork."""
    found = []
    for pull in answer:
        if (pull["head"]["repo"] or {}).get("full_name") == REPOSITORY:  # There is no repo once a fork is deleted.
            lines = (pull["body"] or "").splitlines()
            reasons = [why for why in REASONS if f"Reason: {why}" in lines]
            found.append({"number": pull["number"], "state": "MERGED" if pull["merged_at"] else pull["state"].upper(),
                          "why": reasons[0] if len(reasons) == 1 else None, "head": pull["head"]["sha"]})
    return found


def step(change: dict, found_at: str, pulls: list[dict], branch_file: dict | None) -> str:
    """What to do about a change. One pull request, in any state, is the owner's to answer, so there is no second.

    The one exception is a new model whose request was opened because the sources disagreed. Once they agree, and while
    it is open and its prices are unedited, the job publishes the model.

    `found_at` is the commit `branch_file` was read from, or "" when there is no branch. A request that GitHub says is
    at another commit was changed since, so it counts as edited.
    """
    if pulls:
        waiting = [(pull["state"], pull["why"]) for pull in pulls] == [("OPEN", "unconfirmed")]
        unedited = (pulls[0]["head"] == found_at and branch_file is not None
                    and branch_file.get("prices") == [change["entry"]])
        return "commit-and-close" if change["do"] == "publish" and waiting and unedited else "nothing"
    if found_at:
        return "open-existing-branch"
    return "commit" if change["do"] == "publish" else "open"


def pull_text(model_id: str, entry: dict, why: str) -> tuple[str, str]:
    """A pull request's title and body: fixed sentences, the id and the numbers. `own_pulls` reads the last line."""
    title, text = REASONS[why]
    check = ("the day it starts: that is `from` in the file." if why in NEEDS_FILE else
             "that the id is the one the API uses: a wrong id prices nothing.")
    return title.format(model_id), "\n".join([
        text, "", f"Before you merge, check that [the official page]({PAGE}) still shows this price, and check {check}",
        "", "```json", dumps(prices(entry)).strip(), "```", "",
        "Closing this without merging turns the change down for as long as this model's published prices stay as they "
        "are.", "", f"Reason: {why}"])


def gh(*words: str) -> bytes:
    done = subprocess.run(["gh", *words], cwd=ROOT, capture_output=True)
    if done.returncode:
        raise Problem(f"gh {words[0]} {words[1]} failed: {done.stderr.decode(errors='replace')}")
    return done.stdout


def pulls_for(name: str) -> list[dict]:
    """Every pull request for a branch, in any state, even when the branch is gone."""
    text = gh("api", "--method", "GET", "--paginate", f"repos/{REPOSITORY}/pulls", "-f", "state=all",
              "-f", f"head={OWNER}:{name}").decode()
    found = []
    while text.strip():  # gh may print one list per page, end to end.
        page, end = json.JSONDecoder().raw_decode(text.lstrip())
        found, text = found + page, text.lstrip()[end:]
    return own_pulls(found)


def on_branch(name: str, path: str) -> tuple[str, dict | None]:
    """The commit a branch is at, or "" when there is none, and the file in it, or None when that can't be read."""
    rows = git("for-each-ref", "--format=%(refname) %(objectname)").decode().splitlines()
    found_at = dict(row.split() for row in rows).get(f"refs/remotes/origin/{name}", "")
    try:
        return found_at, parse_json(git("show", f"{found_at}:{path}"), path) if found_at else None
    except Problem:
        return found_at, None


def prepare(today: date) -> dict[str, str]:
    """Gets the clone ready, and returns the newest date each model was published with."""
    if git("rev-parse", "--is-shallow-repository").strip() != b"false":
        raise Problem("this is a shallow clone, which hides the dates published before. It needs fetch-depth: 0")
    git("fetch", "--quiet", "--prune", "origin")
    if git("rev-parse", "HEAD") != git("rev-parse", MAIN):
        raise Problem("this checkout is not the newest main, so nothing was sent")
    git("config", "--local", "user.name", BOT[0])
    git("config", "--local", "user.email", BOT[1])
    return dates_before(MAIN, today)


def commit(path: str, doc: dict, mode: str, message: str, dates: dict[str, str], today: date) -> str:
    """A commit that changes one file on top of `main`, checked but not sent yet.

    It is made in a folder of its own, so one that fails leaves nothing behind for the next.
    """
    with tempfile.TemporaryDirectory() as folder:
        git("worktree", "add", "--quiet", "--detach", folder, MAIN)
        with open(Path(folder, path), mode, encoding="utf-8") as file:
            file.write(dumps(doc))
        joined(Path(folder), today)
        git("-C", folder, "add", "--", path)
        git("-C", folder, "commit", "--quiet", "--message", message)
        made = git("-C", folder, "rev-parse", "HEAD").decode().strip()
    check_follows(dates, dates_after(made))
    return made


def send(made: str, name: str) -> None:
    """Moves a branch forward to a commit. GitHub refuses when somebody else moved it first, and that stands."""
    git("push", "--quiet", "origin", f"{made}:refs/heads/{name}")


def carry_out(change: dict, held: list[dict], dates: dict[str, str], today: date, only_branch: bool = False) -> str:
    """Does what one change needs, and says what that was. `only_branch` stops before the pull request is opened."""
    model_id, entry, why = change["id"], change["entry"], change["why"]
    path, name = f"prices/{model_id}.json", branch(model_id, held, entry)
    pulls = pulls_for(name)
    found_at, file = on_branch(name, path)
    action = step(change, found_at, pulls, file)
    if action == "nothing":
        return f"left alone, because pull request {pulls[0]['number']} is for the same change"
    doc = {"revised": max([today.isoformat(), *dates.values()]), "prices": placed(held, entry)}
    if action in ("commit", "commit-and-close"):
        # Mode x refuses a file that exists. So a commit the owner never saw can add a model, but never change one.
        send(commit(path, doc, "x", f"Add prices for {model_id}", dates, today), "main")
        if action == "commit-and-close":
            gh("pr", "close", str(pulls[0]["number"]), "--repo", REPOSITORY, "--comment",
               "The two sources agree now, so the job published this model on main.")
        return "published"
    if action == "open-existing-branch" and why not in NEEDS_FILE:
        why = "many"  # A run stopped before it opened this one, and why is lost. So it waits for the owner.
    title, body = pull_text(model_id, entry, why)
    if action == "open":
        send(commit(path, doc, "w", title, dates, today), name)
    if only_branch:
        return "has its branch"
    gh("pr", "create", "--repo", REPOSITORY, "--base", "main", "--head", name, "--title", title, "--body", body)
    return "waits for the owner in a new pull request"


def renew_checked(dates: dict[str, str], today: date) -> str:
    send(commit("checked.json", {"checked": today.isoformat()}, "w", "Confirm the prices", dates, today), "main")
    return "renewed"


def attempt(name: str, act: partial) -> bool:
    """Does one thing and says what that was. Whatever goes wrong with it, the others still get their turn."""
    try:
        print(f"{name}: {act()}", flush=True)
    except Exception as error:
        print(f"{name}: {one_line(f'{type(error).__name__}: {error}')}", file=sys.stderr)
        return False
    return True


def main() -> int:
    today = datetime.now(timezone.utc).date()
    try:
        plan = accept(os.environ.get("PLAN", ""), ROOT, today)
        dates = prepare(today)
        models = joined(ROOT, today)["models"]
    except (Problem, OSError) as error:
        print(f"Nothing was published. {one_line(error)}", file=sys.stderr)
        return 1
    acts = [(change, partial(carry_out, change, models.get(change["id"], []), dates, today))
            for change in plan["changes"]]
    # A change whose branch has no pull request gets one that waits for the owner, even if the sources agree by then.
    # So with more than 4 new models, each gets its branch before any gets a pull request. Else a run could stop half
    # way, the owner could merge one, and the next run would publish the rest as only 4.
    batch = [attempt(change["id"], partial(act, only_branch=True)) for change, act in acts if change["why"] == "many"]
    todo = [(change["id"], act) for change, act in acts if change["why"] != "many" or all(batch)]
    if plan["checked"]:
        todo.append(("checked.json", partial(renew_checked, dates, today)))
    if not batch and not todo:
        print("Nothing to publish.")
    done = [attempt(name, act) for name, act in todo]
    return int(not all(batch + done))


if __name__ == "__main__":
    sys.exit(main())
