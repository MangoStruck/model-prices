"""Stands in for `gh`. It keeps pull requests in the file `$FAKE_GH`, and never uses the network.

Each call is noted with the branches the remote held at that moment, so a test can prove what came first.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

PAGE = 30  # GitHub's own page size. gh prints one list per page.


def main() -> int:
    file, words = Path(os.environ["FAKE_GH"]), sys.argv[1:]
    state = json.loads(file.read_text())
    git = ["git", "--git-dir", state["remote"]]
    rows = subprocess.run([*git, "for-each-ref", "--format=%(refname:short) %(objectname)"], check=True,
                          capture_output=True, text=True).stdout.splitlines()
    state["calls"].append({"words": words, "remote": dict(row.split() for row in rows)})
    refused = any(part in " ".join(words) for part in state["refuse"])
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
                               "head": {"ref": values["--head"], "repo": {"full_name": values["--repo"]}}})
    elif words[:2] == ["pr", "close"]:
        state["pulls"][int(words[2]) - 1]["state"] = "closed"
    else:
        raise SystemExit(f"fake gh: unknown call {words}")
    file.write_text(json.dumps(state))
    return int(refused)


if __name__ == "__main__":
    sys.exit(main())
