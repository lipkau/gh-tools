import assert from 'node:assert/strict'
import {readFileSync, realpathSync} from 'node:fs'
import {pathToFileURL} from 'node:url'

// Exercise the same Renovate installation used to validate the presets.
const validator = pathToFileURL(realpathSync(process.argv[2]))
const {applyPackageRules} = await import(
  new URL('./util/package-rules/index.js', validator)
)

function rules(name) {
  return JSON.parse(readFileSync(`renovate/${name}.json`, 'utf8')).packageRules
}

const base = rules('container-release')
const bundled = [...base, ...rules('container-release-npm')]

async function check(packageRules, update, expected) {
  const result = await applyPackageRules({
    manager: 'npm',
    packageRules,
    ...update
  })
  const context = JSON.stringify(update)
  assert.deepEqual(
    result.addLabels ?? [],
    expected ? [`release:${expected}`] : [],
    context
  )
  assert.equal(
    result.commitBody,
    expected === 'patch' ? 'Release: patch' : undefined,
    context
  )
  if (expected === 'review') assert.equal(result.automerge, false, context)
}

for (const packageRules of [base, bundled]) {
  const patch = packageRules === bundled ? 'patch' : undefined
  await check(packageRules, {updateType: 'lockFileMaintenance'}, patch)
  await check(
    packageRules,
    {manager: 'gomod', updateType: 'lockFileMaintenance'},
    undefined
  )
  for (const depType of [
    'dependencies',
    'optionalDependencies',
    'devDependencies'
  ]) {
    const shipped = depType !== 'devDependencies' || packageRules === bundled
    for (const [updateType, currentVersion, label] of [
      ['patch', '0.1.0', 'patch'],
      ['minor', '0.1.0', 'review'],
      ['minor', '1.0.0', 'patch'],
      ['major', '1.0.0', 'review']
    ]) {
      await check(
        packageRules,
        {depType, updateType, currentVersion},
        shipped ? label : undefined
      )
    }
  }
}
