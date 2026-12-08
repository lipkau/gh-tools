"""Read and copy image manifests without changing their digests."""

import json
from base64 import b64encode
from dataclasses import dataclass
from hashlib import sha256
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

REVISION = "org.opencontainers.image.revision"
# Set by the container-image action's `version` input: the release the image was built for.
VERSION = "net.lipkau.container-image.version"
MANIFEST_TYPES = (
    "application/vnd.oci.image.index.v1+json, "
    "application/vnd.docker.distribution.manifest.list.v2+json, "
    "application/vnd.oci.image.manifest.v1+json, "
    "application/vnd.docker.distribution.manifest.v2+json"
)


@dataclass(frozen=True)
class Manifest:
    body: bytes
    media_type: str

    @property
    def digest(self):
        return "sha256:" + sha256(self.body).hexdigest()


class Registry:
    def __init__(self, base, token):
        self.base = base
        self.authorization = f"Bearer {token}"

    @classmethod
    def login(cls, image, actor, token, *, write=False):
        if not image.startswith("ghcr.io/"):
            raise ValueError(f"Expected a GHCR image, got {image}")
        repository = image.removeprefix("ghcr.io/").lower()
        scope = f"repository:{repository}:pull"
        if write:
            scope += ",push"
        query = urlencode({"service": "ghcr.io", "scope": scope})
        credentials = b64encode(f"{actor}:{token}".encode()).decode()
        request = Request(f"https://ghcr.io/token?{query}")
        request.add_unredirected_header("Authorization", f"Basic {credentials}")
        with urlopen(request, timeout=30) as response:
            return cls(
                f"https://ghcr.io/v2/{quote(repository, safe='/')}",
                json.load(response)["token"],
            )

    def _request(self, path, headers, body=None, method=None):
        request = Request(self.base + path, data=body, method=method, headers=headers)
        # Blob downloads can redirect off GHCR.
        request.add_unredirected_header("Authorization", self.authorization)
        return urlopen(request, timeout=30)

    def manifest(self, ref):
        try:
            with self._request(
                f"/manifests/{quote(ref, safe=':')}", {"Accept": MANIFEST_TYPES}
            ) as response:
                manifest = Manifest(response.read(), response.headers["Content-Type"])
        except HTTPError as error:
            if error.code == 404:
                return None
            raise
        if ref.startswith("sha256:") and manifest.digest != ref:
            raise ValueError(f"Registry returned {manifest.digest} for {ref}")
        return manifest

    def revision(self, manifest):
        return self._label(manifest, REVISION)

    def version(self, manifest):
        return self._label(manifest, VERSION)

    def _label(self, manifest, key):
        """The manifest's annotation, or else its image config's label."""
        document = json.loads(manifest.body)
        value = (document.get("annotations") or {}).get(key)
        if value is None and (config := document.get("config")):
            with self._request(
                f"/blobs/{quote(config['digest'], safe=':')}", {}
            ) as response:
                labels = (json.load(response).get("config") or {}).get("Labels") or {}
                value = labels.get(key)
        return value

    def tag(self, manifest, ref):
        with self._request(
            f"/manifests/{quote(ref)}",
            {"Content-Type": manifest.media_type},
            manifest.body,
            "PUT",
        ) as response:
            if response.headers.get("Docker-Content-Digest") != manifest.digest:
                raise ValueError(
                    f"Registry did not confirm {manifest.digest} for {ref}"
                )
