import assert from 'node:assert/strict'
import {readdirSync, readFileSync, realpathSync} from 'node:fs'
import {pathToFileURL} from 'node:url'

// Exercise the same Renovate installation used to validate the presets.
const validator = pathToFileURL(realpathSync(process.argv[2]))
const {applyPackageRules} = await import(
  new URL('./util/package-rules/index.js', validator)
)
const {extractPackageFile} = await import(
  new URL('./modules/manager/github-actions/index.js', validator)
)
const {GlobalConfig} = await import(new URL('./config/global.js', validator))

function rules(name) {
  return JSON.parse(readFileSync(`renovate/${name}.json`, 'utf8')).packageRules
}

const base = rules('container-release')
const bundled = [...base, ...rules('container-release-npm')]

// The validator accepts a preset that extends one Renovate doesn't have, but every repository using
// it then stops getting updates.
const {resolveConfigPresets} = await import(
  new URL('./config/presets/index.js', validator)
)
for (const file of readdirSync('renovate')) {
  const preset = JSON.parse(readFileSync(`renovate/${file}`, 'utf8'))
  await assert.doesNotReject(resolveConfigPresets(preset), file)
}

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

const privateRules = [...rules('default'), ...rules('weekly')]
for (const [update, grouped] of [
  [{updateType: 'minor'}, true],
  [{updateType: 'patch', currentVersion: '0.1.0'}, true],
  [{updateType: 'digest', packageName: 'ghcr.io/example/image'}, true],
  [{updateType: 'pin'}, true],
  [{updateType: 'pinDigest'}, true],
  [{updateType: 'minor', currentVersion: 'v0.1.0'}, false],
  [{updateType: 'major'}, false],
  [{updateType: 'patch', isVulnerabilityAlert: true}, false],
  [{updateType: 'patch', packageName: 'lipkau/gh-tools'}, false],
  [{updateType: 'digest', packageName: 'ghcr.io/lipkau/example'}, false]
]) {
  const result = await applyPackageRules({
    packageRules: privateRules,
    packageName: 'example',
    currentVersion: '1.0.0',
    ...update
  })
  const context = JSON.stringify(update)
  assert.equal(
    result.groupName,
    grouped ? 'weekly dependencies' : undefined,
    context
  )
  assert.deepEqual(
    result.schedule,
    grouped ? ['* * * * 1'] : undefined,
    context
  )
  if (grouped) {
    assert.equal(result.automerge, true, context)
    assert.equal(result.updateNotScheduled, false, context)
  }
}

// Renovate reads any line starting with `uses:`, even in a workflow's text, and drops the
// expressions in it when it writes an update.
GlobalConfig.set({localDir: process.cwd()})
const workflows = '.github/workflows'
for (const file of readdirSync(workflows)) {
  const path = `${workflows}/${file}`
  const found = await extractPackageFile(readFileSync(path, 'utf8'), path)
  const templated = (found?.deps ?? [])
    .map(dep => dep.replaceString ?? '')
    .filter(text => text.includes('$'))
  assert.deepEqual(templated, [], path)
}
