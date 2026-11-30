"""Tag a checked commit and release the image already built by its CI run."""

import argparse
import os
import re
import subprocess

from image_tags import find_release, github, login
from release_policy import (
    git,
    is_ancestor,
    parse_paths,
    release_plan,
    report,
    stable_tags,
)


def reserve_version(version, revision, notes):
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
        "-m",
        notes,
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
    branch = os.environ["DEFAULT_BRANCH"]
    default_branch = f"origin/{branch}"
    if not is_ancestor(revision, default_branch):
        raise ValueError(f"{revision} is not on the default branch")

    versions = stable_tags("--merged", default_branch)
    plan = release_plan(revision, versions, paths, branch)
    if plan is None:
        print("No changes to release.")
        return

    version = plan.version
    image, missing = find_release(registry, version, revision)
    if image is None:
        image = registry.manifest(digest)
        if image is None or registry.revision(image) != revision:
            raise ValueError(
                f"Image {digest} is missing or does not identify commit {revision}"
            )

    if version not in versions:
        reserve_version(version, revision, plan.notes)
        versions.insert(0, version)
    for tag in (*missing, *series_aliases(version, versions)):
        registry.tag(image, tag)
    publish_release(repo, version, newest=version == versions[0])
    report(f"Release {version}\n\n{plan.notes}")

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
    paths = parse_paths(args.paths)
    release(
        os.environ["GITHUB_REPOSITORY"],
        login(args.image, write=True),
        args.digest,
        paths,
    )


if __name__ == "__main__":
    main()
