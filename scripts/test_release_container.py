import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from ghcr import Manifest
from release_container import release
from release_policy import ReleasePlan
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
