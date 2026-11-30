"""Post feedback for a failed release classification on the matching open PR."""

import json
import os
import subprocess
from urllib.parse import urlencode

from image_tags import github

MARKER = "<!-- gh-tools:release-check -->"
BOT = "github-actions[bot]"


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


def request(method, path, body=None):
    command = [
        "gh",
        "api",
        "--method",
        method,
        f"repos/{os.environ['GITHUB_REPOSITORY']}/{path}",
    ]
    data = None
    if body is not None:
        command.extend(["--input", "-"])
        data = json.dumps({"body": body})
    subprocess.run(
        command, input=data, text=True, stdout=subprocess.DEVNULL, check=True
    )


def notify(run, branch):
    if run["event"] != "pull_request" or not run["head_repository"]:
        return
    if run["path"].split("@", 1)[0] != ".github/workflows/ci.yml":
        return

    attempts = f"actions/runs/{run['id']}/attempts/{run['run_attempt']}/jobs"
    checks = records(
        attempts,
        'select(.name == "Classify release changes / check") | {conclusion, html_url, steps}',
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
    if not rejected and check["conclusion"] != "success":
        return
    number = matching_pull_request(run, branch)
    if number is None:
        return

    body = None
    if rejected:
        body = (
            f"{MARKER}\n"
            "This PR stopped at release classification. "
            f"[Open the check for the specific reason]({check['html_url']}).\n\n"
            "For a change to the shipped image, choose exactly one label: "
            "`release:patch` for compatible fixes, `release:minor` for compatible features, "
            "or `release:major` for breaking changes. "
            "A breaking-change title needs `release:major`. "
            "Remove minor and major labels from docs-only or test-only changes. "
            "After correcting the classification, rerun the failed jobs."
        )
    update_comment(number, body)


if __name__ == "__main__":
    with open(os.environ["GITHUB_EVENT_PATH"]) as event:
        notify(json.load(event)["workflow_run"], os.environ["DEFAULT_BRANCH"])
