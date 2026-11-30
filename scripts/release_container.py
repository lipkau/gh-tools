"""Tag a checked commit and release the image already built by its CI run."""

import argparse
import os
import re
import subprocess

from image_tags import STABLE_VERSION, find_release, github, login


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


def next_version(previous, revision, paths, labels):
    if previous is None:
        return "v1.0.0"

    base = git("rev-parse", f"{previous}^{{commit}}")
    if not is_ancestor(base, revision) or not git(
        "diff", "--name-only", base, revision, "--", *paths
    ):
        return None

    major, minor, patch = (int(part) for part in previous[1:].split("."))
    commits = git("rev-list", "--first-parent", f"{base}..{revision}").splitlines()
    change_labels = {label for sha in commits for label in labels(sha)}
    if "release:major" in change_labels:
        return f"v{major + 1}.0.0"
    if "release:minor" in change_labels:
        return f"v{major}.{minor + 1}.0"
    return f"v{major}.{minor}.{patch + 1}"


def pr_labels(sha):
    return github(
        f"commits/{sha}/pulls",
        ".[] | select(.merged_at != null) | .labels[].name",
        paginate=True,
    ).splitlines()


def release_version(revision, versions, paths):
    # A Git tag reserves its version even if publication failed and newer releases followed.
    existing = stable_tags("--points-at", revision)
    if existing:
        return existing[0]
    return next_version(next(iter(versions), None), revision, paths, pr_labels)


def reserve_version(version, revision):
    git(
        "-c",
        "user.name=github-actions[bot]",
        "-c",
        "user.email=41898282+github-actions[bot]@users.noreply.github.com",
        "tag",
        "-a",
        version,
        revision,
        "-m",
        version,
    )
    git("push", "origin", f"refs/tags/{version}")


def series_aliases(version, versions):
    major, minor, _ = version[1:].split(".")
    for alias in (f"{major}.{minor}", major):
        newest = next((tag for tag in versions if tag.startswith(f"v{alias}.")), None)
        if newest in (None, version):
            yield alias


def publish_release(repo, version, newest):
    published = github(
        "releases", ".[] | select(.draft == false) | .tag_name", paginate=True
    )
    if version not in published.splitlines():
        command = [
            "gh",
            "release",
            "create",
            version,
            "--repo",
            repo,
            "--verify-tag",
            "--generate-notes",
        ]
        if not newest:
            command.append("--latest=false")
        subprocess.run(command, check=True)


def release(repo, registry, digest, paths):
    git("fetch", "--tags", "origin")
    revision = git("rev-parse", "HEAD")
    default_branch = f"origin/{os.environ['DEFAULT_BRANCH']}"
    if not is_ancestor(revision, default_branch):
        raise ValueError(f"{revision} is not on the default branch")

    versions = stable_tags("--merged", default_branch)
    version = release_version(revision, versions, paths)
    if version is None:
        print("No changes to release.")
        return

    image, missing = find_release(registry, version, revision)
    if image is None:
        image = registry.manifest(digest)
        if image is None or registry.revision(image) != revision:
            raise ValueError(
                f"Image {digest} is missing or does not identify commit {revision}"
            )

    if version not in versions:
        reserve_version(version, revision)
        versions.insert(0, version)
    for tag in (*missing, *series_aliases(version, versions)):
        registry.tag(image, tag)
    publish_release(repo, version, newest=version == versions[0])

    with open(os.environ["GITHUB_OUTPUT"], "a") as output:
        print(f"version={version}", f"digest={image.digest}", sep="\n", file=output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--digest", required=True)
    parser.add_argument(
        "--paths", required=True, help="Newline-delimited Git pathspecs"
    )
    args = parser.parse_args()
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", args.digest):
        parser.error("--digest must be an image digest")
    paths = args.paths.splitlines()
    if not paths or any(not path.strip() for path in paths):
        parser.error("--paths must list the files that affect the published image")
    release(
        os.environ["GITHUB_REPOSITORY"],
        login(args.image, write=True),
        args.digest,
        paths,
    )


if __name__ == "__main__":
    main()
