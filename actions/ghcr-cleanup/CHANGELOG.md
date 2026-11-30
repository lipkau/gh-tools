# Changelog

## v2.0.0

### Changes

- Expire numbered PR images and annotated previews seven days after publication. This includes
  older previews whose tag moved to a newer build
- Provide a reusable cleanup workflow that shares the publishing queue

## v1.0.1

### Dependencies

- Update `@actions/core` to v3. It ships only as an ES module, so the action is now bundled as an
  ES module too

## v1.0.0

### Features

- Delete images of closed PRs, superseded PR builds, and default-branch builds beyond
  `keep-count` and older than `keep-days`
- Keep `latest`, the default branch, releases, `keep-tags` and tags that are no PR's branch
- Delete the platform images and attestations of a deleted image, unless a kept image shares them
- Report untagged images whose tag moved on; delete them only with `orphans: delete`
- Dry run, and a run summary with the verdict and reason for every tagged image
