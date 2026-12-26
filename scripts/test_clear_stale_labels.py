import subprocess
import unittest
from unittest.mock import patch

from clear_stale_labels import label_path, remove_label, search_query

ITEM = {
    "repository_url": "https://api.github.com/repos/lipkau/duplexer",
    "number": 62,
    "html_url": "https://github.com/lipkau/duplexer/issues/62",
}


def completed(returncode, stderr=""):
    return subprocess.CompletedProcess([], returncode, stdout="", stderr=stderr)


class ClearStaleLabelsTests(unittest.TestCase):
    def test_searches_only_closed_items_in_writable_repositories(self):
        self.assertEqual(
            search_query("lipkau", "in progress"),
            'user:lipkau is:closed archived:false label:"in progress"',
        )

    def test_encodes_the_label_in_the_path(self):
        self.assertEqual(
            label_path(ITEM["repository_url"], 62, "in progress"),
            "repos/lipkau/duplexer/issues/62/labels/in%20progress",
        )

    def test_a_label_already_gone_counts_as_removed(self):
        with patch(
            "subprocess.run",
            return_value=completed(1, "gh: Label does not exist (HTTP 404)"),
        ):
            self.assertTrue(remove_label(ITEM, "in progress"))

    def test_any_other_failure_is_reported(self):
        with patch(
            "subprocess.run",
            return_value=completed(1, "gh: Resource not accessible (HTTP 403)"),
        ):
            self.assertFalse(remove_label(ITEM, "in progress"))


if __name__ == "__main__":
    unittest.main()
