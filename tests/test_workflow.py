"""The scheduled workflow, read as text: what starts it, what each job may do, and what reaches a shell."""

import itertools
import re
import unittest
from pathlib import Path

TEXT = (Path(__file__).resolve().parent.parent / ".github/workflows/prices.yml").read_text()


def blocks(text, indent):
    """Each key at one indent, with the lines under it. A value on the key's own line comes first."""
    found, name = {}, None
    for line in text.splitlines():
        key = re.fullmatch(" " * indent + r"([\w-]+):(.*)", line)
        if key:
            name = key[1]
            if name in found:
                raise AssertionError(f"{name} is there twice")
            found[name] = key[2].strip() + "\n"
        elif re.match(f" {{0,{indent}}}[^ #]", line):
            name = None
        elif name and line.strip():
            found[name] += line + "\n"
    return found


def keys(block):
    """The keys right under a block, whatever is after them."""
    lines = [line for line in block.splitlines()[1:] if not line.strip().startswith("#")]
    indent = min(len(line) - len(line.lstrip()) for line in lines)
    return {name: value.strip() for name, value in blocks("\n".join(lines), indent).items()}


def commands(text):
    """What each `run:` hands to a shell: the rest of its line, and the lines further in than it."""
    found, lines = [], text.splitlines()
    for index, line in enumerate(lines):
        start = re.match(r"( *(?:- )?)run:(.*)", line)
        if start:
            more = itertools.takewhile(lambda row: not row.strip() or row.startswith(" " * (len(start[1]) + 1)),
                                       lines[index + 1:])
            found.append("\n".join([start[2], *more]).strip())
    return found


TOP = blocks(TEXT, 0)
JOBS = blocks("\n".join(TOP["jobs"].splitlines()[1:]), 2)


class Workflow(unittest.TestCase):
    def test_only_the_schedule_and_a_person_start_it(self):
        self.assertEqual(keys(TOP["on"]), {"schedule": '- cron: "17 */6 * * *"', "workflow_dispatch": ""})

    def test_a_job_can_only_do_what_it_says(self):
        self.assertEqual(TOP["permissions"], "{}\n")
        self.assertEqual({name: keys(blocks(job, 4)["permissions"]) for name, job in JOBS.items()}, {
            "check": {"contents": "read"},
            "publish": {"contents": "write", "pull-requests": "write"},
            "live": {"contents": "read"},
        })
        self.assertEqual(TEXT.count("permissions:"), 4)

    def test_one_run_at_a_time_and_never_cut_off(self):
        self.assertEqual(keys(TOP["concurrency"]), {"group": "prices", "cancel-in-progress": "false"})

    def test_where_each_job_runs_and_for_how_long(self):
        for name, job in JOBS.items():
            with self.subTest(job=name):
                self.assertEqual(blocks(job, 4)["runs-on"], "ubuntu-24.04\n")
                self.assertEqual(blocks(job, 4)["timeout-minutes"], "5\n")

    def test_publish_waits_for_check_and_live_for_nobody(self):
        needs = {name: blocks(job, 4).get("needs") for name, job in JOBS.items()}
        self.assertEqual(needs, {"check": None, "publish": "check\n", "live": None})
        self.assertNotRegex(TEXT, r"(?m)^\s*(- )?(if|continue-on-error):")  # So a failed check stops publish.

    def test_the_only_action_is_githubs_checkout_pinned_to_a_commit(self):
        used = re.findall(r"uses:(.*)", TEXT)
        self.assertEqual(len(used), len(JOBS))
        for action in used:
            self.assertRegex(action, r"\A actions/checkout@[0-9a-f]{40}( #.*)?\Z")

    def test_every_job_reads_main_and_only_publish_keeps_the_token(self):
        for name, job in JOBS.items():
            with self.subTest(job=name):
                self.assertEqual(len(re.findall(r"(?m)^ +ref: main$", job)), 1)
                self.assertEqual("persist-credentials: false" in job, name != "publish")
                self.assertEqual("fetch-depth: 0" in job, name == "publish")
        self.assertEqual(TEXT.count("github.token"), 1)
        self.assertIn("GH_TOKEN: ${{ github.token }}", JOBS["publish"])
        self.assertNotIn("secrets", TEXT)

    def test_nothing_is_pasted_into_a_shell(self):
        self.assertEqual(commands(TEXT), ["python3 check.py", "python3 publish.py", "python3 live.py"])
        self.assertEqual(TEXT.count("run:"), 3)
        for command in commands(TEXT):
            self.assertNotIn("${{", command)
        self.assertEqual(sorted(re.findall(r"\$\{\{.*?\}\}", TEXT)), [
            "${{ github.token }}", "${{ needs.check.outputs.plan }}", "${{ steps.check.outputs.plan }}"])
        self.assertIn("PLAN: ${{ needs.check.outputs.plan }}", JOBS["publish"])


if __name__ == "__main__":
    unittest.main()
