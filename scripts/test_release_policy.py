import os
import unittest
from pathlib import Path
from subprocess import check_output
from tempfile import TemporaryDirectory
from unittest.mock import patch

from release_policy import (
    ReleasePlan,
    classify,
    main,
    merged_pull_request,
    release_plan,
    shipped_change,
    stable_tags,
    validate_paths,
)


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
        tools = self.commit(
            "pyproject.toml",
            project.replace("0.17.5", "0.17.6")
            + '\n[tool.ruff]\nline-length = 100\n[dependency-groups]\ntest = ["pytest"]\n',
        )
        packaging = self.commit(
            "pyproject.toml", project + '\n[tool.setuptools]\npackages = ["app"]\n'
        )
        with patch("release_policy.git", self.git):
            self.assertFalse(shipped_change(dev, tools, ["pyproject.toml"]))
            self.assertTrue(shipped_change(dev, packaging, ["pyproject.toml"]))
            self.assertFalse(shipped_change(before, dev, ["pyproject.toml"]))
            self.assertTrue(shipped_change(dev, runtime, ["pyproject.toml"]))
            self.assertTrue(
                shipped_change(
                    self.git("rev-parse", f"{before}^1"), before, ["pyproject.toml"]
                )
            )

    def test_groups_included_by_shipped_groups_count_as_shipped(self):
        project = """[dependency-groups]
production = [{include-group = "Runtime.Common"}, {include-group = "Docs"}]
runtime_common = [{include-group = "DEV"}]
dev = ["httpx==0.28.0"]
docs = ["markdown==3.8"]
test = ["pytest==9.0.0"]
"""
        before = self.commit("pyproject.toml", project)
        with patch("release_policy.git", self.git):
            for old, new, expected in (
                ("httpx==0.28.0", "httpx==0.28.1", True),
                ("markdown==3.8", "markdown==3.9", True),
                ("pytest==9.0.0", "pytest==9.0.1", False),
            ):
                with self.subTest(dependency=old):
                    after = self.commit("pyproject.toml", project.replace(old, new))
                    self.assertEqual(
                        shipped_change(before, after, ["pyproject.toml"]), expected
                    )

    def test_shipped_path_must_match_at_least_one_revision(self):
        before = self.commit("to-delete", "content")
        (self.repo / "to-delete").unlink()
        self.git("add", "to-delete")
        self.git("commit", "-qm", "delete")
        after = self.git("rev-parse", "HEAD")
        with patch("release_policy.git", self.git):
            validate_paths(before, after, ["to-delete"])
            with self.assertRaisesRegex(ValueError, "matches no files"):
                validate_paths(before, after, ["typo"])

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


class ReleaseCheckTests(unittest.TestCase):
    def test_bad_pr_sets_rejection_output(self):
        with TemporaryDirectory() as work:
            output = Path(work) / "output"
            env = {
                "PR_NUMBER": "123",
                "RELEASE_PATHS": "Dockerfile",
                "DEFAULT_BRANCH": "main",
                "GITHUB_OUTPUT": str(output),
                "GITHUB_STEP_SUMMARY": "",
            }
            pr = {"number": 123, "title": "fix: app", "labels": [], "author": "owner"}
            with (
                patch.dict(os.environ, env),
                patch("release_policy.git", return_value="revision"),
                patch("release_policy.validate_paths"),
                patch("release_policy.shipped_change", return_value=True),
                patch("release_policy.pull_request", return_value=pr),
                patch("release_policy.report") as report,
            ):
                main()
            self.assertEqual(output.read_text(), "invalid=true\n")
            self.assertIn("needs exactly one", report.call_args.args[0])
