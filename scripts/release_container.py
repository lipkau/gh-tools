"""Tag a checked commit and release the image already built by its CI run."""

import os
import re
import subprocess

from github_api import github
from image_tags import find_release, login
from release_policy import (
    git,
    is_ancestor,
    parse_paths,
    parse_version_file,
    release_plan,
    report,
    shipped_change,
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
        if newest == version:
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


def release(repo, registry, digest, paths, version_file=""):
    git("fetch", "--tags", "origin")
    revision = git("rev-parse", "HEAD")
    branch = os.environ["DEFAULT_BRANCH"]
    default_branch = f"origin/{branch}"
    if not is_ancestor(revision, default_branch):
        raise ValueError(f"{revision} is not on the default branch")

    versions = stable_tags("--merged", default_branch)
    plan = release_plan(revision, versions, paths, branch, version_file)
    if plan is None:
        print("No changes to release.")
        return

    version = plan.version
    # A newer run plans its release from the last tag. Tagging this commit now would change the
    # version that run has already built into its image, and the newer release covers this one.
    if version not in versions and shipped_change(
        revision, default_branch, paths, version_file
    ):
        report(
            f"{branch} has newer shipped changes. Their run releases this commit too."
        )
        return
    image, missing = find_release(registry, version, revision)
    if image is None:
        image = registry.manifest(digest)
        if image is None or registry.revision(image) != revision:
            raise ValueError(
                f"Image {digest} is missing or does not identify commit {revision}"
            )
    # The image job got its version from the release check. A tag or a PR label set since then
    # can change the version this commit releases.
    built = registry.version(image)
    if built is not None and built != version:
        raise ValueError(
            f"Image {image.digest} was built as {built}, but this commit releases {version}. "
            "Rerun all jobs of this run to rebuild the image."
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
    digest = os.environ["DIGEST"]
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", digest):
        raise ValueError("DIGEST must be an image digest")
    release(
        os.environ["GITHUB_REPOSITORY"],
        login(os.environ["IMAGE"], write=True),
        digest,
        parse_paths(os.environ["RELEASE_PATHS"]),
        parse_version_file(os.environ.get("RELEASE_VERSION_FILE", "")),
    )


if __name__ == "__main__":
    main()
