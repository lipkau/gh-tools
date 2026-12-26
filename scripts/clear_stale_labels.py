"""Remove a work-in-progress label from closed issues and pull requests across an owner's repositories.

Agents claim an issue with the label and remove it once their pull request merges or closes.
This sweep catches the ones they miss. Searching across repositories needs a token that can see
them all, which the runner's own token can't.
"""

import json
import os
import subprocess
import sys
from urllib.parse import quote, urlsplit


def search_query(owner, label):
    # Archived repositories are read-only, so their labels can't be removed.
    return f'user:{owner} is:closed archived:false label:"{label}"'


def repository(repository_url):
    """`https://api.github.com/repos/<owner>/<repo>` -> `<owner>/<repo>`."""
    return urlsplit(repository_url).path.removeprefix("/repos/")


def label_path(repository_url, number, label):
    return f"repos/{repository(repository_url)}/issues/{number}/labels/{quote(label, safe='')}"


def closed_with_label(owner, label):
    output = subprocess.check_output(
        [
            "gh",
            "api",
            "--method",
            "GET",
            "search/issues",
            "-f",
            f"q={search_query(owner, label)}",
            "-f",
            "per_page=100",
            "--paginate",
            "--jq",
            ".items[] | {repository_url, number, html_url}",
        ],
        text=True,
    )
    return [json.loads(line) for line in output.splitlines()]


def remove_label(item, label):
    """Return False only when the label is still there after the call."""
    result = subprocess.run(
        [
            "gh",
            "api",
            "--method",
            "DELETE",
            label_path(item["repository_url"], item["number"], label),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    # The search index lags behind label changes, so the label may already be gone.
    return result.returncode == 0 or "HTTP 404" in result.stderr


def main():
    owner = os.environ["OWNER"]
    label = os.environ["LABEL"]
    dry_run = os.environ.get("DRY_RUN") == "true"

    failed = []
    for item in closed_with_label(owner, label):
        if dry_run:
            print(f"would remove {label!r}: {item['html_url']}")
        elif remove_label(item, label):
            print(f"removed {label!r}: {item['html_url']}")
        else:
            failed.append(item["html_url"])
            print(f"::error::could not remove {label!r} from {item['html_url']}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
