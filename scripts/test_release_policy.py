import json
import os
import unittest
from contextlib import chdir
from pathlib import Path
from subprocess import check_output
from tempfile import TemporaryDirectory
from unittest.mock import patch

from release_policy import (
    ClassificationError,
    ReleasePlan,
    check,
    classify,
    main,
    merged_pull_request,
    parse_version_file,
    release_plan,
    renovate_commit,
    shipped_change,
    stable_tags,
    validate_paths,
)

RENOVATE_COMMIT = '{"author": "renovate[bot]", "verified": true, "parents": 1}'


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

    def commit(self, path, text, message=None):
        (self.repo / path).write_text(text)
        self.git("add", path)
        self.git("commit", "--quiet", "-m", message or text)
        return self.git("rev-parse", "HEAD")

    def decide(self, candidate, labels, versions=("v1.2.3",), without_pr=()):
        def pr(sha, branch):
            if sha in without_pr:
                return None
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
            patch("release_policy.github", return_value=RENOVATE_COMMIT),
        ):
            return release_plan(candidate, versions, ["app"], "main")

    def check(self, labels, main="HEAD"):
        """Run the default-branch check for HEAD and return the image version it reports."""
        self.git("update-ref", "refs/remotes/origin/main", self.git("rev-parse", main))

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
            patch("release_policy.report"),
        ):
            return check(["app"], "main", None, "main")

    def test_default_branch_check_reports_the_version_the_image_ships(self):
        docs = self.commit("README.md", "docs")
        self.assertEqual(self.check({}), "v1.2.3")
        app = self.commit("app", "fix")
        self.assertEqual(self.check({app: ["release:patch"]}), "v1.2.4")
        later = self.commit("app", "another fix")
        self.git("tag", "v1.2.4")
        # Reruns of older commits after a newer release:
        self.git("checkout", "--quiet", docs)
        self.assertEqual(self.check({}, main=later), "v1.2.3")
        self.git("checkout", "--quiet", app)
        self.assertEqual(self.check({}, main=later), "")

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

    def test_renovate_branch_automerge_commit_is_classified_by_its_trailer(self):
        app = self.commit("app", "feature")
        renovate = self.commit(
            "app", "update", "fix(deps): update app\n\nRelease: patch"
        )
        plan = self.decide(renovate, {app: ["release:minor"]}, without_pr={renovate})
        assert plan is not None
        self.assertEqual(plan.version, "v1.3.0")
        self.assertEqual(plan.notes, f"PR #{app}: minor\nCommit {renovate[:12]}: patch")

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

    def test_only_the_version_line_of_the_version_file_ships_nothing(self):
        manifest = 'version: "1.2.3"\nschema:\n  version: str\n'
        added = self.commit("config.yaml", manifest)
        bumped = self.commit("config.yaml", manifest.replace("1.2.3", "1.2.4"))
        nested = self.commit("config.yaml", manifest.replace("str", "int"))
        with patch("release_policy.git", self.git):
            for case, base, revision, version_file, expected in (
                ("version", added, bumped, "config.yaml", False),
                ("version, not opted in", added, bumped, "", True),
                ("nested version key", added, nested, "config.yaml", True),
                ("new file", f"{added}^1", added, "config.yaml", True),
            ):
                with self.subTest(case):
                    self.assertEqual(
                        shipped_change(base, revision, ["config.yaml"], version_file),
                        expected,
                    )

    def test_the_version_commit_after_a_release_plans_no_release(self):
        self.commit("config.yaml", "version: 1.2.3\nboot: manual\n")
        self.git("tag", "v1.2.4")
        bump = self.commit("config.yaml", "version: 1.2.4\nboot: manual\n")
        with (
            patch("release_policy.git", self.git),
            patch("release_policy.is_ancestor", return_value=True),
        ):
            self.assertIsNone(
                release_plan(bump, ["v1.2.4"], ["config.yaml"], "main", "config.yaml")
            )

    def test_version_file_needs_a_version_line(self):
        self.commit("config.yaml", "schema:\n  version: str\n")
        with self.assertRaisesRegex(ValueError, "no top-level `version:` line"):
            parse_version_file(self.repo / "config.yaml")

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
                classify(self.pr(labels), "main")

    def test_unshipped_pr_allows_dependency_labels(self):
        self.assertIsNone(
            classify(
                self.pr(["release:patch", "release:review"]), "main", shipped=False
            )
        )
        with self.assertRaisesRegex(ValueError, "no shipped inputs"):
            classify(self.pr(["release:minor"]), "main", shipped=False)

    def test_breaking_title_requires_major(self):
        with self.assertRaisesRegex(ValueError, "needs release:major"):
            classify(
                self.pr(["release:patch"], title="fix(api)!: remove an option"), "main"
            )
        self.assertEqual(
            classify(
                self.pr(["release:major"], title="fix(api)!: remove an option"), "main"
            ),
            "major",
        )

    def test_main_matches_only_a_pr_merged_as_the_commit(self):
        with patch("release_policy.github", return_value="") as request:
            self.assertIsNone(merged_pull_request("abc123", "main"))
        self.assertIn('.merge_commit_sha == "abc123"', request.call_args.args[1])
        self.assertIn('.base.ref == "main"', request.call_args.args[1])
        with (
            patch("release_policy.github", return_value="{}\n{}"),
            self.assertRaisesRegex(ValueError, "several PRs"),
        ):
            merged_pull_request("abc123", "main")

    def test_a_commit_without_a_pr_must_be_renovates_own(self):
        for commit in (
            '{"author": "owner", "verified": true, "parents": 1}',
            '{"author": "renovate[bot]", "verified": false, "parents": 1}',
            '{"author": "renovate[bot]", "verified": true, "parents": 2}',
        ):
            with (
                self.subTest(commit=commit),
                patch("release_policy.github", return_value=commit),
                self.assertRaisesRegex(ValueError, "exactly one PR"),
            ):
                renovate_commit("abc123", "main")

    def test_renovate_commit_needs_one_release_trailer(self):
        for trailers in ("", "review", "patch,minor"):
            with (
                self.subTest(trailers=trailers),
                patch("release_policy.github", return_value=RENOVATE_COMMIT),
                patch("release_policy.git", return_value=trailers),
                self.assertRaisesRegex(ValueError, "exactly one `Release: patch`"),
            ):
                renovate_commit("abc123", "main")
        with (
            patch("release_policy.github", return_value=RENOVATE_COMMIT),
            patch("release_policy.git", side_effect=["minor", "fix(deps)!: drop v1"]),
            self.assertRaisesRegex(ValueError, "needs `Release: major`"),
        ):
            renovate_commit("abc123", "main")


class RenovatePullRequestTests(unittest.TestCase):
    """Classify a merged Renovate PR from a fresh clone. A squash merge leaves its commits out."""

    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.origin = Path(work.name, "origin")
        self.clone = Path(work.name, "clone")
        self.git("init", "--quiet", "--initial-branch=main", str(self.origin), cwd=".")
        self.commit("lines", "1\n2\n3\n4\n5\n")
        self.git("checkout", "--quiet", "-b", "renovate")
        self.commits = [("renovate[bot]", self.commit("lines", "1\n2\n3\n4\nfive\n"))]
        self.git("checkout", "--quiet", "main")

    def git(self, *args, cwd=None):
        identity = ("-c", "user.name=test", "-c", "user.email=test@example.com")
        return check_output(
            ["git", *identity, "-c", "commit.gpgSign=false", *args],
            cwd=cwd or self.origin,
            text=True,
        ).strip()

    def commit(self, path, text):
        (self.origin / path).write_text(text)
        self.git("add", path)
        self.git("commit", "--quiet", "-m", path)
        return self.git("rev-parse", "HEAD")

    def merge_into_renovate(self, source, edit=None):
        self.git("checkout", "--quiet", "renovate")
        self.git("merge", "--quiet", "--no-ff", "-m", "merge", source)
        if edit:
            (self.origin / "lines").write_text(edit)
            self.git("commit", "--quiet", "--all", "--amend", "--no-edit")
        self.commits.append(("owner", self.git("rev-parse", "HEAD")))

    def classify(self, *labeled_by, merge_method="--squash"):
        self.git("update-ref", "refs/pull/7/head", "renovate")
        self.git("checkout", "--quiet", "main")
        self.git("merge", "--quiet", "--no-commit", merge_method, "renovate")
        self.git("commit", "--quiet", "-m", "merge the pull request")
        self.git("branch", "--quiet", "-D", "renovate")
        self.git("clone", "--quiet", str(self.origin), str(self.clone), cwd=".")
        commits = "\n".join(
            json.dumps(
                {
                    "sha": sha,
                    "author": author,
                    "parents": len(self.git("rev-parse", f"{sha}^@").splitlines()),
                }
            )
            for author, sha in self.commits
        )
        pr = {
            "number": 7,
            "title": "chore(deps): update app",
            "labels": ["release:patch"],
            "author": "renovate[bot]",
        }
        with (
            chdir(self.clone),
            patch(
                "release_policy.github", side_effect=[commits, "\n".join(labeled_by)]
            ),
        ):
            return classify(pr, "HEAD^1")

    def test_renovates_own_commits_keep_its_label(self):
        self.assertEqual(self.classify("Bot"), "patch")

    def test_updating_the_branch_from_main_keeps_renovates_label(self):
        self.commit("lines", "one\n2\n3\n4\n5\n")
        self.merge_into_renovate("main")
        self.assertEqual(self.classify("Bot"), "patch")

    def test_a_merge_changed_by_hand_needs_a_maintainer(self):
        self.commit("lines", "one\n2\n3\n4\n5\n")
        self.merge_into_renovate("main", edit="one\n2\nby hand\n4\nfive\n")
        with self.assertRaisesRegex(ValueError, "remove release:patch and add it"):
            self.classify("Bot")

    def test_merging_another_branch_needs_a_maintainer(self):
        self.git("checkout", "--quiet", "-b", "feature")
        self.commit("feature", "unreviewed")
        self.merge_into_renovate("feature")
        with self.assertRaisesRegex(ValueError, "maintainer"):
            self.classify("Bot")

    def test_merging_another_renovate_branch_needs_a_maintainer(self):
        # A merge commit brings the other branch into main too, so main itself can't tell.
        self.git("checkout", "--quiet", "-b", "other")
        self.commits.append(("renovate[bot]", self.commit("other", "major update")))
        self.merge_into_renovate("other")
        with self.assertRaisesRegex(ValueError, "maintainer"):
            self.classify("Bot", merge_method="--no-ff")

    def test_a_commit_by_someone_else_needs_a_maintainer_to_set_the_label(self):
        self.git("checkout", "--quiet", "renovate")
        self.commits.append(("owner", self.commit("app", "extra")))
        with self.assertRaisesRegex(ValueError, "maintainer"):
            self.classify("Bot")

    def test_a_maintainers_label_covers_changes_by_someone_else(self):
        self.git("checkout", "--quiet", "renovate")
        self.commits.append(("owner", self.commit("app", "extra")))
        self.assertEqual(self.classify("Bot", "User"), "patch")


class ReleaseCheckTests(unittest.TestCase):
    def test_renovate_branch_must_carry_its_release_level_before_automerge(self):
        with (
            patch(
                "release_policy.git", side_effect=["abcdef1234567890", "patch", "fix"]
            ),
            patch("release_policy.validate_paths"),
            patch("release_policy.shipped_change", return_value=True),
            patch("release_policy.github", return_value=RENOVATE_COMMIT),
            patch("release_policy.report") as report,
        ):
            check(["Dockerfile"], "main", None, "renovate/app-1.x")
        report.assert_called_once_with("Commit abcdef123456: patch")
        with (
            patch("release_policy.git", side_effect=["abcdef1234567890", ""]),
            patch("release_policy.validate_paths"),
            patch("release_policy.shipped_change", return_value=True),
            patch("release_policy.github", return_value=RENOVATE_COMMIT),
            self.assertRaisesRegex(ValueError, "Found: none"),
        ):
            check(["Dockerfile"], "main", None, "renovate/app-1.x")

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

    def test_blocked_default_branch_shows_the_reason(self):
        with TemporaryDirectory() as work:
            output = Path(work) / "output"
            env = {
                "RELEASE_PATHS": "Dockerfile",
                "DEFAULT_BRANCH": "main",
                "GITHUB_OUTPUT": str(output),
                "GITHUB_STEP_SUMMARY": "",
            }
            error = ClassificationError("PR #33 is 100% wrong.")
            with (
                patch.dict(os.environ, env),
                patch("release_policy.check", side_effect=error),
                patch("builtins.print", wraps=print) as printed,
            ):
                main()
            self.assertEqual(output.read_text(), "invalid=true\n")
            printed.assert_any_call(
                "::error title=Release check::PR #33 is 100%25 wrong."
            )

    def test_default_branch_check_sets_version_output(self):
        with TemporaryDirectory() as work:
            output = Path(work) / "output"
            env = {
                "RELEASE_PATHS": "Dockerfile",
                "DEFAULT_BRANCH": "main",
                "GITHUB_OUTPUT": str(output),
            }
            with (
                patch.dict(os.environ, env),
                patch("release_policy.check", return_value="v1.2.4"),
            ):
                main()
            self.assertEqual(output.read_text(), "version=v1.2.4\n")
