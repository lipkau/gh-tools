import unittest
from unittest.mock import patch

from release_feedback import MARKER, matching_pull_request, notify, update_comment

REASON = "PR #33 needs exactly one release:patch label. Found: none."
LOG = f"""\
2026-12-13T07:35:49.0Z ##[error]fatal: unable to access the repository
2026-12-13T07:35:50.1Z {REASON}
2026-12-13T07:35:50.2Z ##[error]{REASON}
2026-12-13T07:35:50.3Z ##[error]Process completed with exit code 1.
"""


class ReleaseFeedbackTests(unittest.TestCase):
    def setUp(self):
        self.workflow_run = {
            "id": 5,
            "run_attempt": 2,
            "event": "pull_request",
            "path": ".github/workflows/ci.yml",
            "head_repository": {"owner": {"login": "fork-owner"}},
            "head_branch": "feature/branch",
            "head_sha": "current",
        }

    def test_selects_current_head_including_forks(self):
        with patch(
            "release_feedback.records",
            return_value=[
                {"number": 123, "sha": "stale"},
                {"number": 124, "sha": "current"},
            ],
        ) as api:
            self.assertEqual(matching_pull_request(self.workflow_run, "main"), 124)
        self.assertIn("head=fork-owner%3Afeature%2Fbranch", api.call_args.args[0])

    def notify(self, log, *, rejected=True):
        """The comment that a failed release check with this log leads to, if any."""
        job = {
            "id": 42,
            "conclusion": "failure",
            "html_url": "https://github.com/jobs/42",
            "steps": [
                {
                    "name": "Reject malformed pull request",
                    "conclusion": "failure" if rejected else "skipped",
                }
            ],
        }
        with (
            patch("release_feedback.records", return_value=[job]),
            patch("release_feedback.matching_pull_request", return_value=124),
            patch("release_feedback.job_log", return_value=log),
            patch("release_feedback.update_comment") as comment,
        ):
            notify(self.workflow_run, "main")
        return comment.call_args and comment.call_args.args

    def test_rejected_pr_gets_the_reason(self):
        number, body = self.notify(LOG)
        self.assertEqual(number, 124)
        self.assertTrue(body.startswith(MARKER))
        self.assertIn(f"\n~~~text\n{REASON}\n~~~\n", body)
        self.assertIn("https://github.com/jobs/42", body)

    def test_rejected_pr_gets_a_link_when_the_log_has_no_reason(self):
        number, body = self.notify("")
        self.assertEqual(number, 124)
        self.assertIn("https://github.com/jobs/42", body)

    def test_blocked_release_is_reported_on_the_pr_that_blocks_it(self):
        self.workflow_run |= {"event": "push", "head_branch": "main"}
        number, body = self.notify(LOG)
        self.assertEqual(number, 33)
        self.assertIn(REASON, body)
        self.assertIsNone(self.notify(""))

    def test_other_failures_and_branches_get_no_comment(self):
        self.assertIsNone(self.notify(LOG, rejected=False))
        self.workflow_run["event"] = "push"
        self.assertIsNone(self.notify(LOG))

    def test_existing_comment_is_updated_and_resolved(self):
        with (
            patch("release_feedback.records", return_value=[{"id": 42, "body": "old"}]),
            patch("release_feedback.request") as request,
        ):
            update_comment(124, "old")
            request.assert_not_called()
            update_comment(124, "new")
            request.assert_called_once_with("PATCH", "issues/comments/42", "new")
            update_comment(124, None)
            request.assert_called_with("DELETE", "issues/comments/42")
