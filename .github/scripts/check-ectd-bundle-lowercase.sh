#!/usr/bin/env bash
set -euo pipefail

export LC_ALL=C.UTF-8
bundle=${1:?Bundle directory is required}
find "$bundle" -path "$bundle/.git" -prune -o \
  \( -type f \( -name 'README*' -o -name '*.Rproj' \) \) -o \
  -name '*[[:upper:]]*' -print0 | {
    invalid=0
    while IFS= read -r -d '' path; do
      printf 'Non-lowercase bundle path: %s\n' "$path"
      invalid=1
    done
    exit "$invalid"
  }
