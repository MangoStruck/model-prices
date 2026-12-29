"""What the job proposes, for each way the official page and LiteLLM's list can differ from the published prices."""

import json
import unittest
from datetime import date
from decimal import Decimal as D
from pathlib import Path

from pricelib import sources
from pricelib.decide import branch, proposals

FIXTURES = Path(__file__).resolve().parent / "fixtures"
TODAY = date(2026, 12, 25)
A = {"input": D("4"), "cacheWrite5m": D("5"), "cacheWrite1h": D("8"), "cacheRead": D("0.2"), "output": D("20")}
B = A | {"output": D("25")}
C = A | {"output": D("30")}
LONG = {"longPrompt": {"over": D("100000")} | B}
FAST = {"fast": D("2")}


def new(count):
    """That many models no file exists for."""
    return {f"claude-new-{number}": A for number in range(1, count + 1)}


def since(day, entry):
    return entry | {"from": day}


class NewModels(unittest.TestCase):
    def test_one_both_sources_agree_on_is_published(self):
        for entry in (A, A | LONG, A | FAST, A | LONG | FAST):
            with self.subTest(entry=entry):
                self.assertEqual(proposals({"claude-new-1": entry}, {"claude-new-1": entry}, {}, TODAY),
                                 [{"do": "publish", "id": "claude-new-1", "entry": entry, "why": "new"}])

    def unconfirmed(self, entry, second):
        self.assertEqual(proposals({"claude-new-1": entry}, second, {}, TODAY),
                         [{"do": "propose", "id": "claude-new-1", "entry": entry, "why": "unconfirmed"}])

    def test_one_litellm_lacks_waits_for_the_owner(self):
        self.unconfirmed(A, {})
        self.unconfirmed(A, {"claude-new-2": A})

    def test_one_litellm_prices_differently_waits_for_the_owner(self):
        for field in A:
            with self.subTest(field=field):
                self.unconfirmed(A, {"claude-new-1": A | {field: D("4.5")}})
                self.unconfirmed(A | LONG, {"claude-new-1": A | {"longPrompt": LONG["longPrompt"] | {field: D("4.5")}}})
        self.unconfirmed(A | LONG, {"claude-new-1": A | {"longPrompt": LONG["longPrompt"] | {"over": D("200000")}}})
        self.unconfirmed(A | LONG, {"claude-new-1": A})
        self.unconfirmed(A, {"claude-new-1": A | LONG})

    def test_a_fast_mode_litellm_does_not_list_is_still_published(self):
        self.assertEqual(proposals({"claude-new-1": A | FAST}, {"claude-new-1": A}, {}, TODAY),
                         [{"do": "publish", "id": "claude-new-1", "entry": A | FAST, "why": "new"}])

    def test_a_different_fast_mode_waits_for_the_owner(self):
        self.unconfirmed(A | FAST, {"claude-new-1": A | {"fast": D("6")}})
        self.unconfirmed(A, {"claude-new-1": A | FAST})

    def test_four_are_published_and_five_wait_for_the_owner(self):
        self.assertEqual(proposals(new(4), new(4), {}, TODAY),
                         [{"do": "publish", "id": name, "entry": A, "why": "new"} for name in new(4)])
        self.assertEqual(proposals(new(5), new(5), {}, TODAY),
                         [{"do": "propose", "id": name, "entry": A, "why": "many"} for name in new(5)])

    def test_the_count_takes_in_every_new_model(self):
        self.assertEqual(proposals(new(5), new(4), {}, TODAY),
                         [{"do": "propose", "id": name, "entry": A, "why": "many"} for name in new(5)])

    def test_the_count_leaves_out_models_that_have_a_file(self):
        found = proposals(new(6), new(6), {"claude-new-1": [A], "claude-new-2": [B]}, TODAY)
        self.assertEqual([(change["do"], change["why"]) for change in found],
                         [("propose", "price")] + [("publish", "new")] * 4)


class PublishedModels(unittest.TestCase):
    def change(self, entry, *published, second=None):
        """The one change proposed for a model with these published entries, or None."""
        found = proposals({"claude-a": entry}, second or {}, {"claude-a": list(published)}, TODAY)
        self.assertLessEqual(len(found), 1)
        for change in found:
            self.assertEqual((change["do"], change["id"]), ("propose", "claude-a"))
            return change["why"], change["entry"]

    def test_no_change(self):
        for entry in (A, A | LONG, A | FAST):
            with self.subTest(entry=entry):
                self.assertIsNone(self.change(entry, entry))
                self.assertIsNone(self.change(entry, C, since("2026-12-01", entry)))

    def test_a_changed_price_is_proposed_from_today(self):
        for field in A:
            with self.subTest(field=field):
                entry = A | {field: D("4.5")}
                self.assertEqual(self.change(entry, A), ("price", since("2026-12-25", entry)))
        self.assertEqual(self.change(A | LONG, A), ("price", since("2026-12-25", A | LONG)))
        self.assertEqual(self.change(A, A | LONG), ("price", since("2026-12-25", A)))

    def test_a_changed_price_waits_for_the_owner_whatever_litellm_says(self):
        self.assertEqual(self.change(B, A, second={"claude-a": B}), ("price", since("2026-12-25", B)))

    def test_an_earlier_price_that_comes_back_is_a_change(self):
        self.assertEqual(self.change(A, A, since("2026-12-01", B)), ("price", since("2026-12-25", A)))

    def test_a_price_that_starts_today_is_in_force(self):
        self.assertEqual(self.change(A, A, since("2026-12-25", B)), ("price", since("2026-12-25", A)))

    def test_added_or_changed_fast_mode_is_proposed(self):
        self.assertEqual(self.change(A | FAST, A), ("fast", since("2026-12-25", A | FAST)))
        self.assertEqual(self.change(A | FAST, A | {"fast": D("6")}), ("fast", since("2026-12-25", A | FAST)))
        self.assertEqual(self.change(A | FAST, C, since("2026-12-01", A)), ("fast", since("2026-12-25", A | FAST)))
        self.assertEqual(self.change(B | FAST, A), ("price", since("2026-12-25", B | FAST)))

    def test_a_model_gone_from_the_page_stays(self):
        self.assertEqual(proposals({"claude-a": A}, {}, {"claude-a": [A], "claude-b": [B]}, TODAY), [])

    def test_a_fast_mode_gone_from_the_page_stays(self):
        self.assertIsNone(self.change(A, A | FAST))
        self.assertIsNone(self.change(B, A, since("2027-01-31", B | FAST)))

    def test_a_new_price_carries_over_a_fast_mode_gone_from_the_page(self):
        self.assertEqual(self.change(B, A | FAST), ("price", since("2026-12-25", B | FAST)))
        self.assertEqual(self.change(C, A | FAST, since("2027-01-31", B)), ("price", since("2026-12-25", C | FAST)))
        self.assertEqual(self.change(C, A | FAST, since("2026-12-01", B)), ("price", since("2026-12-25", C)))

    def test_a_change_waiting_for_its_date_is_not_proposed_again(self):
        waiting = since("2027-01-31", B)
        self.assertIsNone(self.change(B, A, waiting))
        self.assertIsNone(self.change(A, A, waiting))
        self.assertIsNone(self.change(C, A, waiting, since("2027-02-28", C)))
        self.assertEqual(self.change(C, A, waiting), ("price", since("2026-12-25", C)))

    def test_what_is_published_is_left_untouched(self):
        page, published = {"claude-a": B, "claude-new-1": A}, {"claude-a": [A | FAST]}
        proposals(page, {}, published, TODAY)
        self.assertEqual((page, published), ({"claude-a": B, "claude-new-1": A}, {"claude-a": [A | FAST]}))


class TodaysSources(unittest.TestCase):
    def setUp(self):
        self.page = sources.official((FIXTURES / "pricing.md").read_text(encoding="utf-8"))
        self.second = sources.litellm((FIXTURES / "litellm.json").read_bytes())

    def test_each_model_would_publish_alone_unless_litellm_dropped_it(self):
        dropped = {"claude-opus-4-1", "claude-opus-4", "claude-sonnet-4"}
        for model_id, entry in self.page.items():
            with self.subTest(model_id=model_id):
                others = {name: [prices] for name, prices in self.page.items() if name != model_id}
                do, why = ("propose", "unconfirmed") if model_id in dropped else ("publish", "new")
                self.assertEqual(proposals(self.page, self.second, others, TODAY),
                                 [{"do": do, "id": model_id, "entry": entry, "why": why}])


    def test_a_long_prompt_price_litellm_writes_in_a_new_way_waits_for_the_owner(self):
        """Only that model waits."""
        rows = json.loads((FIXTURES / "litellm.json").read_text(encoding="utf-8"))
        for field in ("tiered_pricing", "input_cost_per_token_above_1m_tokens"):
            row = rows["claude-opus-5-6"] | {field: [{"range": [0, 1000000]}]}
            second = sources.litellm(json.dumps(rows | {"claude-opus-5-6": row}).encode())
            held = {name: [entry] for name, entry in self.page.items() if not name.startswith("claude-opus-5-")}
            with self.subTest(field=field):
                found = proposals(self.page, second, held, TODAY)
                self.assertEqual([(change["id"], change["why"]) for change in found],
                                 [("claude-opus-5-6", "unconfirmed"), ("claude-opus-5-5", "new")])


class Branch(unittest.TestCase):
    def test_the_name_never_changes(self):
        """A new way to make the name would reopen every change the owner has turned down."""
        self.assertEqual(branch("claude-a", [A, since("2026-12-01", B | LONG)], C | FAST), "price/claude-a-997dbf18")
        self.assertEqual(branch("claude-a", [], A), "price/claude-a-1291164e")

    def test_the_date_of_the_new_entry_does_not_matter(self):
        self.assertEqual({branch("claude-a", [A], entry) for entry in
                          (B, since("2026-12-25", B), since("2027-01-31", B), B | {"output": D("25.00")})},
                         {branch("claude-a", [A], B)})

    def test_everything_else_matters(self):
        names = [branch("claude-a", [A], B), branch("claude-b", [A], B), branch("claude-a", [], B),
                 branch("claude-a", [C], B), branch("claude-a", [A, since("2026-12-01", C)], B),
                 branch("claude-a", [A, since("2026-12-02", C)], B), branch("claude-a", [A], B | FAST),
                 branch("claude-a", [A], B | LONG)]
        names += [branch("claude-a", [A], B | {field: D("4.5")}) for field in B]
        self.assertEqual(len(set(names)), len(names))

    def test_a_price_that_comes_back_gets_a_new_branch(self):
        published, names = [], set()
        for day, entry in (("", A), ("2026-12-01", B), ("2026-12-10", A), ("2026-12-20", B)):
            names.add(branch("claude-a", published, entry))
            published.append(since(day, entry) if day else entry)
        self.assertEqual(len(names), 4)


if __name__ == "__main__":
    unittest.main()
