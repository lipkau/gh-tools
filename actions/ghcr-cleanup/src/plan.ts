// Decides which container package versions to delete. Pure: index.ts gathers
// the facts (versions, pull requests, commits, manifests) and performs the
// deletions, so this file has no I/O and can be tested with plain data.

export interface PackageVersion {
  id: number
  /** The manifest digest, `sha256:…` (the package version's `name`). */
  digest: string
  /** ISO 8601 creation time. */
  created: string
  tags: string[]
}

export interface PullRequest {
  number: number
  open: boolean
  headRef: string
  headSha: string
}

export interface Settings {
  defaultBranch: string
  /** Extra tags that always keep their image, such as `^dev$`. */
  keepTags: RegExp | undefined
  /** Default-branch builds younger than this many days are kept. */
  keepDays: number
  /** The newest this many default-branch builds are kept, whatever their age. */
  keepCount: number
  deleteOrphans: boolean
  orphanMinAgeDays: number
  now: Date
}

export interface Facts {
  pulls: PullRequest[]
  /**
   * Whether the commit named by a `sha-<hex>` tag is on the default branch,
   * keyed by the hex part. `false` also covers commits that no longer exist.
   * A missing entry means the lookup failed: the image is kept.
   */
  onDefaultBranch: Map<string, boolean>
  previewDigests: Set<string>
  /**
   * Digests each manifest references: the platform images and attestations of
   * an image index, or nothing for a single image. A missing entry means the
   * manifest could not be read.
   */
  children: Map<string, string[]>
}

export type Kind = 'tagged' | 'preview' | 'part' | 'orphan'

export interface Verdict {
  version: PackageVersion
  kind: Kind
  remove: boolean
  reason: string
}

const SHA_TAG = /^sha-([0-9a-f]{7,40})$/
const PR_TAG = /^pr-\d+$/
const PR_MAX_AGE_DAYS = 7
// 1, 1.2, 1.2.3, v1.2.3, 1.3.0-rc.1, 1.2.3+build.5
const VERSION_TAG = /^v?\d+(\.\d+){0,2}([-+][0-9A-Za-z.-]+)?$/
const DAY_MS = 24 * 60 * 60 * 1000

/**
 * The image tag a branch is published under: characters Docker tags don't
 * allow become `-`, leading `.` and `-` are dropped, and the result is cut to
 * Docker's 128-character limit. `feat/x` becomes `feat-x`.
 */
export function branchTag(branch: string): string {
  return branch
    .replace(/[^A-Za-z0-9_.-]/g, '-')
    .replace(/^[.-]+/, '')
    .slice(0, 128)
}

type TagVerdict =
  | {keep: true; reason: string}
  | {keep: false; reason: string}
  | {defaultBranchBuild: true}

function protectedTag(tag: string, settings: Settings): string | undefined {
  if (tag === 'latest' || tag === branchTag(settings.defaultBranch)) {
    return `tagged ${tag}`
  }
  if (VERSION_TAG.test(tag)) {
    return `release ${tag}`
  }
  if (settings.keepTags?.test(tag)) {
    return `${tag} matches keep-tags`
  }
  return undefined
}

function judgeTag(tag: string, settings: Settings, facts: Facts): TagVerdict {
  const sha = SHA_TAG.exec(tag)?.[1]
  if (sha !== undefined) {
    const head = facts.pulls.find(p => p.open && p.headSha.startsWith(sha))
    if (head) {
      return {keep: true, reason: `head of open PR #${head.number}`}
    }
    const onDefault = facts.onDefaultBranch.get(sha)
    if (onDefault === undefined) {
      return {keep: true, reason: `commit ${sha} could not be looked up`}
    }
    if (onDefault) {
      return {defaultBranchBuild: true}
    }
    return {
      keep: false,
      reason: `${tag}: not on ${settings.defaultBranch} and not an open PR's head`
    }
  }

  const pulls = facts.pulls.filter(p => branchTag(p.headRef) === tag)
  if (pulls.length === 0) {
    // Not a PR's branch: a tag someone pushed on purpose, such as `dev`.
    return {keep: true, reason: `${tag} is not a PR branch`}
  }
  const open = pulls.find(p => p.open)
  if (open) {
    return {keep: true, reason: `PR #${open.number} is open`}
  }
  const numbers = pulls.map(p => `#${p.number}`).join(', ')
  return {keep: false, reason: `${tag}: PR ${numbers} closed`}
}

function ageDays(version: PackageVersion, now: Date): number {
  return (now.getTime() - new Date(version.created).getTime()) / DAY_MS
}

function newestFirst(a: PackageVersion, b: PackageVersion): number {
  return b.created.localeCompare(a.created)
}

/** All digests reachable from `roots` through `children`, roots excluded. */
function parts(roots: Iterable<string>, facts: Facts): Set<string> {
  const found = new Set<string>()
  const queue = [...roots]
  for (let digest = queue.pop(); digest !== undefined; digest = queue.pop()) {
    for (const child of facts.children.get(digest) ?? []) {
      if (!found.has(child)) {
        found.add(child)
        queue.push(child)
      }
    }
  }
  return found
}

function classifyVersion(
  version: PackageVersion,
  settings: Settings,
  facts: Facts
): Verdict | undefined {
  // A published release or moving deployment alias can share a preview digest.
  const protection = version.tags
    .map(tag => protectedTag(tag, settings))
    .find(Boolean)
  if (protection) {
    return {version, kind: 'tagged', remove: false, reason: protection}
  }
  if (
    facts.previewDigests.has(version.digest) ||
    version.tags.some(tag => PR_TAG.test(tag))
  ) {
    const remove = ageDays(version, settings.now) >= PR_MAX_AGE_DAYS
    const reason = remove
      ? 'preview expired after 7 days'
      : 'preview younger than 7 days'
    return {version, kind: 'preview', remove, reason}
  }
  if (version.tags.length === 0) {
    const old = ageDays(version, settings.now) >= settings.orphanMinAgeDays
    const remove = settings.deleteOrphans && old
    const reason = remove
      ? `untagged image older than ${settings.orphanMinAgeDays} days`
      : 'untagged image (reported, not deleted)'
    return {version, kind: 'orphan', remove, reason}
  }

  const tags = version.tags.map(tag => judgeTag(tag, settings, facts))
  const kept = tags.find(tag => 'keep' in tag && tag.keep)
  if (kept && 'reason' in kept) {
    return {version, kind: 'tagged', remove: false, reason: kept.reason}
  }
  // An old preview's branch tag outweighs its SHA if the PR head merged to main.
  const stale = tags.flatMap(tag => ('reason' in tag ? [tag.reason] : []))
  if (stale.length > 0) {
    return {version, kind: 'tagged', remove: true, reason: stale.join('; ')}
  }
  return undefined
}

function retainDefaultBranchBuilds(
  versions: PackageVersion[],
  settings: Settings
): Verdict[] {
  return versions.sort(newestFirst).map((version, index) => {
    const branch = settings.defaultBranch
    if (index < settings.keepCount) {
      return {
        version,
        kind: 'tagged',
        remove: false,
        reason: `one of the newest ${settings.keepCount} ${branch} builds`
      }
    }

    const remove = ageDays(version, settings.now) >= settings.keepDays
    const reason = `${branch} build ${remove ? 'at least' : 'younger than'} ${settings.keepDays} days old`
    return {version, kind: 'tagged', remove, reason}
  })
}

function planParts(
  versions: PackageVersion[],
  roots: Verdict[],
  facts: Facts
): Verdict[] {
  const kept = parts(
    roots.filter(v => !v.remove).map(v => v.version.digest),
    facts
  )
  const removed = parts(
    roots.filter(v => v.remove).map(v => v.version.digest),
    facts
  )
  return roots
    .map(v =>
      v.remove && kept.has(v.version.digest)
        ? {...v, remove: false, reason: 'part of a kept image'}
        : v
    )
    .concat(
      versions.map(version => {
        const remove = removed.has(version.digest) && !kept.has(version.digest)
        const reason = remove
          ? 'part of a deleted image'
          : 'part of a kept image'
        return {version, kind: 'part', remove, reason}
      })
    )
}

export function plan(
  versions: PackageVersion[],
  settings: Settings,
  facts: Facts
): Verdict[] {
  const unreadable = versions.find(
    version => !facts.children.has(version.digest)
  )
  if (unreadable) {
    throw new Error(
      `Cannot plan cleanup: manifest ${unreadable.digest} is unreadable`
    )
  }

  const allParts = parts(
    versions.map(v => v.digest),
    facts
  )
  const untaggedParts: PackageVersion[] = []
  const defaultBranchBuilds: PackageVersion[] = []
  const roots: Verdict[] = []
  for (const version of versions) {
    if (version.tags.length === 0 && allParts.has(version.digest)) {
      untaggedParts.push(version)
    } else {
      const verdict = classifyVersion(version, settings, facts)
      if (verdict) {
        roots.push(verdict)
      } else {
        defaultBranchBuilds.push(version)
      }
    }
  }

  roots.push(...retainDefaultBranchBuilds(defaultBranchBuilds, settings))
  return planParts(untaggedParts, roots, facts)
}
