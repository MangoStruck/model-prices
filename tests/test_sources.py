"""Reading the official page and LiteLLM's list. The fixtures are today's two sources, cut down to what is read.

The prices expected here are written out, and never read from `prices/`, which changes when prices do.
"""

import json
import unittest
from decimal import Decimal as D
from pathlib import Path

from pricelib.rules import Problem
from pricelib.sources import litellm, official

FIXTURES = Path(__file__).resolve().parent / "fixtures"
PAGE = (FIXTURES / "pricing.md").read_text(encoding="utf-8")
LIST = (FIXTURES / "litellm.json").read_bytes()


def entry(prices, **more):
    """`prices` is the official table's order: input, 5-minute write, 1-hour write, cache read, output."""
    names = ("input", "cacheWrite5m", "cacheWrite1h", "cacheRead", "output")
    return dict(zip(names, map(D, prices.split()))) | more


ON_THE_PAGE = {
    "claude-fable-5-2": entry("8 10 16 0.2 40", fast=D(2)),
    "claude-mythos-5-2": entry("8 10 16 0.2 40", fast=D(2)),
    "claude-fable-5-1": entry("10 12.5 20 0.25 50"),
    "claude-mythos-5-1": entry("10 12.5 20 0.25 50"),
    "claude-fable-5": entry("10 12.5 20 1 50"),
    "claude-mythos-5": entry("10 12.5 20 1 50"),
    "claude-opus-5-6": entry("4 5 8 0.2 20", fast=D(2)),
    "claude-opus-5-5": entry("4 5 8 0.2 20", fast=D(2)),
    "claude-opus-5": entry("5 6.25 10 0.5 25", fast=D(2)),
    "claude-opus-4-8": entry("5 6.25 10 0.5 25"),
    "claude-opus-4-7": entry("5 6.25 10 0.5 25"),
    "claude-opus-4-6": entry("5 6.25 10 0.5 25"),
    "claude-opus-4-5": entry("5 6.25 10 0.5 25"),
    "claude-opus-4-1": entry("15 18.75 30 1.5 75"),
    "claude-opus-4": entry("15 18.75 30 1.5 75"),
    "claude-sonnet-5-6": entry("2 2.5 4 0.1 10"),
    "claude-sonnet-5-5": entry("2 2.5 4 0.1 10"),
    "claude-sonnet-5": entry("2 2.5 4 0.2 10"),
    "claude-sonnet-4-6": entry("3 3.75 6 0.3 15"),
    "claude-sonnet-4-5": entry("3 3.75 6 0.3 15"),
    "claude-sonnet-4": entry("3 3.75 6 0.3 15"),
    "claude-haiku-5-5": entry("0.1 0.125 0.2 0.01 0.5", longPrompt=entry("0.5 0.625 1 0.05 2.5", over=D(100000))),
    "claude-haiku-4-5": entry("1 1.25 2 0.1 5"),
}

PRICES = "## Model pricing"
FAST = "### Fast mode pricing"
PRICES_HEAD = ("| Model | Base input tokens | 5m cache writes | 1h cache writes | Cache hits and refreshes "
               "| Output tokens |")
FAST_HEAD = "| Model | Input | Output |"
OPUS = "| Claude Opus 5.6 | $4 / MTok | $5 / MTok | $8 / MTok | $0.20 / MTok<sup>2</sup> | $20 / MTok |\n"
FAST_OPUS = "| Claude Opus 5.6 | $8 USD / MTok | $40 USD / MTok |\n"
UP_TO = "Claude Haiku 5.5 (for prompts up to 100,000 tokens)"
OVER = "Claude Haiku 5.5 (for prompts over 100,000 tokens)"


def edited(*changes, page=PAGE):
    """The page with each (old, new) replaced. An old text that is not there exactly once is a mistake in the test."""
    for old, new in changes:
        if page.count(old) != 1:
            raise AssertionError(f"{old!r} is on the page {page.count(old)} times")
        page = page.replace(old, new)
    return page


def row(name):
    """The one line of the price table whose first cell starts with `name`."""
    [line] = [line for line in PAGE.split(FAST)[0].splitlines(keepends=True) if line.startswith(f"| {name} ")]
    return line


class Official(unittest.TestCase):
    def refused(self, page, *words):
        with self.assertRaises(Problem) as caught:
            official(page)
        for word in words:
            self.assertIn(word, str(caught.exception))
        self.assertNotIn("\n", str(caught.exception))

    def test_the_page_gives_23_models(self):
        self.assertEqual(official(PAGE), ON_THE_PAGE)

    def test_the_rest_of_the_page_is_ignored(self):
        batch = "### Batch processing\n\n| Model | Batch input | Batch output |\n| :- | -: | :-: |\n" \
                "| Claude Opus 5.6 | $2 / MTok | $10 / MTok |\n"
        page = f"---\ntitle: Pricing\n---\n\n| Tool | Tokens |\n| --- | --- |\n| Bash | 325 |\n\n{PAGE}\n" \
               f"*<sup>1 A footnote with $5 / MTok in it.</sup>*\n\n{batch}"
        legend = "* **MTok:** Million tokens. $5 / MTok is $5 for every million tokens."
        page = edited((FAST, f"{legend}\n\n## Cloud pricing\n\n{batch}\n{FAST}"), page=page)
        self.assertEqual(official(page), ON_THE_PAGE)
        self.assertEqual(official(page.replace("\n", "\r\n")), ON_THE_PAGE)
        self.assertEqual(official(page.replace("\n", " \n  ")), ON_THE_PAGE)

    def test_notes_and_footnote_marks_are_not_part_of_a_name_or_price(self):
        note = "Claude Opus 5.6 ([retired, except on Google Cloud (Google managed)](https://example.com/a_(b)))"
        for name in (note, "Claude Opus 5.6<sup>2</sup>", "Claude Opus 5.6<sup>1</sup><sup>2</sup> (limited)"):
            with self.subTest(name=name):
                page = edited((OPUS, OPUS.replace("Claude Opus 5.6", name)),
                              (FAST_OPUS, FAST_OPUS.replace("Claude Opus 5.6", name)))
                self.assertEqual(official(page), ON_THE_PAGE)

    def test_a_name_without_a_version_or_with_a_word_after_it_is_read(self):
        page = edited((OPUS, OPUS + OPUS.replace("Opus 5.6", "Mythos Preview") + OPUS.replace("5.6", "6 Fast")))
        self.assertEqual(set(official(page)) - set(ON_THE_PAGE), {"claude-mythos-preview", "claude-opus-6-fast"})

    def test_a_renamed_missing_or_repeated_heading_stops_the_run(self):
        for heading in (PRICES, FAST):
            for new in (heading.replace("pricing", "prices"), f"#{heading}", heading.lower(), ""):
                with self.subTest(heading=heading, new=new):
                    self.refused(edited((heading, new)), heading, "not 0 times")
            with self.subTest(heading=heading, new="twice"):
                self.refused(f"{PAGE}\n{heading}\n", heading, "not 2 times")

    def test_a_changed_column_stops_the_run(self):
        for heading, head in ((PRICES, PRICES_HEAD), (FAST, FAST_HEAD)):
            for new in (head.replace("nput", "nputs"), head.replace("Output", "Batch output"), f"{head} Notes |",
                        "|".join(reversed(head.split("|"))), head.rsplit("|", 2)[0] + "|"):
                with self.subTest(new=new):
                    self.refused(edited((head, new)), heading)

    def test_swapped_price_columns_stop_the_run(self):
        self.refused(edited(("5m cache writes | 1h cache writes", "1h cache writes | 5m cache writes")), PRICES)
        self.refused(edited(("| Input | Output |", "| Output | Input |")), FAST)

    def test_a_table_that_is_missing_or_has_no_rows_stops_the_run(self):
        prices, fast = PAGE.split(FAST)
        prices_only_head = "\n".join(prices.split("\n")[:4]) + "\n\n"
        fast_only_head = "\n".join(fast.split("\n")[:4]) + "\n"
        self.assertTrue(prices_only_head.endswith("| :---- |\n\n") and fast_only_head.endswith("| ----- |\n"))
        self.refused(f"{prices_only_head}{FAST}{fast}", PRICES)
        self.refused(f"{prices}{FAST}{fast_only_head}", FAST)
        self.refused(f"{PRICES}\n\nSee below.\n\n{FAST}{fast}", PRICES)
        self.refused(f"{prices}{FAST}\n", FAST)
        self.refused("", FAST, "not 0 times")

    def test_a_table_without_its_line_of_dashes_stops_the_run(self):
        self.refused(edited(("| ----- | ----- | ----- |\n", "")), FAST)
        self.refused(edited(("| ----- | ----- | ----- |\n", "| ----- | ----- |\n")), FAST)

    def test_a_broken_row_stops_the_run(self):
        haiku = row("Claude Haiku 4.5")
        for broken in (haiku.replace("| Claude", "Claude"), haiku.replace(" |\n", "\n"), f"New {haiku}",
                       haiku.replace(" |\n", " | new\n"), haiku.replace(" | $5 / MTok", ""),
                       haiku.replace("$5 / MTok", "$5 / MTok | $6 / MTok"), haiku.replace("Claude Haiku 4.5", ""),
                       "<!-- a comment -->\n"):
            with self.subTest(broken=broken):
                self.refused(edited((haiku, broken)), PRICES)

    def test_rows_outside_the_table_stop_the_run(self):
        haiku = row("Claude Haiku 4.5")
        for apart in (f"\n{haiku}", f"\nOlder models:\n{haiku}", "\n" + haiku.strip("| \n") + "\n"):
            with self.subTest(apart=apart):
                self.refused(edited((haiku, apart)), PRICES)

    def refused_in_both(self, text):
        """The page is refused with `text` at the end of either section, and the message names that section."""
        for heading, page in ((PRICES, edited((FAST, f"{text}\n{FAST}"))), (FAST, f"{PAGE}\n{text}")):
            with self.subTest(heading=heading, text=text):
                self.refused(page, heading)

    def test_a_table_under_a_smaller_heading_stops_the_run(self):
        haiku, opus = row("Claude Haiku 4.5"), "| Claude Opus 5 | $10 USD / MTok | $50 USD / MTok |\n"
        prices_dashes, fast_dashes = "| :- | :- | :- | :- | :- | :- |\n", "| - | - | - |\n"
        for level in ("###", "####", "######"):
            moved = f"\n{level} Smaller models\n\n{PRICES_HEAD}\n{prices_dashes}{haiku.replace('$1 ', '$2 ')}"
            with self.subTest(level=level):
                self.refused(edited((haiku, moved)), PRICES, "one table")
        for level in ("####", "######"):
            moved = f"\n{level} Research preview\n\n{FAST_HEAD}\n{fast_dashes}{opus.replace('$10', '$15')}"
            with self.subTest(level=level):
                self.refused(edited((opus, moved)), FAST, "one table")

    def test_a_price_table_after_the_fast_mode_section_stops_the_run(self):
        """Fast mode is a smaller heading than the prices, so it may sit in the middle of their section."""
        self.refused(f"{PAGE}\n### Smaller models\n\n{PRICES_HEAD}\n", PRICES, "one table")

    def test_a_second_price_table_anywhere_on_the_page_stops_the_run(self):
        haiku = row("Claude Haiku 4.5")
        table = f"{PRICES_HEAD}\n| :- | :- | :- | :- | :- | :- |\n{haiku.replace('$1 ', '$2 ')}"
        for level in ("#", "##"):
            other = f"{level} Smaller models\n\n{table}"
            for page in (edited((haiku, f"\n{other}")), f"{PAGE}\n{other}", f"{other}\n{PAGE}", f"{table}\n{PAGE}"):
                with self.subTest(page=page):
                    self.refused(page, PRICES, "Base input tokens")
        tools = "| Tool | Tokens |\n| - | - |\n| Bash | 325 |\n"
        for empty in ("", "  "):
            page = f"{PAGE}\n## Tools\n\n{tools}{empty}\n{table}{empty}\n{tools}"
            with self.subTest(between="other tables", empty=empty):
                self.refused(page, PRICES, "Base input tokens")

    def test_a_second_price_table_is_found_wherever_its_line_of_dashes_is(self):
        tools = "| Tool | Tokens |\n| - | - |\n| Bash | 325 |\n"
        for above in (tools, f"{tools}## Smaller models\n", "Input | output, by model:\n", f"Tools:\n{tools}Models:\n"):
            for dashes in ("| :- | :- | :- | :- | :- | :- |", "-|-|-|-|-|-", "  | --- | :-: | -: | - | - | - |  "):
                text = f"{above}{PRICES_HEAD}\n{dashes}"
                for text in (text, "> " + text.replace("\n", "\n> ")):
                    with self.subTest(text=text):
                        self.refused(f"{PAGE}\n## Tools\n\n{text}\n", PRICES, "Base input tokens")
        without = f"{PAGE}\n## Smaller models\n\n{PRICES_HEAD}\n{row('Claude Haiku 4.5')}"
        self.refused(without, PRICES, "Base input tokens")

    def test_a_second_price_table_is_known_by_its_base_input_column(self):
        for head in ("| Model | Base input tokens | Output tokens |", "| Base input tokens | Model |",
                     "| Model |  Base  input tokens<sup>1</sup> |", "Model | Base input tokens",
                     "Older models:\n| Model | Base input tokens |", "> | Model | Base input tokens |"):
            with self.subTest(head=head):
                self.refused(f"{PAGE}\n## Smaller models\n\n{head}\n| - | - |\n", PRICES, "Base input tokens")

    def test_the_words_base_input_tokens_outside_a_header_are_ignored(self):
        words = "* **Base input tokens:** What a prompt costs.\n\n| Term | Meaning |\n| - | - |\n" \
                "| Base input tokens | What a prompt costs |\n"
        self.assertEqual(official(f"{words}\n{PAGE}\n## Terms\n\n{words}"), ON_THE_PAGE)

    def test_a_section_ends_at_the_next_heading_that_is_not_smaller(self):
        for level in ("#", "##"):
            with self.subTest(heading=PRICES, level=level):
                self.assertEqual(official(edited((FAST, f"{level} Cloud pricing\n\n{OPUS}\n{FAST}"))), ON_THE_PAGE)
        page = edited((FAST, f"## Features\n\n{FAST}"))
        for level in ("#", "##", "###"):
            with self.subTest(heading=FAST, level=level):
                self.assertEqual(official(f"{page}\n{level} Batch processing\n\n{OPUS}"), ON_THE_PAGE)

    def test_a_smaller_heading_without_a_price_is_read(self):
        page = edited((FAST, f"### About prices\n\nPrices are in USD.\n\n{FAST}\n\n#### Platforms\n\nAll of them."))
        self.assertEqual(official(page), ON_THE_PAGE)

    def test_html_or_code_in_a_section_stops_the_run(self):
        self.refused_in_both("<table><tr><td>Claude Haiku 6</td><td>Free</td></tr></table>\n")
        self.refused_in_both("  <table class=\"prices\">\n<tr>\n<td>Claude Haiku 6</td>\n</tr>\n</table>\n")
        self.refused_in_both("Older models: <PriceTable model=\"claude-haiku-4\" />\n")
        # A line that looks like the next heading, but is not one, must not hide what comes after it.
        for start, end in (("<!--", "-->"), ("```", "```"), ("~~~", "~~~")):
            self.refused_in_both(f"{start}\n# Old prices\n{end}\n\n{OPUS}")
        for line in ("    # Old prices", "See below.\u2028# Old prices", "See below.\x0c# Old prices"):
            self.refused_in_both(f"{line}\n\n{OPUS}")

    def test_notes_of_the_kind_the_page_uses_are_read(self):
        note = "<Note>\nPrices are in USD.\n</Note>\n\n<Tip>Save with caching.</Tip>\n"
        self.assertEqual(official(edited((FAST, f"{note}\n{FAST}\n\n{note}"))), ON_THE_PAGE)
        self.refused_in_both(f"<Note>\n{OPUS}</Note>\n")

    def test_a_price_outside_the_table_stops_the_run(self):
        self.refused_in_both("* Claude Haiku 6: $1 / MTok in, $5 / MTok out\n")
        self.refused_in_both("Claude Haiku 6 costs $1 per million input tokens.\n")
        self.refused_in_both("#### Claude Haiku 6\n\n* **Input:** $1 / MTok\n* **Output:** $5 / MTok\n")

    def test_the_same_model_twice_stops_the_run(self):
        self.refused(edited((OPUS, OPUS * 2)), "Claude Opus 5.6")
        self.refused(edited((OPUS, OPUS + OPUS.replace("5.6", "5.6 (limited)"))), "Claude Opus 5.6", "twice")
        self.refused(edited((FAST_OPUS, FAST_OPUS * 2)), "Claude Opus 5.6")
        self.refused(edited((UP_TO, "Claude Haiku 5.5")), "claude-haiku-5-5")
        self.refused(edited((OVER, UP_TO.replace("100,000", "200,000"))), "Claude Haiku 5.5")

    def test_a_name_that_is_not_one_model_stops_the_run(self):
        for name in ("Claude Opus 5.6 and Claude Opus 5.7", "Claude Opus 5.6 / 5.7", "Claude Opus 5.6, 5.7", "Opus 5.6",
                     "Claude", "Claude Opus 5.6 (beta", "Claude Opus 5.6)", "Claude Opus 5(beta).6", "Claude Opus 5.6*",
                     "Claude Opus 5.", "GPT 6", "[Claude Opus 5.6](https://example.com)", "Claude Opus 5<sup>2</sup>.6",
                     "Claude Opüs 5.6", "Claude " + "Opus " * 20):
            with self.subTest(name=name):
                self.refused(edited((OPUS, OPUS.replace("Claude Opus 5.6", name))), PRICES)

    def test_a_note_that_says_when_a_price_starts_or_ends_stops_the_run(self):
        """Its price would otherwise be proposed from today."""
        for note in ("from February 1", "From 2027-02-01", "through January 31", "Until the end of the year",
                     "starting next week", "introductory price, ends May 1", "new on 1 Sept. 2027", "DECEMBER only",
                     "[new price](https://example.com/a) (from March 3)", "limited (until June) availability"):
            for line in (OPUS, FAST_OPUS):
                page = edited((line, line.replace("5.6", f"5.6 ({note})")))
                with self.subTest(note=note, line=line):
                    self.refused(page, "Claude Opus 5.6", "starts or ends")

    def test_a_note_with_only_part_of_such_a_word_is_read(self):
        for note in ("AWS Marketplace only", "may be limited", "restarting", "Decommissioned", "throughput limits"):
            with self.subTest(note=note):
                self.assertEqual(official(edited((OPUS, OPUS.replace("5.6", f"5.6 ({note})")))), ON_THE_PAGE)

    def test_a_price_not_written_as_dollars_stops_the_run(self):
        for price in ("4 / MTok", "€4 / MTok", "$4", "$4 / KTok", "$4/MTok", "$4 / MTok / month", "$-4 / MTok",
                      "$4–$5 / MTok", "$1,000 / MTok", "$.4 / MTok", "$4. / MTok", "$4e1 / MTok", "$٤ / MTok",
                      "Free", "", "$4 / MTok (beta)", "$4<sup>2</sup>0 / MTok", f"${'9' * 1_000_001} / MTok"):
            with self.subTest(price=price):
                self.refused(edited((OPUS, OPUS.replace("$4 / MTok", price))), "Claude Opus 5.6")
                self.refused(edited((FAST_OPUS, FAST_OPUS.replace("$8 USD / MTok", price))), "Claude Opus 5.6")

    def test_a_price_with_extra_words_stops_the_run(self):
        self.refused(edited((OPUS, OPUS.replace("$4 / MTok", "$4 / MTok through January 31"))),
                     "Claude Opus 5.6", "$4 / MTok through January 31")

    def test_a_price_outside_the_rules_stops_the_run(self):
        for old, new, field in (("$4 ", "$0 ", "input"), ("$20 ", "$1000.01 ", "output"),
                                ("$0.20 ", "$4.01 ", "cacheRead")):
            with self.subTest(field=field):
                self.refused(edited((OPUS, OPUS.replace(old, new))), "claude-opus-5-6", field)
        over = row("Claude Haiku 5.5 (for prompts over")
        self.refused(edited((over, over.replace("$1 ", "$0 "))), "claude-haiku-5-5", "longPrompt.cacheWrite1h")

    def test_a_long_prompt_price_needs_both_rows(self):
        for name in (UP_TO, OVER):
            with self.subTest(missing=name):
                self.refused(edited((row(name), "")), "claude-haiku-5-5")

    def test_a_long_prompt_price_needs_one_limit_in_words_we_know(self):
        for old, new in ((UP_TO, UP_TO.replace("100,000", "200,000")), (OVER, OVER.replace("100,000", "100K")),
                         (OVER, OVER.replace("over", "above")), (OVER, "Claude Haiku 5.5 (prompts > 100,000 tokens)"),
                         (OVER, f"{OVER} (for prompts over 200,000 tokens)"), (OVER, OVER.replace("100,000", "0"))):
            with self.subTest(new=new):
                self.refused(edited((old, new)), PRICES, "aiku", "prompt")
        self.refused(PAGE.replace("100,000", "100,00"), PRICES, "Haiku 5.5", "prompt")

    def test_a_single_row_for_some_prompts_only_stops_the_run(self):
        for note in ("(for prompts over 200,000 tokens)", "(≤ 200K tokens)", "(Short Prompts)"):
            with self.subTest(note=note):
                self.refused(edited((OPUS, OPUS.replace("5.6", f"5.6 {note}"))), PRICES, "pus", "prompt")

    def test_the_long_prompt_rows_may_come_in_either_order(self):
        up_to, over = row(UP_TO), row(OVER)
        self.assertEqual(official(edited((up_to + over, over + up_to))), ON_THE_PAGE)

    def test_fast_mode_multiplies_input_and_output_alike(self):
        page = edited((FAST_OPUS, "| Claude Opus 5.6 | $10 / MTok | $50 / MTok |\n"))
        self.assertEqual(official(page)["claude-opus-5-6"]["fast"], D("2.5"))
        self.refused(edited((FAST_OPUS, FAST_OPUS.replace("$40", "$50"))), "Claude Opus 5.6")

    def test_fast_mode_outside_the_rules_stops_the_run(self):
        for prices in ("$2 USD / MTok | $10 USD / MTok", "$44 USD / MTok | $220 USD / MTok"):
            with self.subTest(prices=prices):
                self.refused(edited((FAST_OPUS, f"| Claude Opus 5.6 | {prices} |\n")), "claude-opus-5-6", "fast")

    def test_fast_mode_for_a_model_without_a_price_stops_the_run(self):
        self.refused(edited((OPUS, "")), "Claude Opus 5.6", FAST)

    def test_fast_mode_for_some_prompts_only_stops_the_run(self):
        note = "5.6 (for prompts up to 100,000 tokens)"
        self.refused(edited((FAST_OPUS, FAST_OPUS.replace("5.6", note))), "Claude Opus 5.6", FAST)


PER_TOKEN = {"litellm_provider": "anthropic", "input_cost_per_token": 4e-06, "cache_creation_input_token_cost": 5e-06,
             "cache_creation_input_token_cost_above_1hr": 8e-06, "cache_read_input_token_cost": 2e-07,
             "output_cost_per_token": 2e-05}
ABOVE_100K = {"input_cost_per_token_above_100k_tokens": 2e-05,
              "cache_creation_input_token_cost_above_100k_tokens": 2.5e-05,
              "cache_creation_input_token_cost_above_1hr_above_100k_tokens": 4e-05,
              "cache_read_input_token_cost_above_100k_tokens": 1e-06,
              "output_cost_per_token_above_100k_tokens": 1e-04}
ABOVE_200K = {name.replace("100k", "200k"): price for name, price in ABOVE_100K.items()}


def without(fields, name):
    return {key: value for key, value in fields.items() if key != name}


class LiteLLM(unittest.TestCase):
    def read(self, **rows):
        """What is read from these rows and one that always works, whose own prices are checked and left out."""
        found = litellm(json.dumps({"claude-good-1": PER_TOKEN} | rows).encode())
        self.assertEqual(found.pop("claude-good-1"), entry("4 5 8 0.2 20"))
        return found

    def test_todays_list_agrees_with_the_page(self):
        found = litellm(LIST)
        preview = found.pop("claude-mythos-preview")
        self.assertEqual(preview, entry("10 12.5 20 1 50"))
        gone = {"claude-opus-4-1", "claude-opus-4", "claude-sonnet-4"}
        expected = {name: prices for name, prices in ON_THE_PAGE.items() if name not in gone}
        expected["claude-opus-5-6"] = without(expected["claude-opus-5-6"], "fast")
        self.assertEqual(found, expected)

    def test_a_price_per_token_becomes_the_exact_price_per_million(self):
        text = json.dumps({"claude-good-1": PER_TOKEN})
        self.assertIn('"cache_read_input_token_cost": 2e-07', text)
        price = litellm(text.encode())["claude-good-1"]["cacheRead"]
        self.assertIsInstance(price, D)
        self.assertEqual(price, D("0.2"))

    def test_long_prompt_prices_are_read_with_their_limit(self):
        prices = entry("20 25 40 1 100")
        found = self.read(**{"claude-a": PER_TOKEN | ABOVE_100K})
        self.assertEqual(found, {"claude-a": entry("4 5 8 0.2 20", longPrompt=prices | {"over": D(100000)})})
        found = self.read(**{"claude-a": PER_TOKEN | ABOVE_200K})
        self.assertEqual(found["claude-a"]["longPrompt"], prices | {"over": D(200000)})

    def test_batch_prices_are_not_long_prompt_prices(self):
        batches = {f"{name}_batches": price for name, price in ABOVE_100K.items()}
        self.assertEqual(self.read(**{"claude-a": PER_TOKEN | batches}), {"claude-a": entry("4 5 8 0.2 20")})

    def test_a_long_prompt_price_in_an_unknown_form_only_costs_its_own_row(self):
        """The row confirms nothing. Without this it would confirm the model as one that has no long-prompt price."""
        for field in ("tiered_pricing", "input_cost_per_token_above_1m_tokens", "output_cost_per_token_above_9_tokens",
                      "output_cost_per_token_above_200k_tokens_priority", "input_cost_per_image_above_128k_tokens",
                      "cache_creation_input_token_cost_above_12hr_above_100k_tokens", "input_cost_above_100k_tokens"):
            for known in ({}, ABOVE_100K):
                with self.subTest(field=field, known=known):
                    self.assertEqual(self.read(**{"claude-a": PER_TOKEN | known | {field: 8e-06}}), {})

    def test_fast_mode_is_read(self):
        found = self.read(**{"claude-a": PER_TOKEN | {"provider_specific_entry": {"us": 1.1, "fast": 2.0}}})
        self.assertEqual(found, {"claude-a": entry("4 5 8 0.2 20", fast=D(2))})
        for other in (None, "fast", ["fast"], {"us": 1.1}):
            with self.subTest(other=other):
                found = self.read(**{"claude-a": PER_TOKEN | {"provider_specific_entry": other}})
                self.assertEqual(found, {"claude-a": entry("4 5 8 0.2 20")})

    def test_other_ids_and_providers_are_skipped(self):
        other = {name: PER_TOKEN for name in ("claude-opus-4-5-20251101", "gpt-6", "anthropic/claude-a", "Claude-a",
                                              "claude-sonnet-4-5-20250929-v1:0", "claude-a\n")}
        self.assertEqual(self.read(**other), {})
        for provider in ("bedrock", "vertex_ai-anthropic_models", None, ["anthropic"]):
            with self.subTest(provider=provider):
                self.assertEqual(self.read(**{"claude-a": PER_TOKEN | {"litellm_provider": provider}}), {})

    def test_a_row_without_all_five_prices_is_skipped(self):
        for name in without(PER_TOKEN, "litellm_provider"):
            with self.subTest(missing=name):
                self.assertEqual(self.read(**{"claude-a": without(PER_TOKEN, name)}), {})
        for name in ABOVE_100K:
            with self.subTest(missing=name):
                self.assertEqual(self.read(**{"claude-a": PER_TOKEN | without(ABOVE_100K, name)}), {})

    def test_a_row_that_cannot_be_used_is_skipped(self):
        for bad in ({"input_cost_per_token": "4e-06"}, {"input_cost_per_token": True}, {"input_cost_per_token": None},
                    {"input_cost_per_token": 0}, {"input_cost_per_token": -4e-06}, {"input_cost_per_token": 1},
                    {"input_cost_per_token": float("nan")}, {"input_cost_per_token": float("inf")},
                    {"cache_read_input_token_cost": 5e-06}, ABOVE_100K | ABOVE_200K,
                    {"provider_specific_entry": {"fast": "2"}}, {"provider_specific_entry": {"fast": 11}}):
            with self.subTest(bad=bad):
                self.assertEqual(self.read(**{"claude-a": PER_TOKEN | bad}), {})
        for bad in (None, 4, "claude", [PER_TOKEN], {"alias_of": "claude-good-1"}):
            with self.subTest(bad=bad):
                self.assertEqual(self.read(**{"claude-a": bad}), {})

    def test_an_enormous_number_only_costs_its_own_row(self):
        text = json.dumps({"claude-good-1": PER_TOKEN, "claude-a": PER_TOKEN | {"input_cost_per_token": 12345}})
        self.assertEqual(set(litellm(text.replace("12345", "1e999999").encode())), {"claude-good-1"})

    def test_a_repeated_key_does_not_stop_the_run(self):
        row_text = json.dumps(PER_TOKEN)
        text = f'{{"gemini-4": {{"mode": "chat", "mode": "chat"}}, "gemini-4": {{}}, "claude-good-1": {row_text}}}'
        self.assertEqual(litellm(text.encode()), {"claude-good-1": entry("4 5 8 0.2 20")})

    def test_an_answer_that_cannot_be_read_stops_the_run(self):
        usable = json.dumps({"claude-good-1": PER_TOKEN}).encode()
        for data in (b"", b"<!DOCTYPE html>", usable[:-1], usable[:-1] + b', "x": "\xff"}', b"[" * 200_000,
                     usable[:-1] + b', "x": 1e9999999999999999999}', b"[]", b"null", b"{}",
                     b'{"gpt-6": {"litellm_provider": "openai"}}', b'{"claude-a": {}}'):
            with self.subTest(data=data[:40]), self.assertRaises(Problem) as caught:
                litellm(data)
            self.assertIn("LiteLLM", str(caught.exception))
            self.assertNotIn("\n", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
