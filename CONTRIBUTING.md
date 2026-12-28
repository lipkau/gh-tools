# Contributing to gh-tools

## Build and test

Use the Node.js version in [`.nvmrc`](.nvmrc). From the repository root, install the locked
dependencies and run the same checks as CI.

```bash
npm ci
npm run lint
npm run type-check
npm run build
npm test
```

Run `npm run format` to apply Biome fixes. If the build changes an action’s tracked
`dist/` bundle, include the rebuilt files in your pull request. CI checks for stale bundles.

For Python changes, use the version in [`.python-version`](.python-version) and run the
following commands from the repository root.

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements-dev.txt
npm run check:python
python3 -m unittest discover -s scripts
```

## Add an action

Create `actions/<name>/action.yml`. For a composite action, follow
[container-image](actions/container-image/action.yml) and pin each referenced action by commit SHA.
For a TypeScript action, follow [ghcr-cleanup](actions/ghcr-cleanup/). The `actions/*` workspace
pattern picks up its package automatically. Run `npm install` at the root to update the lockfile.

Add tests for the behavior, write a README with a usage example and a changelog in the action’s
directory, and link the action from the [main README](README.md).

## Release an action

For behavior changes, add an entry to the action’s `CHANGELOG.md` and bump the package version
for TypeScript actions. After merging, a maintainer pushes a tag of the form `<action>/vX.Y.Z`
on `main`. This triggers the [release workflow](.github/workflows/release.yml), which publishes
the release and moves the repository-wide major version tag.

To repeat a failed release, run that workflow by hand and enter the tag.
It releases the tagged commit, whichever branch you start it from, and never moves the major version tag back to an older commit.

## Test the Renovate presets

With Renovate installed on your PATH, validate the presets and run the rule cases from the repository root.
The test also checks that Renovate finds no dependency in a workflow's text, such as a release notes template.
It loads Renovate from the validator's npm installation.

```bash
renovate-config-validator --strict --no-global renovate.json renovate/*.json
node scripts/test-renovate.mjs "$(command -v renovate-config-validator)"
```

CI runs the same two commands in the Renovate image pinned in [`ci.yml`](.github/workflows/ci.yml).
If only an update of that image fails there, Renovate changed something the presets rely on: adapt them in that pull request.
