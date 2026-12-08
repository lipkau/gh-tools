import io
import unittest
from unittest.mock import patch

from ghcr import Manifest, Registry
from image_tags import can_advance, find_release


class RegistryStub:
    def __init__(self, tags, versions=None):
        self.tags = tags
        self.versions = versions or {}

    def manifest(self, tag):
        return self.tags.get(tag)

    def revision(self, manifest):
        return manifest.body.decode() or None

    def version(self, manifest):
        return self.versions.get(manifest.digest)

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

    def test_registry_reads_the_version_from_the_index_annotations(self):
        registry = Registry("https://ghcr.io/v2/lipkau/app", "test-token")
        manifest = Manifest(
            b'{"annotations": {"net.lipkau.container-image.version": "v1.2.3"}}', "type"
        )
        self.assertEqual(registry.version(manifest), "v1.2.3")
