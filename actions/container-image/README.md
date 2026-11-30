# Container Image

Builds a repository's container image and pushes it to GHCR, tagged the same way in every
repository. It checks out the repository itself unless `checkout: false`.

## Tags

| Build                | Tags                                          |
| -------------------- | --------------------------------------------- |
| Pull request #42     | `pr-42`, `sha-<commit>`                       |
| Default branch       | `main`, `latest`, `sha-<commit>`              |
| Release tag `v1.2.3` | `v1.2.3`, `1.2.3`, `1.2`, `1`, `sha-<commit>` |

Exact version tags are immutable by convention. With serialized publishers, CI reuses a release
image for the same commit and fails if a tag already points at an incompatible image. The numeric
series aliases exist for compatibility and can lag after a partial publish.

The moving branch aliases advance after successful builds. A run for an older commit can advance the
aliases only if its commit contains the revisions they already reference. Callers must serialize
default-branch and release publication with cleanup. `latest: release` supports callers that
still follow the legacy release-only policy.

The PR SHA tag names the PR head commit. A manual build of a feature branch gets a SHA tag.
[GHCR cleanup](../ghcr-cleanup/) removes both kinds of preview after seven days.

A fork's pull request gets a read-only token, so its image is built but not pushed.

## Usage

Run it as a job in `ci.yml` after the checks, and add it to the `CI result` job's `needs`:

```yaml
on:
  pull_request:
  push:
    branches: [main]
    tags: ["v*"]

jobs:
  image:
    needs: [checks]
    runs-on: ubuntu-latest
    concurrency:
      group: ${{ github.event_name == 'pull_request' && github.run_id || 'ghcr-publish' }}
      queue: max
    permissions:
      contents: read
      packages: write
    steps:
      # Pin the commit of a release tag such as container-image/v2.0.0.
      - uses: lipkau/gh-tools/actions/container-image@<commit sha> # container-image/v2.0.0
        with:
          latest: main
```

## Test before pushing

To test the image before anything is published, build it twice. The first call loads it into the
runner's Docker with `load: true`; the steps after it test `ref`. The second call pushes, and reuses
the first build's cache. Both calls need the same single platform, because Docker can load only one.

```yaml
steps:
  - uses: actions/checkout@<commit sha> # v7.0.1
    with:
      ref: ${{ github.event.pull_request.head.sha || github.sha }}
      persist-credentials: false
  - uses: lipkau/gh-tools/actions/container-image@<commit sha> # container-image/v2.0.0
    id: test-image
    with:
      checkout: "false"
      load: "true"
      platforms: linux/amd64
  - run: tests/smoke.sh "${{ steps.test-image.outputs.ref }}"
  - uses: lipkau/gh-tools/actions/container-image@<commit sha> # container-image/v2.0.0
    with:
      checkout: "false"
      platforms: linux/amd64
```

A loaded image has no provenance attestation or SBOM, because Docker's image store can't hold them.
The pushed image has both.

## Inputs

| Input          | Default                   | Meaning                                                      |
| -------------- | ------------------------- | ------------------------------------------------------------ |
| `latest`       | `main`                    | `main` or `release`, which builds can advance `latest`       |
| `image`        | `ghcr.io/<owner>/<repo>`  | Image name without a tag                                     |
| `platforms`    | `linux/amd64,linux/arm64` | Platforms for default-branch and release builds              |
| `pr-platforms` | `platforms`               | Platforms for pull requests, such as `linux/amd64` for speed |
| `context`      | `.`                       | Build context                                                |
| `file`         | `<context>/Dockerfile`    | Dockerfile                                                   |
| `target`       | last stage                | Build stage to export                                        |
| `build-args`   |                           | Build arguments, one `NAME=value` per line                   |
| `checkout`     | `true`                    | `false` when the job already checked out the commit to build |
| `fetch-depth`  | `1`                       | Commits to check out; `0` for the full history               |
| `push`         | `auto`                    | `auto` pushes except for forks; `false` only builds          |
| `load`         | `false`                   | `true` loads the image into Docker instead of pushing it     |
| `token`        | `github.token`            | Needs `packages: write`                                      |

## Outputs

| Output   | Meaning                        |
| -------- | ------------------------------ |
| `digest` | Digest of the pushed image     |
| `tags`   | Image references, one per line |
| `ref`    | The first of `tags`            |

Every image gets OCI labels and annotations from the repository, a provenance attestation and an
SBOM. The run's summary lists the tags.
