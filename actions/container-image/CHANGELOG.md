# Changelog

## v2.4.1

### Fixes

- The release check accepts Renovate's release label after someone updates the PR's branch from the default branch.
  The merge commit used to count as someone else's change, which blocked every later release until a maintainer set the label again
- The rejection of a Renovate PR with other changes says to remove the label and add it again
- The release feedback comment gives the reason a PR's classification was rejected, instead of general advice about labels
- A merged PR whose classification blocks every later release gets a comment with the reason.
  Only the failed runs on the default branch showed it before
- The release check shows the reason on the run's page

## v2.4.0

### Features

- `release-check.yml` and `release-container.yml` take a `version-file`: a YAML file, such as a Home Assistant app's `config.yaml`, whose `version:` line the repository updates after a release.
  A change to only that line needs no release label and releases nothing

## v2.3.0

### Features

- Apply `pr-platforms` to non-default branches, including Renovate pushes. Default branches and release tags still build every configured platform.

## v2.2.0

### Features

- `release-check.yml` outputs `version` on the default branch: the release the commit will get, or
  else the newest release in its history when nothing shipped has changed since
- The `version` input passes that version to the build as the `VERSION` build argument and records
  it in the `net.lipkau.container-image.version` label and annotation
- `release-container.yml` refuses to release an image recorded with a different version, such as
  one built while an earlier commit's release was still pending

## v2.1.0

### Features

- The release check accepts a verified `renovate[bot]` commit that Renovate's branch automerge
  pushed without a PR, classified by its `Release:` trailer. It also checks `renovate/**` branches,
  so an unclassified shipped update fails CI there and gets a PR instead of being merged
- The `container-release` Renovate preset adds a `Release: patch` trailer wherever it adds the
  `release:patch` label

## v2.0.1

### Fixes

- Require release classification when a shipped Python dependency group includes a development
  group whose dependencies change, including through nested includes

## v2.0.0

### Changes

- `latest` follows successful default-branch builds by default. Eligible older builds can advance
  the aliases without replacing a newer image
- Publish PR images as `pr-<number>` and `sha-<commit>`, and annotate previews for cleanup after
  their tags move. Feature branch dispatches publish only their SHA tag
- Reuse the exact release image on a retry. Conflicting release tags fail the build
- Provide a reusable workflow that releases the digest already built by the caller
- Require an explicit release label before publishing images from opted-in versioned repositories

## v1.1.0

### Features

- `load: true` loads the image into the runner's Docker instead of pushing it, so later steps can
  test it before a second call pushes it
- The `ref` output names the first tag

## v1.0.0

### Features

- Build and push a repository's image to GHCR with the shared tag scheme: the branch and
  `sha-<commit>` on every build, semver tags on releases, and `latest` on the newest release
  (`latest: release`) or every default-branch build (`latest: main`)
- Refuse a release tag that isn't on the default branch
- Build without pushing for a fork's pull request
