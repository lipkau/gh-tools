# GitHub Tools

A curated collection of custom GitHub Actions designed to streamline common CI/CD workflows and
automation tasks.

> [!NOTE]
> This collection is primarily created for my personal workflow needs.
> While the actions are open source and you're welcome to use them,
> this is not a community project actively seeking feature requests or accommodating diverse use cases.
> Feel free to fork if you need modifications!

## 🚀 Available Actions

### [**Changelog to Release**](actions/changelog-to-release/)

Transform `CHANGELOG.md` entries into beautifully formatted GitHub releases with emoji support
and intelligent section sorting.

### [**Container Image**](actions/container-image/)

Build a repository's container image and push it to GHCR, with the same tags in every repository:
PR number and commit on previews, exact versions on releases, and `latest` on successful default-branch builds.

### [**GHCR Cleanup**](actions/ghcr-cleanup/)

Delete a repository's stale container images from GHCR: closed PRs' images, superseded builds and
old default-branch builds, without breaking multi-platform images.

## 🔧 Renovate preset

[`renovate/default.json`](renovate/default.json) holds the Renovate settings shared by lipkau's
repositories. It waits 1 day before proposing a patch release and 3 days for any other release,
except for lipkau's own actions and images and for GHCR images, which have no release dates. It opens
one pull request per update and merges minor, patch and digest updates once CI passes. Majors and
0.x minor releases get pull requests that wait for a review. Lock file maintenance runs on Mondays
and merges once CI passes; npm regenerates the lock file only from releases that are at least 3 days
old.

Renovate reads release notes from the GitHub repository in an image's source label. Some images have
no such label, name a packaging repository, use Git tags that Renovate can't match, or have no GitHub
releases. The preset sets where to find those images' release notes. Add a rule here when that is
true of the image in every repository. Keep it in a repository's `renovate.json` when it depends on
how that repository uses the image.

Extend the preset from a repository's `renovate.json`:

```json
{ "extends": ["github>lipkau/gh-tools//renovate/default"] }
```

## 📖 Quick Start

Each action is self-contained and can be used independently. Simply reference the action in your workflow:

```yaml
uses: lipkau/gh-tools/actions/{action-name}@v1
```

For detailed usage instructions, configuration options, and examples,
see the individual action documentation linked above.

## Development

This repository uses npm workspaces to manage multiple GitHub Actions.

### Building and Testing

```bash
# Install dependencies
npm install

# Build all actions
npm run build

# Run tests for all actions
npm test

# Format code
npm run format

# Lint documentation
npm run lint
```

### Adding New Actions

When adding new actions to this repository:

1. Create a new directory under `actions/`
2. Add the action to the workspace configuration in the root `package.json`
3. Use TypeScript for consistency
4. Follow the testing patterns established in existing actions
5. Update documentation

### Testing

The repository uses Jest with a shared configuration at the root level.
Each action can have its own test files in a `tests/` directory.
The Jest configuration automatically detects and runs tests for all actions.

## Contributing

This is a personal tools repository, but feel free to open issues or suggest improvements.

## 🤝 Contributing

Contributions are welcome! Whether you want to:

- 🐛 Report a bug
- 🔧 Improve existing actions
- 📝 Enhance documentation

Please feel free to open an issue or submit a pull request.

### Adding a New Action

1. Create a new directory under `actions/`
2. Follow the existing structure and conventions
3. Include comprehensive documentation
4. Add appropriate tests
5. Update this README to include your action

---

**Made with ❤️ by [lipkau](https://github.com/lipkau)**

## Automatic container releases

After the caller's image job publishes a digest, call
`lipkau/gh-tools/.github/workflows/release-container.yml` at a pinned commit SHA. Pass the
digest and a newline-delimited list of repository paths that affect the shipped image. The
workflow runs on the default branch and releases the exact digest from that run, without
rebuilding it. For example:

```yaml
release:
  needs: image
  uses: lipkau/gh-tools/.github/workflows/release-container.yml@<commit sha> # container-image/v2.0.0
  permissions:
    contents: write
    packages: write
    pull-requests: read
  with:
    digest: ${{ needs.image.outputs.digest }}
    paths: |
      Dockerfile
      .dockerignore
      src/
      pyproject.toml
```

The image job exports `steps.image.outputs.digest` and uses the same `ghcr-publish` job
concurrency group as the release and cleanup workflows on non-PR runs, with `queue: max`.
Add the release job to the caller's final CI result. The first release is `v1.0.0`.
Changes since the last version default to a patch. The labels `release:minor` and
`release:major` on merged PRs can request larger bumps. A retry of the same release
resumes from its existing Git tag and image digest.
