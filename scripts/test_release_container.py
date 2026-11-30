import io
import os
import unittest
from pathlib import Path
from subprocess import check_output
from tempfile import TemporaryDirectory
from unittest.mock import patch

from ghcr import Manifest, Registry
from image_tags import can_advance, find_release
from release_container import next_version, release, release_version, stable_tags


class RegistryStub:
    def __init__(self, tags):
        self.tags = tags

    def manifest(self, tag):
        return self.tags.get(tag)

    def revision(self, manifest):
        return manifest.body.decode() or None

    def tag(self, manifest, tag):
        self.tags[tag] = manifest


class ImageTagTests(unittest.TestCase):
    def test_exact_release_alias_can_be_repaired_without_rebuilding(self):
        image = Manifest(b"revision", "application/vnd.oci.image.index.v1+json")
        registry = RegistryStub({"v1.2.3": image})
        published, missing = find_release(registry, "v1.2.3", "revision")
        self.assertIs(published, image)
        self.assertEqual(missing, ["1.2.3"])
        self.assertNotIn("1.2.3", registry.tags)

    def test_conflicting_release_is_never_overwritten(self):
        image = Manifest(b"revision", "type")
        other = Manifest(b"other", "type")
        tags = {"v1.2.3": image, "1.2.3": other}
        registry = RegistryStub(tags.copy())
        with self.assertRaisesRegex(ValueError, "conflicts"):
            find_release(registry, "v1.2.3", "revision")
        self.assertEqual(registry.tags, tags)

    def test_previous_success_can_advance_but_cannot_replace_newer_image(self):
        sha = "a" * 40
        newer = "b" * 40
        older = "c" * 40
        registry = RegistryStub(
            {
                "main": Manifest(older.encode(), "type"),
                "latest": Manifest(newer.encode(), "type"),
            }
        )
        revisions = {
            f"compare/{older}...{sha}?per_page=1": "ahead",
            f"compare/{newer}...{sha}?per_page=1": "behind",
        }
        with patch("image_tags.github", side_effect=lambda path, _: revisions[path]):
            self.assertFalse(can_advance(registry, ["main", "latest"], sha))
            del registry.tags["latest"]
            self.assertTrue(can_advance(registry, ["main", "latest"], sha))

    def test_stale_commit_cannot_overwrite_an_unlabeled_legacy_alias(self):
        ancestor = "a" * 40
        registry = RegistryStub(
            {
                "main": Manifest(ancestor.encode(), "type"),
                "latest": Manifest(b"", "type"),
            }
        )
        with patch("image_tags.github", return_value="ahead"):
            self.assertFalse(can_advance(registry, ["main", "latest"], "b" * 40))

    def test_registry_supports_null_annotations_and_config_labels(self):
        registry = Registry("https://ghcr.io/v2/lipkau/app", "test-token")
        manifest = Manifest(
            b'{"annotations": null, "config": {"digest": "sha256:example"}}', "type"
        )
        with patch.object(
            registry,
            "_request",
            return_value=io.BytesIO(b'{"config": {"Labels": null}}'),
        ):
            self.assertIsNone(registry.revision(manifest))


class VersionTests(unittest.TestCase):
    def setUp(self):
        repo = TemporaryDirectory()
        self.addCleanup(repo.cleanup)
        self.repo = Path(repo.name)

        def git(*args):
            return check_output(["git", "-C", repo.name, *args], text=True).strip()

        self.git = git
        git("init", "--quiet")
        git("config", "user.name", "test")
        git("config", "user.email", "test@example.com")
        git("config", "tag.gpgSign", "false")
        git("config", "commit.gpgSign", "false")
        self.commit("app", "original")
        git("tag", "v1.2.3")

    def commit(self, path, text):
        (self.repo / path).write_text(text)
        self.git("add", path)
        self.git("commit", "--quiet", "-m", text)
        return self.git("rev-parse", "HEAD")

    def decide(self, base, candidate, labels=lambda _: set()):
        with (
            patch("release_container.git", self.git),
            patch(
                "release_container.is_ancestor",
                side_effect=lambda base, rev: self.git("merge-base", base, rev) == base,
            ),
        ):
            return next_version(base, candidate, ["app"], labels)

    def test_docs_do_not_release_and_app_changes_default_to_patch(self):
        docs = self.commit("README.md", "docs")
        self.assertIsNone(self.decide("v1.2.3", docs))
        app = self.commit("app", "fix")
        self.assertEqual(self.decide("v1.2.3", app), "v1.2.4")

    def test_label_controls_bump_and_same_commit_resumes(self):
        app = self.commit("app", "feature")
        self.assertEqual(
            self.decide("v1.2.3", app, lambda _: {"release:minor"}), "v1.3.0"
        )
        self.assertEqual(
            self.decide("v1.2.3", app, lambda _: {"release:major"}), "v2.0.0"
        )
        self.git("tag", "v1.3.0")
        with patch("release_container.git", self.git):
            self.assertEqual(release_version(app, ["v1.3.0"], ["app"]), "v1.3.0")
        self.assertIsNone(self.decide("v1.3.0", self.git("rev-parse", "HEAD^")))

    def test_higher_version_on_side_branch_is_not_a_release_baseline(self):
        self.git("checkout", "-q", "--detach")
        self.commit("app", "side branch")
        self.git("tag", "v9.0.0")
        with patch("release_container.git", self.git):
            self.assertEqual(stable_tags("--merged", "@{-1}"), ["v1.2.3"])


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
                patch("release_container.is_ancestor", return_value=True),
                patch("release_container.github", return_value=""),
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
