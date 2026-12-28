"""The rules every price passes through. Each refusal starts from a valid model and changes one thing."""

import tempfile
import unittest
from datetime import date
from decimal import Decimal as D
from pathlib import Path

from pricelib.rules import Problem, check_model, dumps, joined, read_json

TODAY = date(2026, 12, 25)
GOOD = {"input": D("4"), "cacheWrite5m": D("5"), "cacheWrite1h": D("8"), "cacheRead": D("0.2"), "output": D("20")}
LONG = {"over": D("100000")} | GOOD
NOT_POSITIVE_NUMBERS = (D("0"), D("-1"), D("NaN"), D("sNaN"), D("Infinity"), "4", 4.0, None, True, [], {})


def doc(*entries, revised="2026-12-25"):
    return {"revised": revised, "prices": list(entries)}


def without(entry, field):
    return {name: value for name, value in entry.items() if name != field}


class CheckModel(unittest.TestCase):
    def refused(self, document, *words):
        """The document is refused, and the message names its file and the field."""
        with self.assertRaises(Problem) as caught:
            check_model("claude-opus-5-6", document, TODAY)
        for word in ("prices/claude-opus-5-6.json", *words):
            self.assertIn(word, str(caught.exception))

    def test_a_model_that_uses_every_field_is_accepted(self):
        check_model("claude-opus-5-6", doc(GOOD), TODAY)
        check_model("claude-opus-5-6", doc(GOOD | {"fast": D("2"), "longPrompt": LONG},
                                           GOOD | {"from": "2026-12-01"},
                                           GOOD | {"from": "2027-02-01"}), TODAY)

    def test_each_bad_price_is_refused(self):
        for field in GOOD:
            for bad in (D("0"), D("-1"), D("1000.01"), D("NaN"), D("Infinity"), "4", None, True):
                with self.subTest(field=field, bad=bad), self.assertRaises(Problem):
                    check_model("claude-opus-5-6", doc(GOOD | {field: bad}), TODAY)

    def test_a_refused_price_is_named(self):
        for field in GOOD:
            for bad in NOT_POSITIVE_NUMBERS:
                with self.subTest(field=field, bad=bad):
                    self.refused(doc(GOOD | {field: bad}), f"prices[0].{field}")
        self.refused(doc(GOOD, GOOD | {"from": "2026-12-01", "output": D("0")}), "prices[1].output")

    def test_a_price_of_1000_is_accepted(self):
        check_model("claude-opus-5-6", doc(GOOD | {"output": D("1000")}), TODAY)

    def test_a_number_that_takes_over_20_digits_to_write_is_refused(self):
        """A few such could fill the whole file. A tiny one is also a price the app would read as 0."""
        for good in ("0.1234567890123456789", "1E-19", "0.1" + "0" * 40):
            with self.subTest(good=good):
                check_model("claude-opus-5-6", doc(GOOD | {"cacheRead": D(good)}), TODAY)
        for bad in ("0.12345678901234567891", "1E-20", "1E-400", "0." + "3" * 5000):
            for field in GOOD:
                with self.subTest(bad=bad[:30], field=field):
                    self.refused(doc(GOOD | {field: D(bad)}), f"prices[0].{field}", "20 digits")
                    self.refused(doc(GOOD | {"longPrompt": LONG | {field: D(bad)}}), f"longPrompt.{field}", "20 digits")
        self.refused(doc(GOOD | {"fast": D("3.33333333333333333333")}), "fast", "20 digits")
        self.refused(doc(GOOD | {"longPrompt": LONG | {"over": D("1E+999999999")}}), "longPrompt.over", "20 digits")

    def test_each_missing_price_is_refused(self):
        for field in GOOD:
            with self.subTest(field=field):
                self.refused(doc(without(GOOD, field)), field)

    def test_a_cache_read_above_the_input_price_is_refused(self):
        self.refused(doc(GOOD | {"cacheRead": D("4.01")}), "cacheRead")
        check_model("claude-opus-5-6", doc(GOOD | {"cacheRead": D("4")}), TODAY)

    def test_fast_is_between_1_and_10(self):
        for bad in (D("0.9"), D("10.1"), *NOT_POSITIVE_NUMBERS):
            with self.subTest(bad=bad):
                self.refused(doc(GOOD | {"fast": bad}), "fast")
        for good in (D("1"), D("2.5"), D("10")):
            with self.subTest(good=good):
                check_model("claude-opus-5-6", doc(GOOD | {"fast": good}), TODAY)

    def test_a_first_entry_with_a_from_date_is_refused(self):
        self.refused(doc(GOOD | {"from": "2026-12-01"}), "from")
        self.refused(doc(GOOD | {"from": None}), "from")

    def test_a_later_entry_without_a_from_date_is_refused(self):
        self.refused(doc(GOOD, GOOD), "prices[1].from")

    def test_entries_out_of_order_or_on_one_day_are_refused(self):
        for second in ("2026-11-30", "2026-12-01"):
            with self.subTest(second=second):
                self.refused(doc(GOOD, GOOD | {"from": "2026-12-01"}, GOOD | {"from": second}), "prices[2].from")

    def test_an_unreadable_date_is_refused(self):
        for bad in ("2026-13-01", "2026-02-30", "0000-01-01", "20261225", "2026-W52-5", "2026-12-25T00:00:00",
                    "2026-12-5", " 2026-12-25", "2026-12-25\n", "٢٠٢٦-١٢-٢٥", "", None, D("2026"), []):
            with self.subTest(bad=bad):
                self.refused(doc(GOOD, revised=bad), "revised")
                self.refused(doc(GOOD, GOOD | {"from": bad}), "prices[1].from")

    def test_revised_is_at_most_2_days_ahead(self):
        check_model("claude-opus-5-6", doc(GOOD, revised="2026-12-26"), TODAY)
        check_model("claude-opus-5-6", doc(GOOD, revised="2026-12-27"), TODAY)
        self.refused(doc(GOOD, revised="2026-12-28"), "revised")
        self.refused(doc(GOOD, revised="2062-12-25"), "revised")

    def test_a_bad_long_prompt_is_refused(self):
        check_model("claude-opus-5-6", doc(GOOD | {"longPrompt": LONG}), TODAY)
        for bad in (D("100000.5"), D(2**63), D("1E+999999"), "100000", *NOT_POSITIVE_NUMBERS):
            with self.subTest(over=bad):
                self.refused(doc(GOOD | {"longPrompt": LONG | {"over": bad}}), "prices[0].longPrompt.over")
        self.refused(doc(GOOD | {"longPrompt": without(LONG, "over")}), "longPrompt.over")
        for field in GOOD:
            with self.subTest(field=field):
                self.refused(doc(GOOD | {"longPrompt": without(LONG, field)}), f"longPrompt.{field}")
                self.refused(doc(GOOD | {"longPrompt": LONG | {field: D("0")}}), f"longPrompt.{field}")
        self.refused(doc(GOOD | {"longPrompt": LONG | {"cacheRead": D("4.01")}}), "longPrompt.cacheRead")
        for bad in (None, [], D("100000")):
            with self.subTest(longPrompt=bad):
                self.refused(doc(GOOD | {"longPrompt": bad}), "longPrompt")

    def test_an_unknown_field_is_refused(self):
        self.refused(doc(GOOD) | {"revized": "2026-12-25"}, "revized")
        self.refused(doc(GOOD | {"cacheread": D("0.2")}), "cacheread")
        self.refused(doc(GOOD | {"longPrompt": LONG | {"fast": D("2")}}), "longPrompt.fast")

    def test_a_document_of_the_wrong_shape_is_refused(self):
        self.refused(without(doc(GOOD), "revised"), "revised")
        self.refused(without(doc(GOOD), "prices"), "prices")
        self.refused(doc(), "prices")
        self.refused(doc(GOOD) | {"prices": GOOD}, "prices")
        self.refused(doc("4"), "prices[0]")
        self.refused([], "")

    def test_a_bad_model_id_is_refused(self):
        for bad in ("gpt-5", "claude-Opus", "claude-../x", "claude-a\n", "claude-", "claude-" + "a" * 61, "", None, 5,
                    "claude-haiku-4-5-20251001", "claude-20251001"):
            with self.subTest(id=bad), self.assertRaises(Problem) as caught:
                check_model(bad, doc(GOOD), TODAY)
            self.assertNotIn("\n", str(caught.exception))

    def test_only_a_snapshot_date_at_the_end_makes_an_id_dated(self):
        for good in ("claude-haiku-4-5", "claude-a-2025100", "claude-a-202510011", "claude-20251001-a"):
            with self.subTest(id=good):
                check_model(good, doc(GOOD), TODAY)


class ReadJSON(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "claude-x.json"

    def read(self, data):
        self.path.write_bytes(data)
        return read_json(self.path)

    def test_numbers_are_exact(self):
        found = self.read(b'{"a": 0.1, "b": 4, "c": [2e-07]}')
        self.assertEqual(found, {"a": D("0.1"), "b": D("4"), "c": [D("0.0000002")]})
        self.assertIsInstance(found["b"], D)

    def test_what_is_not_one_plain_json_object_is_refused(self):
        for bad in (b'{"a": 1, "a": 2}', b'{"m": [{"a": 1, "a": 1}]}', b'{"a": NaN}', b'{"a": -Infinity}', b"[]", b"4",
                    b"", b"{", b'{"a": 1} x', b"\xff", b"\xef\xbb\xbf{}", b"[" * 1_000_000,
                    b'{"a": 1e99999999999999999999}'):
            with self.subTest(bad=bad[:30]), self.assertRaisesRegex(Problem, "claude-x.json"):
                self.read(bad)

    def test_only_a_plain_file_is_read(self):
        with self.assertRaisesRegex(Problem, "claude-x.json"):
            read_json(self.path)
        real = self.path.with_name("real.json")
        real.write_text("{}")
        self.path.symlink_to(real)
        with self.assertRaisesRegex(Problem, "claude-x.json"):
            read_json(self.path)


class Dumps(unittest.TestCase):
    def test_keys_are_sorted_and_numbers_are_plain(self):
        written = dumps({"schema": 1, "models": {"b": [{"output": D("2E-1"), "input": D("1E+2")}], "a": []},
                         "checked": "2026-12-25"})
        self.assertEqual(written, """\
{
  "checked": "2026-12-25",
  "models": {
    "a": [],
    "b": [
      {
        "input": 100,
        "output": 0.2
      }
    ]
  },
  "schema": 1
}
""")

    def test_a_number_has_one_spelling(self):
        for value, text in (("0.2000000", "0.2"), ("4.0", "4"), ("100", "100"), ("1E+3", "1000"), ("1E-7", "0.0000001"),
                            ("0.12345678901234567890123456789012345", "0.12345678901234567890123456789012345")):
            with self.subTest(value=value):
                self.assertEqual(dumps({"a": D(value)}), f'{{\n  "a": {text}\n}}\n')

    def test_what_is_not_an_exact_number_is_never_written(self):
        for bad in (D("NaN"), D("Infinity"), 0.2):
            with self.subTest(bad=bad), self.assertRaises((Problem, TypeError)):
                dumps({"a": bad})


class Joined(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name)
        self.prices = self.repo / "prices"
        self.prices.mkdir()
        self.checked("2026-12-25")
        self.model("claude-a", doc(GOOD, revised="2026-12-24"))
        self.model("claude-b", doc(GOOD | {"longPrompt": LONG}, revised="2026-12-20"))

    def checked(self, day):
        (self.repo / "checked.json").write_text(dumps({"checked": day}))

    def model(self, model_id, document):
        (self.prices / f"{model_id}.json").write_text(dumps(document))

    def refused(self, name):
        with self.assertRaises(Problem) as caught:
            joined(self.repo, TODAY)
        self.assertIn(name, str(caught.exception))

    def test_the_document_holds_every_model_and_the_newest_date(self):
        self.assertEqual(joined(self.repo, TODAY), {
            "schema": 1,
            "revised": "2026-12-24",
            "checked": "2026-12-25",
            "models": {"claude-a": [GOOD], "claude-b": [GOOD | {"longPrompt": LONG}]},
        })

    def test_one_broken_model_stops_the_whole_document(self):
        self.model("claude-b", doc(GOOD | {"output": D("5000")}))
        self.refused("prices/claude-b.json")

    def test_a_file_that_is_not_a_model_is_refused(self):
        for name in ("claude-c.txt", "claude-a.json.bak", "README.md",".DS_Store", "claude-Opus.json", "gpt-5.json",
                     "claude-haiku-4-5-20251001.json"):
            with self.subTest(name=name):
                (self.prices / name).write_text(dumps(doc(GOOD)))
                self.refused(name)
                (self.prices / name).unlink()

    def test_a_folder_or_a_link_is_refused(self):
        odd = self.prices / "claude-c.json"
        odd.mkdir()
        self.refused("claude-c.json")
        odd.rmdir()
        odd.symlink_to(self.prices / "claude-a.json")
        self.refused("claude-c.json")

    def test_a_prices_folder_that_is_a_link_is_refused(self):
        self.prices.rename(self.repo / "elsewhere")
        self.prices.symlink_to(self.repo / "elsewhere")
        self.refused("prices")

    def test_no_models_is_refused(self):
        for path in self.prices.iterdir():
            path.unlink()
        self.refused("prices")
        self.prices.rmdir()
        self.refused("prices")

    def test_a_bad_checked_date_is_refused(self):
        for bad in ("2026-13-01", "2062-12-25"):
            with self.subTest(bad=bad):
                self.checked(bad)
                self.refused("checked.json")
        (self.repo / "checked.json").write_text('{"checked": "2026-12-25", "by": "me"}')
        self.refused("checked.json")
        (self.repo / "checked.json").unlink()
        self.refused("checked.json")

    def test_a_document_over_the_apps_size_limit_is_refused(self):
        later = [GOOD | {"from": date.fromordinal(day).isoformat()} for day in range(700_000, 702_000)]
        self.model("claude-c", doc(GOOD, *later))
        self.refused("262144")


if __name__ == "__main__":
    unittest.main()
