#!/usr/bin/env bash
set -euo pipefail

export DEFAULT_BRANCH=trunk PLATFORMS=linux/amd64,linux/arm64 PR_PLATFORMS=linux/amd64
export GITHUB_REPOSITORY=owner/repo PUSH=false LOAD=false
export GITHUB_OUTPUT
GITHUB_OUTPUT=$(mktemp)
trap 'rm -f "$GITHUB_OUTPUT"' EXIT

check() {
  : > "$GITHUB_OUTPUT"
  EVENT=$1 REF_TYPE=$2 REF_NAME=$3 bash "$(dirname "$0")/../plan.sh"
  grep -Fx "platforms=$4" "$GITHUB_OUTPUT"
  grep -Fx "push=$5" "$GITHUB_OUTPUT"
}

check push branch trunk "$PLATFORMS" false
check push tag v1.2.3 "$PLATFORMS" false
check push branch renovate/deps "$PR_PLATFORMS" false
check workflow_dispatch branch feature "$PR_PLATFORMS" false
PR_PLATFORMS='' check push branch feature "$PLATFORMS" false
PUSH=auto check push branch renovate/deps "$PR_PLATFORMS" true
PUSH=auto HEAD_REPO=fork/repo check pull_request branch 1/merge "$PR_PLATFORMS" false
