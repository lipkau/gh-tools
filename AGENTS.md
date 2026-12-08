# gh-tools

Shared GitHub Actions and the shared Renovate preset for lipkau's repositories. Each action lives in
`actions/<name>/` with its own `README.md` and `CHANGELOG.md`. Repositories pin these by commit SHA,
so a change here reaches them only through Renovate's pull requests.

## Validate

Run `npm run lint && npm run type-check && npm run build && npm test` before committing. CI also
fails when `npm run build` changes a committed `dist/`, so commit the rebuilt `dist/`. On
Renovate's pull requests, `renovate-dist.yml` rebuilds and commits it.
For Python changes, install `requirements-dev.txt` in a virtual environment and run
`npm run check:python && python3 -m unittest discover -s scripts`.

## Actions

- TypeScript actions (`changelog-to-release`, `ghcr-cleanup`): sources in `src/`, compiled by
  `tsc` into `lib/` and bundled into `dist/` with ncc. ncc gets plain JavaScript because its
  TypeScript loader cannot drive TypeScript 7. Keep decisions in pure functions with tests; `ghcr-cleanup/src/plan.ts` is the
  pattern.
- Composite actions (`container-image`): define the steps in `action.yml` and keep release
  decisions in the tested scripts they call. Pin every `uses:` by commit SHA.
- A change that alters an action's behavior gets a `CHANGELOG.md` entry and a version bump in its
  `package.json` (TypeScript actions).

## Releasing

Pushing a tag `<action>/vX.Y.Z` on `main` runs `release.yml`: it creates the release from the
action's changelog and moves the repository-wide major tag for that version, such as `v2`.
Pushing a tag publishes, so ask first.

## Renovate preset

`renovate/default.json` is read by every repository's Renovate. Run
`renovate-config-validator renovate/default.json renovate/container-release.json` after
editing either shared preset.
