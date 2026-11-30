# GHCR Cleanup

Deletes a repository's stale container images from GitHub Container Registry without breaking
multi-platform images or images a deployment may still pull.

## What it deletes

Release tags, default-branch aliases and tags matching `keep-tags` always protect the image.
For previews, the age rule takes precedence over other tags such as the companion SHA.

| Tag                                                                             | Kept when                                        |
| ------------------------------------------------------------------------------- | ------------------------------------------------ |
| `latest`, the default branch (`main`), releases (`1.2.3`, `1.2`, `1`, `v1.0.1`) | always                                           |
| matching `keep-tags`                                                            | always                                           |
| `pr-<number>` or a manifest annotated as a preview                              | younger than seven days                          |
| a legacy PR branch tag (`fix/x` → `fix-x`)                                      | the PR is open                                   |
| `sha-<commit>` of the head of an open PR                                        | always                                           |
| `sha-<commit>` of a default-branch commit                                       | newest `keep-count`, or younger than `keep-days` |
| `sha-<commit>` of any other commit                                              | never: a superseded or closed PR build           |
| anything else, such as `dev`                                                    | always: it was pushed on purpose                 |

A closed PR's branch tag outweighs a `sha-` tag on the default branch, because a merge commit puts
the PR's head on the default branch while the default-branch image is the merge commit's.

A preview becomes eligible for deletion seven days after its manifest was published. The next
successful cleanup deletes it, even if the PR is still open. A preview keeps its expiration
date when `pr-<number>` moves, including when a rerun leaves the previous manifest untagged.
A matching release, main, latest, or keep tag still protects the digest.

Untagged versions also include the platform images and attestations inside a multi-platform
image, or other images whose tag moved on (orphans):

- The parts of a deleted image are deleted with it, unless a kept image shares them.
- If any manifest can't be read after retries, cleanup stops before deleting images.
- Orphans are only reported, because a deployment may pin one by digest
  (`image: app:dev@sha256:…`). Set `orphans: delete` to delete those older than
  `orphan-min-age-days`, once no deployment pins one.

Tagged images go first, then orphans, then parts, so a failed run never leaves an index pointing at
deleted platform images.

## Usage

```yaml
name: Image cleanup

on:
  schedule:
    - cron: "17 3 * * *"
  workflow_dispatch:
    inputs:
      dry-run:
        description: Only report what would be deleted
        type: boolean
        default: true

permissions: {}

jobs:
  cleanup:
    uses: lipkau/gh-tools/.github/workflows/cleanup-images.yml@<commit sha> # ghcr-cleanup/v2.0.0
    permissions:
      contents: read
      packages: write
      pull-requests: read
    with:
      dry-run: ${{ inputs.dry-run || false }}
```

The run's summary lists every tagged image with its verdict and the reason.

### Permission to delete

`GITHUB_TOKEN` can only delete versions of a package the repository has the **Admin** role on. On
the package's page, open **Package settings → Manage Actions access** and give the repository the
Admin role. Without it, the run stops at the first deletion and says so.

## Inputs

| Input                 | Default          | Meaning                                                          |
| --------------------- | ---------------- | ---------------------------------------------------------------- |
| `token`               | `github.token`   | Needs `packages: write`, `pull-requests: read`, `contents: read` |
| `package`             | repository name  | Container package to clean up                                    |
| `default-branch`      | the repository's | Branch whose builds are kept by age and count                    |
| `keep-tags`           |                  | Regular expression for extra tags that always keep their image   |
| `keep-days`           | `30`             | Keep default-branch builds younger than this                     |
| `keep-count`          | `10`             | Keep this many of the newest default-branch builds               |
| `orphans`             | `report`         | `report` or `delete` untagged images whose tag moved on          |
| `orphan-min-age-days` | `30`             | With `orphans: delete`, only delete orphans older than this      |
| `dry-run`             | `false`          | Only report what would be deleted                                |

## Outputs

| Output    | Meaning                           |
| --------- | --------------------------------- |
| `planned` | Versions selected for deletion    |
| `deleted` | Versions deleted (0 in a dry run) |
