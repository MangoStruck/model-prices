"""The half that can write: what it accepts, what it does about each change, and what reaches the remote, in order."""

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D
from pathlib import Path
from unittest import mock

from pricelib.decide import branch
from pricelib.rules import MAX_BYTES, Problem, check_model, dumps, joined, parse_json
from publish import BOT, REASONS, accept, own_pulls, placed, pull_text, step

ROOT = Path(__file__).resolve().parent.parent
FAKE_GH = ROOT / "tests/fake_gh.py"
TODAY = date(2026, 12, 25)
A = {"input": D("4"), "cacheWrite5m": D("5"), "cacheWrite1h": D("8"), "cacheRead": D("0.2"), "output": D("20")}
B = A | {"output": D("25")}
C = A | {"output": D("30")}


def since(day, entry):
    return entry | {"from": str(day)}


def new(model_id, entry=A):
    return {"do": "publish", "id": model_id, "entry": entry, "why": "new"}


def propose(model_id, entry=A, why="unconfirmed"):
    return {"do": "propose", "id": model_id, "entry": entry, "why": why}


def plan(*changes, checked=False):
    return dumps({"changes": list(changes), "checked": checked})


HERE, ELSEWHERE = "1" * 40, "2" * 40  # The commit a branch was found at, and another one.


def pull(state="OPEN", why="unconfirmed", head=HERE):
    return {"number": 7, "state": state, "why": why, "head": head}


def answer(number, ref, repository="MangoStruck/model-prices", state="open", merged=False, body=""):
    """A pull request as GitHub's API describes it."""
    return {"number": number, "state": state, "merged_at": "2026-12-25T00:00:00Z" if merged else None, "body": body,
            "head": {"ref": ref, "sha": HERE, "repo": repository and {"full_name": repository}}}


class Step(unittest.TestCase):
    """What to do about a change, for each state its branch, its pull requests and the file in them can be in."""
    UNEDITED = {"revised": "2026-12-20", "prices": [A]}
    EDITED = {"revised": "2026-12-20", "prices": [B]}
    ANSWERS = [pull(state, why) for state in ("OPEN", "CLOSED", "MERGED") for why in (*REASONS, None)]

    def test_a_confirmed_new_model_is_committed(self):
        self.assertEqual(step(new("claude-a"), "", [], None), "commit")

    def test_one_that_was_unconfirmed_is_committed_and_its_request_closed(self):
        self.assertEqual(step(new("claude-a"), HERE, [pull()], self.UNEDITED), "commit-and-close")

    def test_one_that_waits_for_any_other_reason_keeps_waiting(self):
        for why in ("many", "price", "fast", None):
            with self.subTest(why=why):
                self.assertEqual(step(new("claude-a"), HERE, [pull(why=why)], self.UNEDITED), "nothing")

    def test_one_the_owner_edited_is_left_alone(self):
        for file in (self.EDITED, self.UNEDITED | {"prices": [A, since("2026-12-01", B)]}, {"prices": A}, {}, None):
            with self.subTest(file=file):
                self.assertEqual(step(new("claude-a"), HERE, [pull()], file), "nothing")

    def test_one_whose_branch_moved_since_it_was_read_is_left_alone(self):
        """GitHub says the request is at another commit, so the owner may have edited it a moment ago."""
        for commit, head in ((HERE, ELSEWHERE), ("", HERE)):
            with self.subTest(commit=commit):
                self.assertEqual(step(new("claude-a"), commit, [pull(head=head)], self.UNEDITED), "nothing")

    def test_a_branch_left_without_a_request_gets_one(self):
        for file in (self.UNEDITED, self.EDITED, None):
            for change in (new("claude-a"), propose("claude-a")):
                with self.subTest(file=file, do=change["do"]):
                    self.assertEqual(step(change, HERE, [], file), "open-existing-branch")

    def test_the_owners_answer_stands(self):
        for file in (self.UNEDITED, self.EDITED, None):
            for state in ("CLOSED", "MERGED"):
                with self.subTest(file=file, state=state):
                    self.assertEqual(step(new("claude-a"), HERE if file else "", [pull(state)], file), "nothing")
                    self.assertEqual(step(new("claude-a"), HERE, [pull(state), pull()], file), "nothing")

    def test_a_proposal_opens_one_request_and_no_second(self):
        self.assertEqual(step(propose("claude-a"), "", [], None), "open")
        for file in (self.UNEDITED, self.EDITED, None):
            for there in self.ANSWERS:
                with self.subTest(file=file, there=there):
                    self.assertEqual(step(propose("claude-a"), HERE if file else "", [there], file), "nothing")

    def test_five_new_models_wait_even_when_one_is_merged(self):
        """The next run finds four, which it would publish. They were opened because there were more, so they wait."""
        for number in range(2, 6):
            self.assertEqual(step(new(f"claude-{number}"), HERE, [pull(why="many")], self.UNEDITED), "nothing")

    def test_a_price_that_comes_back_is_a_new_change(self):
        """A is committed and its request closed by the job, B is merged, and the page goes back to A."""
        closed = {branch("claude-a", [], A), branch("claude-a", [A], B)}
        back = branch("claude-a", [A, since("2026-12-01", B)], since(TODAY, A))
        self.assertNotIn(back, closed)
        self.assertEqual(step(propose("claude-a", since(TODAY, A), "price"), "", [], None), "open")


class OwnPulls(unittest.TestCase):
    def test_requests_from_forks_change_nothing(self):
        name = branch("claude-a", [], A)
        forks = [answer(number, name, f"stranger-{number}/model-prices", state, body="Reason: unconfirmed")
                 for number, state in enumerate(["open", "closed"] * 49)]
        forks += [answer(98, name, None), answer(99, name, "MangoStruck/model-prices-2")]
        self.assertEqual(own_pulls(forks), [])
        own = answer(100, name, body="Reason: unconfirmed")
        self.assertEqual(own_pulls([*forks, own]),
                         [{"number": 100, "state": "OPEN", "why": "unconfirmed", "head": HERE}])

    def test_the_state_tells_merged_from_closed(self):
        found = own_pulls([answer(1, "x"), answer(2, "x", state="closed"), answer(3, "x", state="closed", merged=True)])
        self.assertEqual([row["state"] for row in found], ["OPEN", "CLOSED", "MERGED"])

    def test_the_reason_is_read_from_its_own_line_only(self):
        for body, why in (("Reason: unconfirmed", "unconfirmed"), ("Text\r\n\r\nReason: many\r\n", "many"),
                          ("A Reason: many", None), ("Reason: many more", None), ("Reason: new", None), ("", None),
                          (None, None), ("Reason: many\nReason: unconfirmed", None)):
            with self.subTest(body=body):
                self.assertEqual(own_pulls([answer(1, "x", body=body)])[0]["why"], why)

    def test_the_job_reads_back_what_it_writes(self):
        for why in REASONS:
            with self.subTest(why=why):
                _, body = pull_text("claude-a", since(TODAY, A), why)
                self.assertEqual(own_pulls([answer(1, "x", body=body)])[0]["why"], why)


class PullText(unittest.TestCase):
    def test_it_says_what_the_owner_must_check(self):
        for why in REASONS:
            with self.subTest(why=why):
                _, body = pull_text("claude-a", since(TODAY, A), why)
                self.assertIn("(https://platform.claude.com/docs/en/about-claude/pricing) still shows", body)
                self.assertEqual("a wrong id prices nothing" in body, why in ("unconfirmed", "many"))
                self.assertEqual("`from`" in body, why in ("price", "fast"))

    def test_only_the_id_and_the_numbers_differ(self):
        for why in REASONS:
            with self.subTest(why=why):
                title, body = pull_text("claude-a", A, why)
                self.assertEqual(pull_text("claude-b", B, why),
                                 (title.replace("claude-a", "claude-b"), body.replace('"output": 20', '"output": 25')))


class Placed(unittest.TestCase):
    """A proposed entry starts today, so it can't always go last."""

    def placed(self, held, entry, expected):
        self.assertEqual(placed(held, entry), expected)
        check_model("claude-a", {"revised": str(TODAY), "prices": expected}, TODAY)

    def test_a_new_model_has_only_that_entry(self):
        self.placed([], A, [A])

    def test_it_goes_after_what_has_started(self):
        self.placed([A], since(TODAY, B), [A, since(TODAY, B)])
        self.placed([A, since("2026-12-01", B)], since(TODAY, C), [A, since("2026-12-01", B), since(TODAY, C)])

    def test_it_goes_before_a_change_that_waits(self):
        waiting = since("2027-01-31", C)
        self.placed([A, waiting], since(TODAY, B), [A, since(TODAY, B), waiting])

    def test_it_replaces_the_one_that_starts_the_same_day(self):
        waiting = since("2027-01-31", A)
        self.placed([A, since(TODAY, B)], since(TODAY, C), [A, since(TODAY, C)])
        self.placed([A, since(TODAY, B), waiting], since(TODAY, C), [A, since(TODAY, C), waiting])


class Accept(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name)
        (self.repo / "prices").mkdir()
        self.hold("claude-old", A, since("2026-12-01", B))
        (self.repo / "checked.json").write_text('{"checked": "2026-12-17"}')

    def hold(self, model_id, *entries):
        (self.repo / f"prices/{model_id}.json").write_text(
            dumps({"revised": "2026-12-20", "prices": list(entries)}))

    def files(self):
        return {str(path): path.read_bytes() for path in self.repo.rglob("*") if path.is_file()}

    def accept(self, text):
        """No program may run, and no file may change, whatever the plan says."""
        before = self.files()
        with mock.patch("subprocess.run", side_effect=AssertionError("a program ran")):
            try:
                return accept(text, self.repo, TODAY)
            finally:
                self.assertEqual(self.files(), before)

    def refused(self, text, *words):
        with self.assertRaises(Problem) as caught:
            self.accept(text)
        for word in words:
            self.assertIn(word, str(caught.exception))

    def test_good_changes_come_back_as_they_were(self):
        changes = [new("claude-1"), propose("claude-2"), propose("claude-3", why="many"),
                   propose("claude-old", since(TODAY, C), "price")]
        self.assertEqual(self.accept(plan(*changes)), {"changes": changes, "checked": False})
        fast = propose("claude-old", since(TODAY, B | {"fast": D(2)}), "fast")
        self.assertEqual(self.accept(plan(fast))["changes"], [fast])
        self.assertEqual(self.accept(plan()), {"changes": [], "checked": False})

    def test_four_new_models_alone_are_accepted(self):
        changes = [new(f"claude-{number}") for number in range(4)]
        self.assertEqual(self.accept(plan(*changes))["changes"], changes)
        self.assertEqual(self.accept(plan(*changes, propose("claude-old", since(TODAY, C), "price")))["changes"][:4],
                         changes)

    def test_more_than_four_new_models_wait_for_the_owner(self):
        self.refused(plan(*[new(f"claude-{number}") for number in range(5)]), "4")
        self.refused(plan(*[new(f"claude-{number}") for number in range(4)], propose("claude-4")), "4")
        self.refused(plan(new("claude-0"), *[propose(f"claude-{number}", why="many") for number in range(1, 5)]), "4")
        changes = [propose(f"claude-{number}", why="many") for number in range(5)]
        self.assertEqual(self.accept(plan(*changes))["changes"], changes)

    def test_a_publish_for_a_model_we_already_price_is_refused(self):
        self.refused(plan(new("claude-old", C)), "claude-old")
        self.refused(plan(new("claude-old", since(TODAY, C))), "claude-old")
        for why in ("price", "fast"):
            with self.subTest(why=why):
                self.refused(plan(new("claude-old", since(TODAY, C)) | {"why": why}), "claude-old")

    def test_a_publish_has_no_start_and_no_other_reason(self):
        self.refused(plan(new("claude-1", since(TODAY, A))), "claude-1")
        for why in ("unconfirmed", "many", "price", "fast", "", None, "New"):
            with self.subTest(why=why):
                self.refused(plan(new("claude-1") | {"why": why}), "claude-1")

    def test_a_change_must_fit_whether_the_model_has_a_file(self):
        for why in ("price", "fast"):
            for entry in (A, since(TODAY, A)):
                with self.subTest(why=why, entry=entry):
                    self.refused(plan(propose("claude-1", entry, why)), "claude-1")
        for why in ("unconfirmed", "many"):
            for entry in (C, since(TODAY, C)):
                with self.subTest(why=why, entry=entry):
                    self.refused(plan(propose("claude-old", entry, why)), "claude-old")

    def test_a_new_price_must_say_when_it_starts(self):
        """Without a start it would replace the first price, which covers all earlier usage."""
        self.refused(plan(propose("claude-old", C, "price")), "claude-old")
        for bad in ("2026-13-01", "", "tomorrow", D(5), None, ["2026-12-25"]):
            with self.subTest(bad=bad):
                self.refused(plan(propose("claude-old", C | {"from": bad}, "price")), "claude-old")

    def test_a_new_price_starts_today_or_yesterday(self):
        """The plan was made just now, or just before midnight. Another day could replace an old price."""
        for days in (0, 1):
            change = propose("claude-old", since(TODAY - timedelta(days=days), C), "price")
            self.assertEqual(self.accept(plan(change))["changes"], [change])
        for day in ("2026-12-01", TODAY - timedelta(days=2), TODAY + timedelta(days=1), "2062-12-25", "1990-01-01"):
            for why in ("price", "fast"):
                with self.subTest(day=day, why=why):
                    self.refused(plan(propose("claude-old", since(day, C), why)), "claude-old", "today or yesterday")

    def test_a_change_that_is_already_published_is_dropped(self):
        """The plan of a run that is started again can be older than what the last try published."""
        self.hold("claude-1", A)
        again = [new("claude-1"), propose("claude-old", since(TODAY, B), "price")]
        self.assertEqual(self.accept(plan(*again)), {"changes": [], "checked": False})
        self.assertEqual(self.accept(plan(*again, *[new(f"claude-{number}") for number in range(2, 6)]))["changes"],
                         [new(f"claude-{number}") for number in range(2, 6)])
        self.refused(plan(propose("claude-1", since(TODAY, A) | {"fast": D(2)}, "unconfirmed")), "claude-1")

    def test_a_bad_id_is_refused(self):
        for bad in ("claude-../../x", "claude-A", "gpt-5", "claude-a\n", "claude-" + "a" * 61, "", None, D(5),
                    ["claude-a"], "--help"):
            with self.subTest(bad=bad):
                self.refused(plan(new("claude-1") | {"id": bad}), repr(bad), "is not a model id")

    def test_an_id_that_is_there_twice_is_refused(self):
        self.refused(plan(new("claude-1"), new("claude-1", B)), "claude-1")
        self.refused(plan(propose("claude-old", since(TODAY, B), "price"),
                          propose("claude-old", since(TODAY, C), "price")), "claude-old")

    def test_a_bad_price_is_refused(self):
        for field in A:
            for bad in (D(5000), D(0), D(-1), "4", None, True, [D(4)]):
                with self.subTest(field=field, bad=bad):
                    self.refused(plan(new("claude-1", A | {field: bad})), "claude-1", field)
        self.refused(plan(new("claude-1", A | {"fast": D(11)})), "fast")
        self.refused(plan(new("claude-1", {name: A[name] for name in A if name != "output"})), "output")
        for bad in (None, [], "", D(4)):
            with self.subTest(bad=bad):
                self.refused(plan(new("claude-1", bad)), "claude-1")

    def test_an_unknown_key_or_value_is_refused(self):
        good = {"changes": [], "checked": False}
        for bad in (good | {"extra": "x"}, {"changes": []}, {"checked": False}, good | {"checked": "true"},
                    good | {"checked": D(1)}, good | {"changes": {}}, good | {"changes": None},
                    good | {"changes": ["x"]}, good | {"changes": [None]}, good | {"changes": [list(new("claude-1"))]}):
            with self.subTest(bad=bad):
                self.refused(dumps(bad))
        self.refused(plan(new("claude-1") | {"path": "publish.py"}))
        self.refused(plan(new("claude-1", A | {"note": "x"})), "note")
        for bad in ("delete", "Publish", "", None, D(1), ["publish"]):
            with self.subTest(bad=bad):
                self.refused(plan(new("claude-1") | {"do": bad}), "claude-1")
        self.refused(plan(propose("claude-1", why="new")), "claude-1")
        for name in new("claude-1"):
            with self.subTest(missing=name):
                self.refused(plan({key: value for key, value in new("claude-1").items() if key != name}))

    def test_a_plan_that_is_not_one_json_object_is_refused(self):
        for bad in ("", "{", "[]", "null", plan() + plan(), '{"changes": [], "changes": [], "checked": false}',
                    '{"changes": [NaN], "checked": false}', "\udcff", "[" * 100_000):
            with self.subTest(bad=bad[:80]):
                self.refused(bad)

    def test_more_than_forty_changes_are_refused(self):
        changes = [propose(f"claude-{number}", why="many") for number in range(41)]
        self.refused(plan(*changes), "40")
        self.assertEqual(len(self.accept(plan(*changes[:40]))["changes"]), 40)

    def test_the_checked_date_is_renewed_after_a_week_and_only_when_asked(self):
        self.assertTrue(self.accept(plan(checked=True))["checked"])
        self.assertFalse(self.accept(plan(checked=False))["checked"])
        (self.repo / "checked.json").write_text('{"checked": "2026-12-18"}')
        self.assertFalse(self.accept(plan(checked=True))["checked"])

    def test_a_broken_file_in_the_repository_stops_everything(self):
        self.hold("claude-old", A | {"output": D(5000)})
        self.refused(plan(new("claude-1")), "prices/claude-old.json")


class Publish(unittest.TestCase):
    """`publish.py` in a clone of a temporary repository, with real git and `fake_gh.py` as `gh`."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name).resolve()
        self.today = datetime.now(timezone.utc).date()
        self.remote, self.clone, self.bin = (self.folder / name for name in ("remote.git", "clone", "bin"))
        # Only these two programs can be found, so no mistake here can reach the real gh.
        self.bin.mkdir()
        (self.bin / "git").symlink_to(shutil.which("git"))
        (self.bin / "gh").write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE_GH}" "$@"\n')
        (self.bin / "gh").chmod(0o755)
        self.env = {"PATH": str(self.bin), "HOME": str(self.folder), "FAKE_GH": str(self.folder / "gh.json"),
                    "GIT_CONFIG_GLOBAL": str(self.folder / "gitconfig"), "GIT_CONFIG_NOSYSTEM": "1"}
        (self.folder / "gitconfig").write_text("[user]\n\tname = owner\n\temail = owner@example.com\n")
        self.gh(calls=[], pulls=[], refuse=[], garble=[], kill=[], error="refused", owner_moves=None,
                main_moves_to=None, remote=str(self.remote))

        self.git("init", "-q", "--bare", "-b", "main", str(self.remote), cwd=self.folder)
        self.git("clone", "-q", str(self.remote), str(self.clone), cwd=self.folder)
        self.git("checkout", "-q", "-B", "main")
        for name in ("publish.py", "follows.py"):
            shutil.copy(ROOT / name, self.clone)
        shutil.copytree(ROOT / "pricelib", self.clone / "pricelib", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(ROOT / ".gitignore", self.clone)
        (self.clone / "prices").mkdir()
        self.hold("claude-old", A, revised="2026-12-01")
        self.write("checked.json", {"checked": str(self.today)})
        self.first = self.save()

    # What the owner does.

    def git(self, *words, cwd=None, **settings):
        return subprocess.run(["git", *words], cwd=cwd or self.clone, env=self.env | settings, check=True,
                              capture_output=True, text=True).stdout.strip()

    def write(self, path, doc):
        (self.clone / path).write_text(dumps(doc))

    def hold(self, model_id, *entries, revised):
        self.write(f"prices/{model_id}.json", {"revised": str(revised), "prices": list(entries)})

    def save(self, ref="main"):
        """Commits everything and sends it to `ref`, as the owner would."""
        self.git("add", "--all")
        self.git("commit", "-q", "--allow-empty", "-m", "owner")
        self.git("push", "-q", "origin", f"HEAD:refs/heads/{ref}")
        return self.git("rev-parse", "HEAD")

    def save_for_later(self):
        """The same, but no branch is at the commit yet. The stand-in can move one there while the job runs."""
        commit = self.save("later")
        self.git("push", "-q", "origin", ":refs/heads/later")
        return commit

    def gh(self, **changes):
        """The stand-in's state, after these changes to it."""
        file = Path(self.env["FAKE_GH"])
        state = (json.loads(file.read_text()) if file.exists() else {}) | changes
        file.write_text(json.dumps(state))
        return state

    # What the remote holds, and what the job did.

    def branches(self):
        rows = self.git("for-each-ref", "--format=%(refname:short) %(objectname)", cwd=self.remote).splitlines()
        return dict(row.split() for row in rows)

    def at(self, ref, path):
        return parse_json(self.git("show", f"{ref}:{path}", cwd=self.remote).encode(), path)

    def changed(self, ref, since="main~1"):
        """What a commit range on the remote did: a letter and a path for each file."""
        return self.git("diff", "--name-status", since, ref, cwd=self.remote).split("\n")

    def subjects(self, ref):
        return self.git("log", "--format=%s", f"{self.first}..{ref}", cwd=self.remote).splitlines()

    def calls(self, *start):
        return [call for call in self.gh()["calls"] if call["words"][:len(start)] == list(start)]

    def run_job(self, *changes, checked=False, status=0, text=None):
        """Runs the job on a fresh look at `main`, as the workflow does."""
        self.git("fetch", "-q", "origin")
        self.git("checkout", "-q", "--detach", "origin/main")
        return self.run_here(*changes, checked=checked, status=status, text=text)

    def run_here(self, *changes, checked=False, status=0, text=None):
        done = subprocess.run([sys.executable, "-B", "publish.py"], cwd=self.clone, capture_output=True, text=True,
                              env=self.env | {"PLAN": plan(*changes, checked=checked) if text is None else text})
        self.assertEqual(done.returncode, status, done.stdout + done.stderr)
        self.assertNotIn("Traceback", done.stderr)
        self.assertEqual(done.stderr == "", status <= 0, done.stderr)  # Below 0, a signal stopped it.
        for line in (done.stdout + done.stderr).splitlines():
            self.assertFalse(line.lstrip().startswith("::") or "##[" in line, line)
        self.assertEqual(self.git("status", "--porcelain"), "")  # Its own folder is never touched.
        return done

    # Publishing without the owner.

    def test_a_confirmed_model_reaches_main(self):
        self.run_job(new("claude-new"))
        self.assertEqual(self.at("main", "prices/claude-new.json"), {"revised": str(self.today), "prices": [A]})
        self.assertEqual(self.changed("main"), ["A\tprices/claude-new.json"])
        self.assertEqual(self.git("rev-parse", "main~1", cwd=self.remote), self.first)
        self.assertEqual(self.subjects("main"), ["Add prices for claude-new"])
        self.assertEqual(self.git("log", "-1", "--format=%an <%ae> %cn <%ce>", "main", cwd=self.remote),
                         "{0} <{1}> {0} <{1}>".format(*BOT))
        self.assertEqual(set(self.branches()), {"main"})
        self.assertEqual([call["words"] for call in self.calls()], [
            ["api", "--method", "GET", "--paginate", "repos/MangoStruck/model-prices/pulls", "-f", "state=all",
             "-f", f"head=MangoStruck:{branch('claude-new', [], A)}"]])

    def test_the_identity_is_set_for_this_clone_only(self):
        before = (self.folder / "gitconfig").read_text()
        self.run_job()
        self.assertEqual((self.folder / "gitconfig").read_text(), before)
        self.assertEqual(self.git("config", "--local", "user.email"), BOT[1])

    def test_each_model_is_a_commit_of_its_own(self):
        self.run_job(*[new(f"claude-{number}") for number in range(4)])
        self.assertEqual(self.subjects("main"), [f"Add prices for claude-{number}" for number in (3, 2, 1, 0)])

    def test_starting_the_same_run_again_changes_nothing(self):
        changes = [new("claude-1"), propose("claude-2"), propose("claude-old", since(self.today, B), "price")]
        self.run_job(*changes)
        before = self.branches()
        for _ in range(2):
            self.run_job(*changes)
        self.assertEqual(self.branches(), before)
        self.assertEqual(len(self.calls("pr", "create")), 2)

    def test_a_model_that_becomes_confirmed_is_committed_before_its_request_closes(self):
        self.run_job(propose("claude-new"))
        name = branch("claude-new", [], A)
        opened = self.branches()[name]
        self.run_job(new("claude-new"))
        [close] = self.calls("pr", "close")
        self.assertEqual(close["words"][:5], ["pr", "close", "1", "--repo", "MangoStruck/model-prices"])
        self.assertEqual(close["remote"]["main"], self.branches()["main"])
        self.assertEqual(self.changed("main"), ["A\tprices/claude-new.json"])
        self.assertEqual(self.branches()[name], opened)

    def test_a_request_whose_date_alone_was_edited_counts_as_unedited(self):
        self.run_job(propose("claude-new"))
        name = branch("claude-new", [], A)
        self.git("checkout", "-q", "--detach", self.branches()[name])
        self.hold("claude-new", A, revised="2026-12-02")
        self.save(name)
        self.run_job(new("claude-new"))
        self.assertEqual(self.subjects("main"), ["Add prices for claude-new"])
        self.assertEqual(len(self.calls("pr", "close")), 1)

    def test_a_request_the_owner_edited_stays(self):
        self.run_job(propose("claude-new"))
        name = branch("claude-new", [], A)
        self.git("fetch", "-q", "origin")
        self.git("checkout", "-q", "--detach", f"origin/{name}")
        self.hold("claude-new", B, revised=self.today)
        edited = self.save(name)
        self.run_job(new("claude-new"))
        self.assertEqual(self.branches(), {"main": self.first, name: edited})
        self.assertEqual(self.calls("pr", "close"), [])

    def test_a_request_the_owner_edits_while_the_job_runs_stays(self):
        self.run_job(propose("claude-new"))
        name = branch("claude-new", [], A)
        self.git("checkout", "-q", "--detach", self.branches()[name])
        self.hold("claude-new", B, revised=self.today)
        edited = self.save_for_later()
        self.gh(owner_moves=[name, edited])
        self.run_job(new("claude-new"))
        self.assertEqual(self.branches(), {"main": self.first, name: edited})
        self.assertEqual(self.calls("pr", "close"), [])

    def test_a_request_that_cannot_be_closed_stays_open_and_the_owner_hears(self):
        self.run_job(propose("claude-new"))
        self.gh(refuse=["pr close"])
        done = self.run_job(new("claude-new"), status=1)
        self.assertIn("claude-new", done.stderr)
        self.assertEqual(self.subjects("main"), ["Add prices for claude-new"])
        self.assertEqual(self.gh()["pulls"][0]["state"], "open")

    # Racing commits, and steps that fail.

    def rival(self):
        """A commit someone else made on top of `main`, which `main` can be moved to while the job runs."""
        self.git("checkout", "-q", "--detach", "origin/main")
        (self.clone / "README.md").write_text("theirs")
        return self.save_for_later()

    def test_a_commit_that_lost_the_race_is_refused_not_forced(self):
        self.run_job(propose("claude-new"))
        theirs = self.rival()
        self.gh(main_moves_to=theirs)
        done = self.run_job(new("claude-new"), status=1)
        self.assertIn("claude-new", done.stderr)
        self.assertEqual(self.branches()["main"], theirs)
        self.assertEqual(self.calls("pr", "close"), [])
        self.gh(main_moves_to=None)
        self.run_job(new("claude-new"))
        self.assertEqual(self.subjects("main"), ["Add prices for claude-new", "owner"])
        self.assertEqual(len(self.calls("pr", "close")), 1)

    def test_a_checkout_that_is_not_main_sends_nothing(self):
        self.git("checkout", "-q", "-b", "work")
        (self.clone / "README.md").write_text("not reviewed")
        self.git("add", "README.md")
        self.git("commit", "-q", "-m", "work")
        self.run_here(new("claude-new"), checked=True, status=1)
        self.assertEqual(self.branches(), {"main": self.first})

    def refuse_commits_with(self, model_id):
        """Makes the remote refuse every commit that holds this model. Returns the file that does it."""
        hook = self.remote / "hooks/pre-receive"
        hook.write_text("#!/bin/sh\nwhile read old new ref; do\n"
                        f"git cat-file -e $new:prices/{model_id}.json 2>/dev/null && exit 1\ndone\nexit 0\n")
        hook.chmod(0o755)
        return hook

    def test_a_refused_commit_neither_stops_nor_joins_the_next(self):
        self.refuse_commits_with("claude-1")
        done = self.run_job(new("claude-1"), new("claude-2"), propose("claude-3"), status=1)
        self.assertIn("claude-1", done.stderr)
        self.assertNotIn("claude-2", done.stderr)
        self.assertEqual(self.subjects("main"), ["Add prices for claude-2"])
        self.assertEqual(self.changed(branch("claude-3", [], A), "main"), ["A\tprices/claude-3.json"])
        self.assertEqual(len(self.gh()["pulls"]), 1)

    def test_a_request_that_cannot_be_opened_is_opened_by_the_next_run(self):
        names = [branch(f"claude-{number}", [], A) for number in (1, 2)]
        self.gh(refuse=[f"--head {names[0]}"])
        self.env["GIT_COMMITTER_DATE"] = "2026-12-24T00:00:00+0000"  # Else a second try can make the same commit.
        done = self.run_job(propose("claude-1"), propose("claude-2"), status=1)
        del self.env["GIT_COMMITTER_DATE"]
        self.assertIn("claude-1", done.stderr)
        before = self.branches()
        self.assertEqual(set(before), {"main", *names})
        self.assertEqual([pull["head"]["ref"] for pull in self.gh()["pulls"]], names[1:])
        self.gh(refuse=[])
        self.run_job(propose("claude-1"), propose("claude-2"))
        self.assertEqual(self.branches(), before)
        self.assertEqual([pull["head"]["ref"] for pull in self.gh()["pulls"]], [names[1], names[0]])
        # Why it got its branch is lost, so it waits for the owner even if the sources agree later.
        self.assertIn("Reason: many", self.gh()["pulls"][1]["body"].splitlines())

    def test_a_price_change_opened_by_the_next_run_keeps_its_reason(self):
        change = propose("claude-old", since(self.today, B), "price")
        self.gh(refuse=["pr create"])
        self.run_job(change, status=1)
        self.gh(refuse=[])
        self.run_job(change)
        [opened] = self.gh()["pulls"]
        self.assertEqual(opened["title"], "Change the price of claude-old")
        self.assertIn("Reason: price", opened["body"].splitlines())

    def test_a_failed_lookup_changes_nothing_and_the_others_go_on(self):
        self.gh(refuse=[branch("claude-1", [], A)])
        done = self.run_job(new("claude-1"), new("claude-2"), checked=False, status=1)
        self.assertIn("claude-1", done.stderr)
        self.assertEqual(self.subjects("main"), ["Add prices for claude-2"])

    def test_an_answer_that_makes_no_sense_stops_only_its_own_change(self):
        self.gh(garble=[branch("claude-1", [], A)])
        done = self.run_job(new("claude-1"), new("claude-2"), status=1)
        self.assertIn("claude-1", done.stderr)
        self.assertEqual(self.subjects("main"), ["Add prices for claude-2"])

    def test_it_asks_the_remote_and_not_what_was_checked_out(self):
        self.gh(refuse=["pr create"])
        self.run_job(propose("claude-new"), status=1)
        self.gh(refuse=[])
        self.git("update-ref", "-d", f"refs/remotes/origin/{branch('claude-new', [], A)}")
        self.run_here(propose("claude-new"))
        self.assertEqual(len(self.gh()["pulls"]), 1)
        theirs = self.rival()
        self.git("checkout", "-q", "--detach", self.first)
        self.git("update-ref", "refs/heads/main", theirs, cwd=self.remote)
        self.assertIn("not the newest main", self.run_here(new("claude-2"), status=1).stderr)
        self.assertEqual(self.branches()["main"], theirs)

    def test_a_list_too_big_for_the_app_is_never_sent(self):
        """Each file is fine by itself, so only a look at the whole list can tell."""
        def size(changes):
            days = [date(1990, 1, 1) + timedelta(days=number) for number in range(changes)]
            self.hold("claude-old", A, *[since(day, A) for day in days], revised="2026-12-01")
            return len(dumps(joined(self.clone, self.today)))

        size(1 + (MAX_BYTES - size(1)) // (size(2) - size(1)))  # Leaves room for less than one more.
        before = self.save()
        done = self.run_job(new("claude-with-a-longer-name"), propose("claude-with-another-name"), status=1)
        self.assertEqual(done.stderr.count("over the"), 2)
        self.assertEqual(self.branches(), {"main": before})

    def test_what_gh_says_cannot_become_a_command(self):
        self.gh(refuse=["api"], error="no\n::error::forged\r\n  ::set-output name=x::y\n##[add-mask]z")
        done = self.run_job(new("claude-1"), status=1)
        self.assertEqual(len(done.stderr.splitlines()), 1)

    # Pull requests.

    def test_an_unconfirmed_model_gets_a_request(self):
        self.run_job(propose("claude-new", A | {"fast": D(2)}))
        name = branch("claude-new", [], A | {"fast": D(2)})
        self.assertEqual(self.branches()["main"], self.first)
        self.assertEqual(self.changed(name, "main"), ["A\tprices/claude-new.json"])
        self.assertEqual(self.git("rev-parse", f"{name}~1", cwd=self.remote), self.first)
        self.assertEqual(self.at(name, "prices/claude-new.json"),
                         {"revised": str(self.today), "prices": [A | {"fast": D(2)}]})
        [create] = self.calls("pr", "create")
        self.assertIn(name, create["remote"])  # The branch was there first.
        title, body = pull_text("claude-new", A | {"fast": D(2)}, "unconfirmed")
        self.assertEqual(create["words"], ["pr", "create", "--repo", "MangoStruck/model-prices", "--base", "main",
                                           "--head", name, "--title", title, "--body", body])

    def test_a_changed_price_goes_in_date_order(self):
        waiting = since(self.today + timedelta(days=30), C)
        self.hold("claude-old", A, since(self.today, C), waiting, revised="2026-12-02")
        self.save()
        entry = since(self.today, B)
        self.run_job(propose("claude-old", entry, "price"))
        name = branch("claude-old", [A, since(self.today, C), waiting], entry)
        self.assertEqual(self.at(name, "prices/claude-old.json"),
                         {"revised": str(self.today), "prices": [A, entry, waiting]})
        self.assertEqual(self.changed(name, "main"), ["M\tprices/claude-old.json"])

    def test_a_closed_request_turns_the_change_down_even_without_its_branch(self):
        self.run_job(propose("claude-new"))
        name = branch("claude-new", [], A)
        self.gh(pulls=[self.gh()["pulls"][0] | {"state": "closed"}])
        self.git("push", "-q", "origin", f":refs/heads/{name}")
        self.run_job(propose("claude-new"))
        self.run_job(new("claude-new"))
        self.assertEqual(self.branches(), {"main": self.first})
        self.assertEqual(len(self.gh()["pulls"]), 1)

    def test_a_branch_a_dead_run_left_waits_for_the_owner(self):
        self.gh(refuse=["pr create"])
        self.run_job(propose("claude-new", why="many"), status=1)
        self.gh(refuse=[])
        for _ in range(2):
            self.run_job(new("claude-new"))
            self.assertEqual(self.branches()["main"], self.first)
            [opened] = self.gh()["pulls"]
            self.assertIn("Reason: many", opened["body"].splitlines())

    def big_batch_that_died(self):
        """Five new models: every branch is there, one request was opened and merged, and then the run was killed."""
        names = [branch(f"claude-{number}", [], A) for number in range(1, 6)]
        self.gh(kill=[f"--head {names[1]}"])
        self.run_job(*[propose(f"claude-{number}", why="many") for number in range(1, 6)], status=-signal.SIGKILL)
        [opened] = self.gh()["pulls"]
        self.git("update-ref", "refs/heads/main", names[0], cwd=self.remote)
        self.gh(kill=[], pulls=[opened | {"state": "closed", "merged_at": "2026-12-25T00:00:00Z"}])
        return names

    def test_what_is_left_of_a_big_batch_waits_even_after_the_run_that_found_it_died(self):
        """Once the owner merges one, the page has only 4 new models, which a later run could take for safe ones."""
        names = self.big_batch_that_died()
        self.run_job(*[new(f"claude-{number}") for number in range(2, 6)])
        self.assertEqual(self.subjects("main"), ["Add prices for claude-1"])
        self.assertEqual([pull["head"]["ref"] for pull in self.gh()["pulls"]], names)

    def test_what_is_left_of_a_big_batch_waits_even_if_the_sources_disagree_first(self):
        """A request opened as unconfirmed is published once the sources agree, and these must not be."""
        names = self.big_batch_that_died()
        self.run_job(*[propose(f"claude-{number}") for number in range(2, 6)])
        self.run_job(*[new(f"claude-{number}") for number in range(2, 6)])
        self.assertEqual(self.subjects("main"), ["Add prices for claude-1"])
        self.assertEqual([(pull["head"]["ref"], pull["state"]) for pull in self.gh()["pulls"][1:]],
                         [(name, "open") for name in names[1:]])

    def test_a_big_batch_gets_no_request_until_every_branch_is_there(self):
        changes = [propose(f"claude-{number}", why="many") for number in range(1, 6)]
        hook = self.refuse_commits_with("claude-5")
        done = self.run_job(*changes, propose("claude-old", since(self.today, B), "price"), status=1)
        self.assertIn("claude-5", done.stderr)
        self.assertEqual([pull["title"] for pull in self.gh()["pulls"]], ["Change the price of claude-old"])
        hook.unlink()
        self.run_job(*changes)
        _, first, *more = self.calls("pr", "create")
        self.assertLessEqual({branch(f"claude-{number}", [], A) for number in range(1, 6)}, set(first["remote"]))
        self.assertEqual(len(more), 4)

    def test_a_hundred_requests_from_forks_hide_nothing(self):
        names = {number: branch(f"claude-{number}", [], A) for number in (1, 2)}
        self.gh(pulls=[answer(number, name, "stranger/model-prices", state, body="Reason: many")
                       for name in names.values() for number, state in enumerate(["open", "closed"] * 50)])
        self.run_job(new("claude-1"), propose("claude-2"))
        self.assertEqual(self.subjects("main"), ["Add prices for claude-1"])
        self.assertEqual(set(self.branches()), {"main", names[2]})
        # Nor do they hide the owner's answer, whether that is on the first page or the last.
        for model_id in ("claude-3", "claude-4"):
            name = branch(model_id, [], A)
            own, forks = answer(900, name, state="closed"), [answer(1, name, "stranger/model-prices")] * 100
            self.gh(pulls=[own, *forks] if model_id == "claude-3" else [*forks, own])
            self.run_job(new(model_id))
        self.assertEqual(self.subjects("main"), ["Add prices for claude-1"])

    # The dates.

    def test_a_later_published_date_is_kept(self):
        later = self.today + timedelta(days=2)
        self.hold("claude-old", A, revised=later)
        self.save()
        self.hold("claude-old", A, revised="2026-12-01")  # Merged anyway, so the newest date is only in the history.
        self.save()
        self.run_job(new("claude-new"), propose("claude-2"))
        self.assertEqual(self.at("main", "prices/claude-new.json")["revised"], str(later))
        self.assertEqual(self.at(branch("claude-2", [], A), "prices/claude-2.json")["revised"], str(later))

    def test_a_mistyped_date_that_was_never_published_is_not_kept(self):
        self.hold("claude-old", A, revised="2062-12-25")
        self.save()
        self.hold("claude-old", A, revised="2026-12-01")
        self.save()
        self.run_job(new("claude-new"))
        self.assertEqual(self.at("main", "prices/claude-new.json")["revised"], str(self.today))

    def test_nothing_is_written_while_a_model_is_missing(self):
        self.hold("claude-gone", A, revised="2026-12-01")
        self.save()
        (self.clone / "prices/claude-gone.json").unlink()
        before = self.save()
        done = self.run_job(new("claude-new"), propose("claude-2"), status=1)
        self.assertIn("prices/claude-gone.json", done.stderr)
        self.assertEqual(self.branches(), {"main": before})

    def test_the_checked_date_is_renewed_after_a_week(self):
        self.write("checked.json", {"checked": str(self.today - timedelta(days=8))})
        old = self.save()
        self.run_job(checked=False)
        self.assertEqual(self.branches(), {"main": old})
        self.run_job(new("claude-new"), checked=True)
        self.assertEqual(self.at("main", "checked.json"), {"checked": str(self.today)})
        self.assertEqual(self.changed("main"), ["M\tchecked.json"])
        newest = self.branches()
        self.run_job(checked=True)
        self.assertEqual(self.branches(), newest)

    def test_the_checked_date_is_renewed_even_when_a_change_fails(self):
        """GitHub switches the schedule off after 60 days without a commit, so one bad change must not stop this."""
        self.write("checked.json", {"checked": str(self.today - timedelta(days=8))})
        self.save()
        self.gh(refuse=["api"])
        self.run_job(new("claude-new"), checked=True, status=1)
        self.assertEqual(self.at("main", "checked.json"), {"checked": str(self.today)})

    # Refusing to start.

    def test_a_refused_plan_touches_nothing(self):
        for text in (plan(new("claude-1"), new("claude-old", C), checked=True), "", "::error::x"):
            with self.subTest(text=text):
                self.run_here(text=text, status=1)
                self.assertEqual(self.branches(), {"main": self.first})
                self.assertEqual(self.calls(), [])
                self.assertEqual(self.git("config", "user.name"), "owner")

    def test_an_empty_plan_does_nothing(self):
        self.assertEqual(self.run_job().stdout, "Nothing to publish.\n")
        self.assertEqual((self.branches(), self.calls()), ({"main": self.first}, []))

    def test_a_shallow_clone_is_refused(self):
        self.save()
        shutil.rmtree(self.clone)
        self.git("clone", "-q", "--depth", "1", f"file://{self.remote}", str(self.clone), cwd=self.folder)
        before = self.branches()
        for changes in ([], [new("claude-new")]):
            self.assertIn("shallow", self.run_here(*changes, status=1).stderr)
        self.assertEqual((self.branches(), self.calls()), (before, []))

    def test_a_commit_without_the_owner_only_ever_creates_a_file(self):
        """The rules above already see to that. This is the last thing that would, if they had a hole."""
        done = subprocess.run([sys.executable, "-B", "-c", (
            "import publish; publish.carry_out({'do': 'publish', 'id': 'claude-old', 'why': 'new', 'entry': {}}, "
            "[], {}, publish.date.today())")], cwd=self.clone, env=self.env, capture_output=True, text=True)
        self.assertIn("FileExistsError", done.stderr)
        self.assertEqual(self.branches(), {"main": self.first})


if __name__ == "__main__":
    unittest.main()
