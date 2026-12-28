"""Stands in for `gh`. It keeps pull requests in the file `$FAKE_GH`, and never uses the network.

Each call is noted with the branches the remote held at that moment, so a test can prove what came first.
"""

import json
import os
import signal
import subprocess
import sys
from pathlib import Path

# Current versions of gh ask for 100 a page and merge the pages into one list. Older ones print one list per page.
# `publish.py` reads either form, and this prints the harder one, in short pages.
PAGE = 30


def main() -> int:
    file, words = Path(os.environ["FAKE_GH"]), sys.argv[1:]
    state = json.loads(file.read_text())
    git = ["git", "--git-dir", state["remote"]]
    if state["owner_moves"]:  # What the owner does to a branch after the job has read it.
        name, commit = state["owner_moves"]
        subprocess.run([*git, "update-ref", f"refs/heads/{name}", commit], check=True)
    rows = subprocess.run([*git, "for-each-ref", "--format=%(refname:short) %(objectname)"], check=True,
                          capture_output=True, text=True).stdout.splitlines()
    remote = dict(row.split() for row in rows)
    state["calls"].append({"words": words, "remote": remote})
    for pull in state["pulls"]:  # A request follows its branch for as long as there is one.
        pull["head"]["sha"] = remote.get(pull["head"]["ref"], pull["head"]["sha"])
    refused = any(part in " ".join(words) for part in state["refuse"])
    if any(part in " ".join(words) for part in state["kill"]):
        os.kill(os.getppid(), signal.SIGKILL)  # The run dies here, and so does whatever it was about to do.
        return 1
    if refused:
        print(state["error"], file=sys.stderr)
    elif any(part in " ".join(words) for part in state["garble"]):
        print('{"message": "not a list"}')
    elif words[0] == "api":
        fields = dict(word.split("=", 1) for flag, word in zip(words, words[1:]) if flag == "-f")
        found = [pull for pull in state["pulls"] if f"MangoStruck:{pull['head']['ref']}" == fields["head"]]
        for start in range(0, max(len(found), 1), PAGE):
            print(json.dumps(found[start:start + PAGE]), end="")
        if state["main_moves_to"]:
            subprocess.run([*git, "update-ref", "refs/heads/main", state["main_moves_to"]], check=True)
    elif words[:2] == ["pr", "create"]:
        values = dict(zip(words[2::2], words[3::2]))
        state["pulls"].append({"number": len(state["pulls"]) + 1, "state": "open", "merged_at": None,
                               "title": values["--title"], "body": values["--body"],
                               "head": {"ref": values["--head"], "sha": remote[values["--head"]],
                                        "repo": {"full_name": values["--repo"]}}})
    elif words[:2] == ["pr", "close"]:
        state["pulls"][int(words[2]) - 1]["state"] = "closed"
    else:
        raise SystemExit(f"fake gh: unknown call {words}")
    file.write_text(json.dumps(state))
    return int(refused)


if __name__ == "__main__":
    sys.exit(main())
