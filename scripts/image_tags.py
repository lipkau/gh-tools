"""Guard moving aliases and reuse exact release tags on retries."""

import argparse
import os
import re
import subprocess
from urllib.parse import quote

from ghcr import Registry

STABLE_VERSION = re.compile(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
RELEASE_VERSION = re.compile(STABLE_VERSION.pattern + r"(-[0-9A-Za-z.-]+)?")
COMMIT = re.compile(r"[a-f0-9]{40}")


def release_tags(version):
    if not RELEASE_VERSION.fullmatch(version):
        raise ValueError(f"Expected a vX.Y.Z release tag, got {version}")
    return version, version[1:]


def find_release(registry, version, revision):
    """Return the published manifest, if any, and its missing exact tags."""
    tags = release_tags(version)
    images = [registry.manifest(tag) for tag in tags]
    published = next((image for image in images if image is not None), None)
    if published is not None and (
        registry.revision(published) != revision
        or any(
            image is not None and image.digest != published.digest for image in images
        )
    ):
        raise ValueError(
            f"Release {version} conflicts with an existing image. Cut a new version."
        )
    return published, [
        tag for tag, image in zip(tags, images, strict=True) if image is None
    ]


def github(path, query, *, paginate=False):
    command = [
        "gh",
        "api",
        f"repos/{os.environ['GITHUB_REPOSITORY']}/{path}",
        "--jq",
        query,
    ]
    if paginate:
        command.append("--paginate")
    return subprocess.check_output(command, text=True).strip()


def can_advance(registry, aliases, candidate):
    revisions = set()
    for alias in aliases:
        image = registry.manifest(alias)
        if image is None:
            continue
        revision = registry.revision(image)
        if not revision:
            return False
        if not COMMIT.fullmatch(revision):
            raise ValueError(f"{alias} has an invalid image revision: {revision}")
        revisions.add(revision)

    return bool(revisions) and all(
        github(f"compare/{revision}...{candidate}?per_page=1", ".status")
        in ("identical", "ahead")
        for revision in revisions
    )


def login(image, *, write=False):
    return Registry.login(
        image, os.environ["GITHUB_ACTOR"], os.environ["REGISTRY_TOKEN"], write=write
    )


def check_aliases(args):
    head = github(f"git/ref/heads/{quote(args.branch, safe='')}", ".object.sha")
    allowed = head == args.revision or can_advance(
        login(args.image), args.aliases, args.revision
    )
    print(str(allowed).lower())


def repair_release(args):
    registry = login(args.image, write=True)
    image, missing = find_release(registry, args.version, args.revision)
    if image is not None:
        for tag in missing:
            registry.tag(image, tag)
        print(image.digest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    advance = commands.add_parser("advance")
    advance.add_argument("image")
    advance.add_argument("revision")
    advance.add_argument("branch")
    advance.add_argument("aliases", nargs="+")
    advance.set_defaults(run=check_aliases)

    repair = commands.add_parser("repair")
    repair.add_argument("image")
    repair.add_argument("revision")
    repair.add_argument("version")
    repair.set_defaults(run=repair_release)

    args = parser.parse_args()
    args.run(args)


if __name__ == "__main__":
    main()
