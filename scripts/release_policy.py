"""Require an explicit compatibility decision for every shipped change."""

import json
import os
import re
import subprocess
import tomllib
from dataclasses import dataclass
from pathlib import Path
from time import sleep

from github_api import github
from image_tags import STABLE_VERSION

LEVELS = ("patch", "minor", "major")
RENOVATE = "renovate[bot]"
BREAKING_TITLE = re.compile(r"^[A-Za-z][\w-]*(?:\([^)]+\))?!:")
VERSION_LINE = re.compile(r"^version:.*$", re.MULTILINE)
PR_FIELDS = "{number, title, labels: [.labels[].name], author: .user.login}"
COMMIT_FIELDS = (
    "{author: .author.login, verified: .commit.verification.verified, "
    "parents: (.parents | length)}"
)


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


def validate_paths(base, revision, paths):
    empty = git("hash-object", "-t", "tree", os.devnull)
    for path in paths:
        if path.startswith((":!", ":^")) or re.match(r"^:\([^)]*\bexclude\b", path):
            continue
        if not any(
            git("diff", "--name-only", empty, sha, "--", path)
            for sha in (base, revision)
        ):
            raise ValueError(
                f"Shipped path {path!r} matches no files in either revision."
            )


def normalize_group(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def shipped_dependency_groups(groups):
    by_name = {
        normalize_group(name): requirements for name, requirements in groups.items()
    }
    pending = set(by_name) - {"dev", "test", "lint", "typing", "docs"}
    shipped = set()
    while pending:
        name = pending.pop()
        shipped.add(name)
        includes = {
            normalize_group(item["include-group"])
            for item in by_name[name]
            if isinstance(item, dict) and "include-group" in item
        }
        pending.update((includes & by_name.keys()) - shipped)
    return {
        name: requirements
        for name, requirements in groups.items()
        if normalize_group(name) in shipped
    }


def shipped_project(revision, path):
    config = tomllib.loads(git("show", f"{revision}:{path}"))
    if groups := shipped_dependency_groups(config.get("dependency-groups", {})):
        config["dependency-groups"] = groups
    else:
        config.pop("dependency-groups", None)
    tools = config.get("tool", {})
    for tool in ("ruff", "pyright", "pytest", "coverage", "mypy", "black", "isort"):
        tools.pop(tool, None)
    if not tools:
        config.pop("tool", None)

    project = config.get("project", {})
    extras = project.get("optional-dependencies", {})
    extras.pop("dev", None)
    if not extras:
        project.pop("optional-dependencies", None)
    return config


def without_version(revision, path):
    return VERSION_LINE.sub("", git("show", f"{revision}:{path}"))


def shipped_change(base, revision, paths, version_file=""):
    diff = ("diff", "--name-only", "--no-renames")
    changed = git(*diff, "-z", base, revision, "--", *paths).split("\0")
    for path in filter(None, changed):
        if path == version_file:
            shipped_content = without_version
        elif path.rsplit("/", 1)[-1] == "pyproject.toml":
            shipped_content = shipped_project
        else:
            return True
        if git(*diff, "--diff-filter=AD", base, revision, "--", path):
            return True
        if shipped_content(base, path) != shipped_content(revision, path):
            return True
    return False


def release_labels(pr):
    return [label for label in pr["labels"] if label.startswith("release:")]


def classify(pr, base, *, shipped=True):
    """The release level of a PR; base is the default branch without the PR's changes."""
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
        verify_renovate_label(number, label, base)
    return level


def only_merges_base(sha, base):
    """Whether sha is exactly what Git makes of merging base in, with nothing changed by hand."""
    parents = git("rev-parse", f"{sha}^@").splitlines()
    if len(parents) != 2 or not is_ancestor(parents[1], base):
        return False
    merge = subprocess.run(
        ["git", "merge-tree", "--write-tree", *parents],
        stdout=subprocess.PIPE,
        text=True,
        check=False,
    )
    return merge.returncode == 0 and merge.stdout.strip() == git(
        "rev-parse", f"{sha}^{{tree}}"
    )


def only_renovate_changes(number, base):
    commits = [
        json.loads(line)
        for line in github(
            f"pulls/{number}/commits",
            ".[] | {sha, author: .author.login, parents: (.parents | length)}",
            paginate=True,
        ).splitlines()
    ]
    others = [commit for commit in commits if commit["author"] != RENOVATE]
    if not commits or any(commit["parents"] != 2 for commit in others):
        return False
    if others:
        # A squash merge leaves the PR's commits out of the default branch. The release check's
        # checkout keeps no credentials, so a private repository needs gh's.
        git(
            "-c",
            "credential.helper=!gh auth git-credential",
            "fetch",
            "--quiet",
            "origin",
            f"refs/pull/{number}/head",
        )
    return all(only_merges_base(commit["sha"], base) for commit in others)


def verify_renovate_label(number, label, base):
    if only_renovate_changes(number, base):
        return

    actors = github(
        f"issues/{number}/events",
        f'.[] | select(.event == "labeled" and .label.name == {json.dumps(label)}) | .actor.type',
        paginate=True,
    ).splitlines()
    if not actors or actors[-1] != "User":
        raise ClassificationError(
            f"PR #{number} has changes from someone other than Renovate. "
            f"Review its compatibility, then have a maintainer remove {label} and add it again."
        )


def pull_request(number, *, wait_for_label):
    pr = json.loads(github(f"pulls/{number}", PR_FIELDS))
    if wait_for_label and pr["author"] == RENOVATE:
        for _ in range(6):
            if release_labels(pr):
                break
            sleep(5)
            pr = json.loads(github(f"pulls/{number}", PR_FIELDS))
    return pr


def merged_pull_request(sha, branch):
    query = (
        f".[] | select(.merged_at != null and .merge_commit_sha == {json.dumps(sha)} "
        f"and .base.ref == {json.dumps(branch)}) | {PR_FIELDS}"
    )
    matches = github(f"commits/{sha}/pulls", query, paginate=True).splitlines()
    if len(matches) > 1:
        raise ValueError(
            f"Shipped commit {sha} matches several PRs merged into {branch}."
        )
    return json.loads(matches[0]) if matches else None


def renovate_commit(sha, branch):
    """The release level of a commit Renovate's branch automerge pushed without a PR.

    Renovate signs its commits through GitHub's API, so a verified commit authored by
    renovate[bot] is Renovate's own, just like a PR that has only Renovate's commits. Its
    `Release:` trailer comes from the container-release preset, as the label would on a PR.
    """
    commit = json.loads(github(f"commits/{sha}", COMMIT_FIELDS))
    if commit != {"author": RENOVATE, "verified": True, "parents": 1}:
        raise ValueError(
            f"Shipped commit {sha} must match exactly one PR merged into {branch}, "
            "or be a verified Renovate commit. For a direct push or unmatched merge, "
            "review the unpublished changes, approve an explicit version tag on the "
            "current default branch, then rerun main CI."
        )
    levels = git(
        "log", "-1", "--format=%(trailers:key=Release,valueonly,separator=%x2C)", sha
    )
    if levels not in LEVELS:
        raise ClassificationError(
            f"Renovate commit {sha} needs exactly one `Release: patch`, `Release: minor` "
            f"or `Release: major` trailer. Found: {levels or 'none'}. Add a Renovate rule "
            "that sets commitBody, or merge the update through a labeled PR."
        )
    if BREAKING_TITLE.match(git("log", "-1", "--format=%s", sha)) and levels != "major":
        raise ClassificationError(
            f"Renovate commit {sha} has a breaking-change title and needs `Release: major`."
        )
    return levels


def merged_change(sha, branch):
    """(what merged sha, its release level): the PR, or else Renovate's own commit."""
    if pr := merged_pull_request(sha, branch):
        return f"PR #{pr['number']}", classify(pr, f"{sha}^1")
    return f"Commit {sha[:12]}", renovate_commit(sha, branch)


@dataclass(frozen=True)
class ReleasePlan:
    version: str
    decisions: tuple[tuple[str, str], ...] = ()

    @property
    def notes(self):
        return "\n".join(f"{change}: {level}" for change, level in self.decisions)


def release_plan(revision, versions, paths, branch, version_file=""):
    existing = stable_tags("--points-at", revision)
    if existing:
        return ReleasePlan(existing[0])
    if not versions:
        raise ValueError(
            "No stable release baseline. Review the initial version and tag the approved commit."
        )

    previous = versions[0]
    base = git("rev-parse", f"{previous}^{{commit}}")
    if not is_ancestor(base, revision):
        return None
    validate_paths(base, revision, paths)
    if not shipped_change(base, revision, paths, version_file):
        return None

    decisions = {}
    commits = git(
        "rev-list", "--reverse", "--first-parent", f"{base}..{revision}"
    ).splitlines()
    for sha in commits:
        if shipped_change(f"{sha}^1", sha, paths, version_file):
            change, level = merged_change(sha, branch)
            decisions[change] = level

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


def check(paths, branch, number, ref=None, version_file=""):
    """Check the release classification; on the default branch, return the image's version.

    That is the release this commit will get, or else the newest release in its history when
    nothing shipped has changed since. It is empty for a shipped change that was never released.
    """
    revision = git("rev-parse", "HEAD")
    if number or (ref and ref != branch):
        base = f"{revision}^1"
        validate_paths(base, revision, paths)
        shipped = shipped_change(base, revision, paths, version_file)
        if number:
            if level := classify(
                pull_request(number, wait_for_label=shipped), base, shipped=shipped
            ):
                report(f"PR #{number}: {level}")
        elif shipped:
            # A Renovate branch that automerge will push to the default branch without a PR.
            report(f"Commit {revision[:12]}: {renovate_commit(revision, branch)}")
        return

    default = f"origin/{branch}"
    if not is_ancestor(revision, default):
        raise ValueError(f"{revision} is not on {branch}")
    versions = stable_tags("--merged", default)
    if plan := release_plan(revision, versions, paths, branch, version_file):
        report(f"Release {plan.version}\n\n{plan.notes}")
        return plan.version
    released = stable_tags("--merged", revision)
    if released and not shipped_change(released[0], revision, paths, version_file):
        return released[0]
    return ""


def parse_paths(value):
    paths = value.splitlines()
    if not paths or any(not path.strip() for path in paths):
        raise ValueError("List the paths that affect the shipped image.")
    return paths


def parse_version_file(path):
    """The checked-out file whose `version:` line is written after a release, if any."""
    if path and not VERSION_LINE.search(Path(path).read_text()):
        raise ValueError(f"{path} has no top-level `version:` line.")
    return path


def main():
    number = os.environ.get("PR_NUMBER")
    output_path = os.environ.get("GITHUB_OUTPUT")
    try:
        version = check(
            parse_paths(os.environ["RELEASE_PATHS"]),
            os.environ["DEFAULT_BRANCH"],
            number,
            os.environ.get("REF_NAME"),
            parse_version_file(os.environ.get("RELEASE_VERSION_FILE", "")),
        )
    except ClassificationError as error:
        if not output_path:
            raise
        report(str(error))
        # Shown on the run's page, and read from the log by release_feedback.py.
        print(f"::error title=Release check::{str(error).replace('%', '%25')}")
        with open(output_path, "a") as output:
            print("invalid=true", file=output)
        return
    if version and output_path:
        with open(output_path, "a") as output:
            print(f"version={version}", file=output)


if __name__ == "__main__":
    main()
