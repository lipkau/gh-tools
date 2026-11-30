"""Require an explicit compatibility decision for every shipped change."""

import json
import os
import re
import subprocess
import tomllib
from dataclasses import dataclass
from time import sleep

from image_tags import STABLE_VERSION, github

LEVELS = ("patch", "minor", "major")
RENOVATE = "renovate[bot]"
BREAKING_TITLE = re.compile(r"^[A-Za-z][\w-]*(?:\([^)]+\))?!:")
PR_FIELDS = "{number, title, labels: [.labels[].name], author: .user.login}"


class ClassificationError(ValueError):
    """The PR needs a release classification correction."""


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def is_ancestor(base, descendant):
    command = ["git", "merge-base", "--is-ancestor", base, descendant]
    status = subprocess.run(command, check=False).returncode
    if status not in (0, 1):
        raise subprocess.CalledProcessError(status, command)
    return status == 0


def stable_tags(*filters):
    tags = git("tag", "--list", "--sort=-version:refname", *filters)
    return [tag for tag in tags.splitlines() if STABLE_VERSION.fullmatch(tag)]


def shipped_project(revision, path):
    config = tomllib.loads(git("show", f"{revision}:{path}"))
    project = config.get("project", {})
    extras = project.get("optional-dependencies", {})
    extras.pop("dev", None)
    if not extras:
        project.pop("optional-dependencies", None)
    return config


def shipped_change(base, revision, paths):
    diff = ("diff", "--name-only", "--no-renames")
    changed = git(*diff, "-z", base, revision, "--", *paths).split("\0")
    for path in filter(None, changed):
        if path.rsplit("/", 1)[-1] != "pyproject.toml":
            return True
        if git(*diff, "--diff-filter=AD", base, revision, "--", path):
            return True
        if shipped_project(base, path) != shipped_project(revision, path):
            return True
    return False


def release_labels(pr):
    return [label for label in pr["labels"] if label.startswith("release:")]


def classify(pr, *, shipped=True):
    labels = release_labels(pr)
    number = pr["number"]
    if not shipped:
        if set(labels) <= {"release:patch", "release:review"}:
            return None
        raise ClassificationError(
            f"PR #{number} changes no shipped inputs but requests: {', '.join(labels)}."
        )
    valid = [f"release:{level}" for level in LEVELS]
    if len(labels) != 1 or labels[0] not in valid:
        current = ", ".join(labels) or "none"
        raise ClassificationError(
            f"PR #{number} needs exactly one release:patch, release:minor, or "
            f"release:major label. Found: {current}."
        )

    label = labels[0]
    level = label.removeprefix("release:")
    if BREAKING_TITLE.match(pr["title"]) and level != "major":
        raise ClassificationError(
            f"PR #{number} has a breaking-change title and needs release:major."
        )
    if pr["author"] == RENOVATE:
        verify_renovate_label(number, label)
    return level


def verify_renovate_label(number, label):
    authors = github(
        f"pulls/{number}/commits", '.[] | .author.login // "unknown"', paginate=True
    ).splitlines()
    if authors and all(author == RENOVATE for author in authors):
        return

    actors = github(
        f"issues/{number}/events",
        f'.[] | select(.event == "labeled" and .label.name == {json.dumps(label)}) | .actor.type',
        paginate=True,
    ).splitlines()
    if not actors or actors[-1] != "User":
        raise ClassificationError(
            f"PR #{number} has changes from someone other than Renovate. "
            f"Review its compatibility and have a maintainer apply the release label."
        )


def pull_request(number):
    # Renovate can add labels after the opening event has started CI.
    for attempt in range(7):
        pr = json.loads(github(f"pulls/{number}", PR_FIELDS))
        if pr["author"] != RENOVATE or release_labels(pr) or attempt == 6:
            return pr
        sleep(5)
    raise AssertionError("unreachable")


def merged_pull_request(sha, branch):
    query = (
        f".[] | select(.merged_at != null and .merge_commit_sha == {json.dumps(sha)} "
        f"and .base.ref == {json.dumps(branch)}) | {PR_FIELDS}"
    )
    matches = github(f"commits/{sha}/pulls", query, paginate=True).splitlines()
    if len(matches) != 1:
        raise ValueError(
            f"Shipped commit {sha} must match exactly one PR merged into {branch}."
        )
    return json.loads(matches[0])


@dataclass(frozen=True)
class ReleasePlan:
    version: str
    decisions: tuple[tuple[int, str], ...] = ()

    @property
    def notes(self):
        return "\n".join(f"PR #{number}: {level}" for number, level in self.decisions)


def release_plan(revision, versions, paths, branch):
    existing = stable_tags("--points-at", revision)
    if existing:
        return ReleasePlan(existing[0])
    if not versions:
        raise ValueError(
            "No stable release baseline. Review the initial version and tag the approved commit."
        )

    previous = versions[0]
    base = git("rev-parse", f"{previous}^{{commit}}")
    if not is_ancestor(base, revision) or not shipped_change(base, revision, paths):
        return None

    decisions = {}
    commits = git(
        "rev-list", "--reverse", "--first-parent", f"{base}..{revision}"
    ).splitlines()
    for sha in commits:
        if shipped_change(f"{sha}^1", sha, paths):
            pr = merged_pull_request(sha, branch)
            decisions[pr["number"]] = classify(pr)

    level = max(decisions.values(), key=LEVELS.index)
    major, minor, patch = (int(part) for part in previous[1:].split("."))
    version = {
        "major": f"v{major + 1}.0.0",
        "minor": f"v{major}.{minor + 1}.0",
        "patch": f"v{major}.{minor}.{patch + 1}",
    }[level]
    return ReleasePlan(version, tuple(decisions.items()))


def report(message):
    print(message)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a") as output:
            print(message, file=output)


def check(paths, branch, number):
    revision = git("rev-parse", "HEAD")
    if number:
        shipped = shipped_change(f"{revision}^1", revision, paths)
        if level := classify(pull_request(number), shipped=shipped):
            report(f"PR #{number}: {level}")
        return

    default = f"origin/{branch}"
    if not is_ancestor(revision, default):
        raise ValueError(f"{revision} is not on {branch}")
    if plan := release_plan(revision, stable_tags("--merged", default), paths, branch):
        report(f"Release {plan.version}\n\n{plan.notes}")


def parse_paths(value):
    paths = value.splitlines()
    if not paths or any(not path.strip() for path in paths):
        raise ValueError("List the paths that affect the shipped image.")
    return paths


if __name__ == "__main__":
    number = os.environ.get("PR_NUMBER")
    try:
        check(
            parse_paths(os.environ["RELEASE_PATHS"]),
            os.environ["DEFAULT_BRANCH"],
            number,
        )
    except ClassificationError as error:
        if not number or not (output_path := os.environ.get("GITHUB_OUTPUT")):
            raise
        report(str(error))
        with open(output_path, "a") as output:
            print("invalid=true", file=output)
