#!/usr/bin/env bash
set -eo pipefail

platforms=$PLATFORMS
push=true
[[ $PUSH == false ]] && push=false
if [[ $EVENT == pull_request || ( $REF_TYPE == branch && $REF_NAME != "$DEFAULT_BRANCH" ) ]]; then
  platforms=${PR_PLATFORMS:-$PLATFORMS}
fi
if [[ $EVENT == pull_request ]]; then
  # A fork's pull request gets a read-only token: build without pushing.
  [[ $HEAD_REPO == "$GITHUB_REPOSITORY" ]] || push=false
fi
if [[ $LOAD == true ]]; then
  push=false
  if [[ $platforms == *,* ]]; then
    echo "::error::load needs one platform, not \"$platforms\". Set platforms (and pr-platforms) to one."
    exit 1
  fi
fi
branch_tag=
preview=false
if [[ $REF_TYPE == branch && $EVENT != pull_request && $REF_NAME == "$DEFAULT_BRANCH" ]]; then
  branch_tag=$(printf '%s' "$REF_NAME" | tr -c 'A-Za-z0-9_.-' '-' | sed 's/^[.-]*//' | cut -c1-128)
  if [[ $push == true ]]; then
    aliases=("$branch_tag")
    [[ $LATEST != main ]] || aliases+=(latest)
    advance=$("$PYTHON" "$GITHUB_ACTION_PATH/../../scripts/image_tags.py" advance "$IMAGE" "$(git rev-parse HEAD)" "$REF_NAME" "${aliases[@]}")
    [[ $advance == true ]] || branch_tag=
  fi
elif [[ $REF_TYPE != tag ]]; then
  preview=true
fi
{
  echo "branch-tag=$branch_tag"
  echo "preview=$preview"
  echo "platforms=$platforms"
  echo "push=$push"
} >> "$GITHUB_OUTPUT"
