import io
import os
import unittest
from pathlib import Path
from subprocess import check_output
from tempfile import TemporaryDirectory
from unittest.mock import patch

from ghcr import Manifest, Registry
from image_tags import can_advance, find_release
from release_container import release
from release_policy import (
    ReleasePlan,
    classify,
    merged_pull_request,
    release_plan,
    shipped_change,
    stable_tags,
)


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

    def decide(self, candidate, labels, versions=("v1.2.3",)):
        def pr(sha, branch):
            return {
                "number": sha,
                "labels": labels.get(sha, []),
                "title": "fix: app",
                "author": "owner",
            }

        with (
            patch("release_policy.git", self.git),
            patch(
                "release_policy.is_ancestor",
                side_effect=lambda base, rev: self.git("merge-base", base, rev) == base,
            ),
            patch("release_policy.merged_pull_request", side_effect=pr),
        ):
            return release_plan(candidate, versions, ["app"], "main")

    def test_docs_do_not_release_and_a_patch_must_be_explicit(self):
        docs = self.commit("README.md", "docs")
        self.assertIsNone(self.decide(docs, {}))
        app = self.commit("app", "fix")
        with self.assertRaisesRegex(ValueError, "exactly one"):
            self.decide(app, {})
        plan = self.decide(app, {docs: ["release:major"], app: ["release:patch"]})
        assert plan is not None
        self.assertEqual(plan.version, "v1.2.4")

    def test_highest_level_wins_after_every_shipped_pr_is_classified(self):
        app = self.commit("app", "feature")
        later = self.commit("app", "breaking feature")
        with self.assertRaisesRegex(ValueError, "exactly one"):
            self.decide(later, {later: ["release:major"]})
        plan = self.decide(later, {app: ["release:minor"], later: ["release:major"]})
        assert plan is not None
        self.assertEqual(plan.version, "v2.0.0")

    def test_stable_baseline_is_required_and_an_existing_tag_resumes(self):
        app = self.commit("app", "feature")
        with self.assertRaisesRegex(ValueError, "No stable release baseline"):
            self.decide(app, {}, versions=())
        self.git("tag", "v1.3.0")
        self.assertEqual(self.decide(app, {}), ReleasePlan("v1.3.0"))

    def test_reverting_all_pending_shipped_changes_needs_no_release(self):
        self.commit("app", "revert me")
        reverted = self.commit("app", "original")
        self.assertIsNone(self.decide(reverted, {}))

    def test_python_dev_extra_updates_do_not_change_shipped_inputs(self):
        project = '[project]\ndependencies = ["pypdf==6"]\n[project.optional-dependencies]\ndev = ["ruff==0.17.5"]\n'
        before = self.commit("pyproject.toml", project)
        dev = self.commit("pyproject.toml", project.replace("0.17.5", "0.17.6"))
        runtime = self.commit("pyproject.toml", project.replace("pypdf==6", "pypdf==7"))
        with patch("release_policy.git", self.git):
            self.assertFalse(shipped_change(before, dev, ["pyproject.toml"]))
            self.assertTrue(shipped_change(dev, runtime, ["pyproject.toml"]))
            self.assertTrue(
                shipped_change(
                    self.git("rev-parse", f"{before}^1"), before, ["pyproject.toml"]
                )
            )

    def test_higher_version_on_side_branch_is_not_a_release_baseline(self):
        self.git("checkout", "-q", "--detach")
        self.commit("app", "side branch")
        self.git("tag", "v9.0.0")
        with patch("release_policy.git", self.git):
            self.assertEqual(stable_tags("--merged", "@{-1}"), ["v1.2.3"])


class ClassificationTests(unittest.TestCase):
    def pr(self, labels, *, title="fix: a thing", author="owner"):
        return {"number": 123, "title": title, "labels": labels, "author": author}

    def test_shipped_pr_rejects_missing_conflicting_and_review_labels(self):
        for labels in (
            [],
            ["release:patch", "release:minor"],
            ["release:review"],
            ["release:patch", "release:review"],
        ):
            with (
                self.subTest(labels=labels),
                self.assertRaisesRegex(ValueError, "exactly one"),
            ):
                classify(self.pr(labels))

    def test_unshipped_pr_allows_dependency_labels(self):
        self.assertIsNone(
            classify(self.pr(["release:patch", "release:review"]), shipped=False)
        )
        with self.assertRaisesRegex(ValueError, "no shipped inputs"):
            classify(self.pr(["release:minor"]), shipped=False)

    def test_breaking_title_requires_major(self):
        with self.assertRaisesRegex(ValueError, "needs release:major"):
            classify(self.pr(["release:patch"], title="fix(api)!: remove an option"))
        self.assertEqual(
            classify(self.pr(["release:major"], title="fix(api)!: remove an option")),
            "major",
        )

    def test_modified_renovate_pr_needs_a_maintainer_to_set_the_label(self):
        pr = self.pr(["release:patch"], author="renovate[bot]")
        with patch("release_policy.github", return_value="renovate[bot]"):
            self.assertEqual(classify(pr), "patch")
        with (
            patch("release_policy.github", side_effect=["renovate[bot]\nowner", "Bot"]),
            self.assertRaisesRegex(ValueError, "maintainer"),
        ):
            classify(pr)
        with patch(
            "release_policy.github", side_effect=["renovate[bot]\nowner", "Bot\nUser"]
        ):
            self.assertEqual(classify(pr), "patch")

    def test_main_rejects_a_commit_without_an_exact_merged_pr(self):
        with (
            patch("release_policy.github", return_value="") as request,
            self.assertRaisesRegex(ValueError, "exactly one PR"),
        ):
            merged_pull_request("abc123", "main")
        self.assertIn('.merge_commit_sha == "abc123"', request.call_args.args[1])
        self.assertIn('.base.ref == "main"', request.call_args.args[1])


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
