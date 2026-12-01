#!/bin/sh
set -eu

if [ "$#" -ne 1 ]; then
    echo "Usage: $0 OWNER/REPO" >&2
    exit 2
fi

gh label create release:patch --repo "$1" --force --color 1D76DB --description 'Compatible fix or maintenance to the shipped image'
gh label create release:minor --repo "$1" --force --color 0E8A16 --description 'Backward-compatible feature in the shipped image'
gh label create release:major --repo "$1" --force --color B60205 --description 'Breaking change to the shipped image'
gh label create release:review --repo "$1" --force --color FBCA04 --description 'Replace with a release level after compatibility review'
