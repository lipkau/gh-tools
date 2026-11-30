"""Call GitHub's repository-scoped API through the runner's authenticated CLI."""

import json
import os
import subprocess


def command(path, *args):
    return ["gh", "api", f"repos/{os.environ['GITHUB_REPOSITORY']}/{path}", *args]


def github(path, query, *, paginate=False):
    args = ["--jq", query]
    if paginate:
        args.append("--paginate")
    return subprocess.check_output(command(path, *args), text=True).strip()


def request(method, path, body=None):
    args = ["--method", method]
    data = None
    if body is not None:
        args.extend(["--input", "-"])
        data = json.dumps({"body": body})
    subprocess.run(
        command(path, *args),
        input=data,
        text=True,
        stdout=subprocess.DEVNULL,
        check=True,
    )
