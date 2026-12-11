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

Without more setup, an automerged PR stays open until Renovate's next run, which can be hours later,
and looks like one that needs a review. So a public repository turns on GitHub's "Allow auto-merge",
and GitHub merges the PR as soon as its required checks pass. A private repository on GitHub's free plan
has no auto-merge and no rulesets, so it sets `"automergeType": "branch"` in its `renovate.json` and
runs CI on pushes to `renovate/**`. Renovate then merges the tested branch without a PR and opens one
only when CI fails or the update waits for a review. A repository with a ruleset that requires PRs
can't use branch automerge.

Renovate reads release notes from the GitHub repository in an image's source label. Some images have
no such label, name a packaging repository, use Git tags that Renovate can't match, or have no GitHub
releases. The preset sets where to find those images' release notes. Add a rule here when that is
true of the image in every repository. Keep it in a repository's `renovate.json` when it depends on
how that repository uses the image.

Extend the preset from a repository's `renovate.json`:

```json
{ "extends": ["github>lipkau/gh-tools//renovate/default"] }
```

## Automatic container releases

Versioned image repositories call `release-check.yml` before their image job and
`release-container.yml` after it. Pin both workflows by SHA. The check takes a newline-delimited
list of paths affecting the shipped image. Pass its `paths` output and the image job's `digest`
output to the release workflow so both jobs use the same path list. Include both jobs in
`CI result`. Image publishing, releasing and cleanup use the same `ghcr-publish` job queue.
To report the release version inside the image, pass the check's `version` output to the
container-image action, as its [README](actions/container-image/README.md#version-inside-the-image)
describes.

Set up the labels with `scripts/setup-release-labels.sh OWNER/REPO` and add
`github>lipkau/gh-tools//renovate/container-release` to the versioned repo's Renovate config.
Keep squash and merge commits available as appropriate. Rebase merges and direct pushes may
leave shipped commits without the exact merged PR association the release check requires. The one
exception is Renovate's branch automerge: a verified commit by `renovate[bot]` with no PR is
classified by its `Release: patch|minor|major` trailer, which the preset sets alongside the label.
A repository rule that adds `release:patch` to a shipped update also sets
`"commitBody": "Release: patch"`.

For a shipped change, apply exactly one compatibility label before merging:

| Label           | Use it for                                                                 |
| --------------- | -------------------------------------------------------------------------- |
| `release:patch` | Backward-compatible repairs and maintenance                                |
| `release:minor` | Backward-compatible features                                               |
| `release:major` | Changes that require users to change an existing deployment or integration |

The Renovate preset labels updates to shipped dependencies. Updates to development dependencies
and lockfile maintenance get no release label by default. A repository that ships from a lockfile
can set a rule for that lockfile. Changes limited to the Python `dev` extra, development dependency
groups, or known lint, type-check, and test settings in `pyproject.toml` do not count as shipped
changes. A development group included by a shipped group counts as shipped, including through
another group. Add a repository-specific Renovate rule if the preset excludes such a group.

The check runs on PRs, on `renovate/**` branches, and again on the default branch before the image
can publish. On a Renovate branch it fails a shipped update without a release trailer, so Renovate
opens a PR for it instead of merging it. Release creation rechecks the labels and records the
decisions in the Git tag. A missing or ambiguous
classification stops publication. The pipeline requires an approved stable release baseline.
If a merged PR needs a label corrected, fix it on that PR and rerun the newest blocked
default-branch run. If that run can't be rerun, dispatch CI on the default branch.
An interrupted release on a tagged commit reuses the reserved version and published digest.

Disable image builds on Git tag pushes and tag dispatches in automatic release repositories.
For an initial baseline or a shipped commit without a matching PR, review the unpublished
changes and get approval to tag the current default-branch commit. CI on the default branch
publishes that explicit version.

Run the release check before lint, tests and image builds. For PR feedback, use a small
`workflow_run` caller that listens for completion of `.github/workflows/ci.yml` and calls `release-feedback.yml`.
The notifier posts or updates one bot comment for a rejected classification and removes it
after a successful check. It uses GitHub's run and PR metadata, so its comment permission also
works for fork PRs without downloading anything from the PR's run.

## Stale "in progress" labels

Agents claim an issue by labelling it `in progress` and remove the label once their pull request
merges or closes. [`clear-stale-labels.yml`](.github/workflows/clear-stale-labels.yml) catches the
ones they miss: once a day it removes `in progress` from closed issues and pull requests in every
repository of the owner that the label bot app can reach. Run it by hand with `dry-run` to list what
it would change.

The runner's own token only reaches this repository, so the workflow acts as a GitHub App. One-time
setup:

1. Create a GitHub App on the owner's account with no webhook, repository permissions **Issues:
   read and write**, **Pull requests: read and write** and **Metadata: read-only**, installable only
   on this account.
2. Install it on **All repositories**, so new repositories are covered too.
3. In this repository's Actions settings, store the app's client ID as the variable
   `LABEL_BOT_CLIENT_ID` and a private key as the secret `LABEL_BOT_PRIVATE_KEY`.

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

Run `npm test` for the action tests. For the Python scripts, install
`requirements-dev.txt` in a virtual environment and activate it. Run
`npm run check:python` for lint, formatting and type checks, and
`python3 -m unittest discover -s scripts` for the script tests.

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
