import os
import unittest
from contextlib import chdir
from pathlib import Path
from subprocess import check_output
from tempfile import TemporaryDirectory
from unittest.mock import patch

from ghcr import Manifest
from release_container import release
from release_policy import ReleasePlan, check
from test_image_tags import RegistryStub


class ReleaseRetryTests(unittest.TestCase):
    def test_recovery_after_a_newer_release_does_not_move_its_aliases(self):
        revision = "a" * 40
        candidate = Manifest(revision.encode(), "type")
        newer = Manifest(b"b" * 40, "type")
        registry = RegistryStub({candidate.digest: candidate})
        tag_names = []

        def git(*args):
            if args[0] == "tag" and args[1] == "--list":
                return (
                    "v1.1.0\nv1.0.0"
                    if args[-2] == "--merged" and "v1.1.0" in tag_names
                    else ("v1.0.0" if "v1.0.0" in tag_names else "")
                )
            if args[0] == "rev-parse":
                return revision
            if args[0] == "push":
                tag_names.append(args[2].removeprefix("refs/tags/"))
            return ""

        def fail_second_tag(image, tag):
            if tag == "1.0.0":
                raise RuntimeError("interrupted upload")
            registry.tags[tag] = image

        with TemporaryDirectory() as work:
            output = Path(work) / "output"
            with (
                patch.dict(
                    os.environ, {"DEFAULT_BRANCH": "main", "GITHUB_OUTPUT": str(output)}
                ),
                patch("release_container.git", side_effect=git),
                patch("release_policy.git", side_effect=git),
                patch("release_container.is_ancestor", return_value=True),
                patch("release_container.github", return_value=""),
                patch(
                    "release_container.release_plan", return_value=ReleasePlan("v1.0.0")
                ),
                patch("release_container.subprocess.run") as publish_notes,
            ):
                with (
                    patch.object(registry, "tag", side_effect=fail_second_tag),
                    self.assertRaisesRegex(RuntimeError, "interrupted upload"),
                ):
                    release("lipkau/app", registry, candidate.digest, ["Dockerfile"])
                publish_notes.assert_not_called()
                self.assertEqual(tag_names, ["v1.0.0"])

                tag_names.insert(0, "v1.1.0")
                registry.tags["1"] = newer
                release("lipkau/app", registry, candidate.digest, ["Dockerfile"])
                self.assertEqual(tag_names, ["v1.1.0", "v1.0.0"])
                self.assertEqual(registry.tags["1.0.0"], candidate)
                self.assertEqual(registry.tags["1.0"], candidate)
                self.assertEqual(registry.tags["1"], newer)
                self.assertIn("--latest=false", publish_notes.call_args.args[0])
                self.assertIn(f"digest={candidate.digest}", output.read_text())

    def test_image_built_for_another_version_is_not_released(self):
        revision = "a" * 40
        candidate = Manifest(revision.encode(), "type")
        registry = RegistryStub(
            {candidate.digest: candidate}, versions={candidate.digest: "v1.0.0"}
        )
        with (
            patch.dict(
                os.environ, {"DEFAULT_BRANCH": "main", "GITHUB_OUTPUT": os.devnull}
            ),
            patch("release_container.git", return_value=revision) as git,
            patch("release_container.github", return_value=""),
            patch("release_container.subprocess.run") as publish_notes,
            patch("release_container.is_ancestor", return_value=True),
            patch("release_container.stable_tags", return_value=["v1.0.0"]),
            patch("release_container.shipped_change", return_value=False),
            patch("release_container.release_plan", return_value=ReleasePlan("v1.0.1")),
            self.assertRaisesRegex(
                ValueError, "built as v1.0.0, but this commit releases v1.0.1"
            ),
        ):
            release("lipkau/app", registry, candidate.digest, ["Dockerfile"])
        self.assertNotIn("tag", [call.args[0] for call in git.call_args_list])
        self.assertEqual(registry.tags, {candidate.digest: candidate})
        publish_notes.assert_not_called()


class CloseMergeTests(unittest.TestCase):
    """Default-branch runs whose commits merged before the first of them released."""

    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        origin = f"{work.name}/origin"
        check_output(["git", "init", "--quiet", "--bare", origin])
        check_output(["git", "clone", "--quiet", origin, f"{work.name}/project"])
        self.enterContext(chdir(f"{work.name}/project"))
        self.git("config", "user.name", "test")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "tag.gpgSign", "false")
        self.git("config", "commit.gpgSign", "false")
        self.git("checkout", "--quiet", "-b", "main")
        self.levels = {}
        self.merge("app", "original")
        self.git("tag", "v1.0.0")
        self.git("push", "--quiet", "--tags", "origin")
        self.registry = RegistryStub({})

        self.enterContext(
            patch.dict(
                os.environ, {"DEFAULT_BRANCH": "main", "GITHUB_OUTPUT": os.devnull}
            )
        )
        self.enterContext(
            patch(
                "release_policy.merged_pull_request",
                side_effect=lambda sha, _: {
                    "number": sha,
                    "labels": [f"release:{self.levels[sha]}"],
                    "title": "fix: app",
                    "author": "owner",
                },
            )
        )
        self.enterContext(patch("release_container.report"))
        self.enterContext(patch("release_policy.report"))
        self.published = self.enterContext(patch("release_container.publish_release"))

    def git(self, *args):
        return check_output(["git", *args], text=True).strip()

    def merge(self, path, text, level="patch"):
        Path(path).write_text(text)
        self.git("add", path)
        self.git("commit", "--quiet", "-m", text)
        self.git("push", "--quiet", "origin", "main")
        sha = self.git("rev-parse", "HEAD")
        self.levels[sha] = level
        return sha

    def build(self, sha):
        """Check the commit and publish its image, as the jobs before the release do."""
        self.git("checkout", "--quiet", sha)
        version = check(["app"], "main", None, "main")
        image = Manifest(sha.encode(), "type")
        self.registry.tags[image.digest] = image
        self.registry.versions[image.digest] = version
        self.git("checkout", "--quiet", "main")
        return image

    def release(self, sha, image):
        self.git("checkout", "--quiet", sha)
        release("lipkau/app", self.registry, image.digest, ["app"])
        self.git("checkout", "--quiet", "main")

    def released(self):
        return [call.args[1] for call in self.published.call_args_list]

    def test_the_newest_shipped_change_releases_for_the_older_ones(self):
        older = self.merge("app", "feature", "minor")
        older_image = self.build(older)
        newer = self.merge("app", "fix")
        newer_image = self.build(newer)

        self.release(older, older_image)
        self.assertEqual(self.released(), [])
        self.release(newer, newer_image)
        self.assertEqual(self.released(), ["v1.1.0"])
        self.assertEqual(self.git("rev-parse", "v1.1.0^{commit}"), newer)
        self.assertEqual(self.registry.tags["1.1.0"], newer_image)

    def test_a_newer_change_that_ships_nothing_leaves_the_release_alone(self):
        app = self.merge("app", "fix")
        image = self.build(app)
        self.merge("README.md", "docs")
        self.release(app, image)
        self.assertEqual(self.git("rev-parse", "v1.0.1^{commit}"), app)

    def test_a_tagged_release_is_finished_after_newer_changes(self):
        app = self.merge("app", "fix")
        image = self.build(app)
        self.git("tag", "v1.0.1")
        self.merge("app", "another fix")
        self.release(app, image)
        self.assertEqual(self.released(), ["v1.0.1"])
        self.assertEqual(self.registry.tags["1.0.1"], image)
