"""Tell a PR why its release classification failed, before or after its merge."""

import json
import os
import re
from urllib.parse import urlencode

from github_api import github, job_log, request

MARKER = "<!-- gh-tools:release-check -->"
BOT = "github-actions[bot]"
GUIDE = "https://github.com/lipkau/gh-tools#automatic-container-releases"
# How the log shows the error annotation release_policy.py prints. Each one names its PR first.
REASON = re.compile(r"##\[error\](PR #(\d+) .{1,500})")


def records(path, fields, *, items=".[]"):
    return [
        json.loads(line)
        for line in github(path, f"{items} | {fields}", paginate=True).splitlines()
    ]


def matching_pull_request(run, branch):
    query = urlencode(
        {
            "state": "open",
            "base": branch,
            "head": f"{run['head_repository']['owner']['login']}:{run['head_branch']}",
        }
    )
    pulls = records(f"pulls?{query}", "{number, sha: .head.sha}")
    return next((pr["number"] for pr in pulls if pr["sha"] == run["head_sha"]), None)


def update_comment(number, body):
    path = f"issues/{number}/comments"
    comments = records(
        path,
        f'select(.user.login == "{BOT}" and (.body | startswith("{MARKER}"))) | {{id, body}}',
    )
    existing = next(iter(comments), None)
    if body is None and existing:
        request("DELETE", f"issues/comments/{existing['id']}")
    elif body is not None:
        if existing and existing["body"] != body:
            request("PATCH", f"issues/comments/{existing['id']}", body)
        elif not existing:
            request("POST", path, body)


def feedback(reason, url, *, merged):
    if merged:
        problem = (
            "This merged PR blocks every release until its classification is corrected"
        )
        rerun = f"rerun the failed jobs of [the newest blocked run]({url})"
    else:
        problem = "This PR stopped at release classification"
        rerun = f"[rerun the failed jobs]({url})"
    # A fork's PR controls its own log. A code block keeps links and mentions in it inert.
    details = f":\n\n~~~text\n{reason}\n~~~" if reason else "."
    return (
        f"{MARKER}\n{problem}{details}\n\n"
        f"Correct it as described in the [release guide]({GUIDE}), then {rerun}."
    )


def notify(run, branch):
    if run["event"] not in ("pull_request", "push") or not run["head_repository"]:
        return
    if run["path"].split("@", 1)[0] != ".github/workflows/ci.yml":
        return
    merged = run["event"] == "push"
    if merged and run["head_branch"] != branch:
        return

    attempts = f"actions/runs/{run['id']}/attempts/{run['run_attempt']}/jobs"
    checks = records(
        attempts,
        'select(any(.steps[]?; .name == "Reject malformed pull request")) | {id, conclusion, html_url, steps}',
        items=".jobs[]",
    )
    check = next(iter(checks), None)
    if check is None or check["conclusion"] not in ("failure", "success"):
        return
    rejected = any(
        step["name"] == "Reject malformed pull request"
        and step["conclusion"] == "failure"
        for step in check["steps"]
    )
    if not rejected and (merged or check["conclusion"] != "success"):
        return
    found = REASON.search(job_log(check["id"])) if rejected else None
    if merged:
        # The PR to correct is often an earlier one than the PR this run merged.
        number = int(found[2]) if found else None
    else:
        number = matching_pull_request(run, branch)
    if number is None:
        return

    body = None
    if rejected:
        body = feedback(found and found[1], check["html_url"], merged=merged)
    update_comment(number, body)


if __name__ == "__main__":
    with open(os.environ["GITHUB_EVENT_PATH"]) as event:
        notify(json.load(event)["workflow_run"], os.environ["DEFAULT_BRANCH"])
