#!/usr/bin/env bash
# Install the repo's Hermes skill (docs/hermes/SKILL.md is the source of truth)
# into the Hermes profile. Backs up the live file first (timestamped copy next
# to it). Change HERMES_SKILL_PATH when the skill moves to a StockLens profile.
#   scripts/install-hermes-skill.sh           install (backup first)
#   scripts/install-hermes-skill.sh --check   read-only: exit 0 same, 1 differs, 3 not installed
set -euo pipefail

HERMES_SKILL_PATH="${HERMES_SKILL_PATH:-$HOME/.hermes/profiles/recipe/skills/productivity/stock-analyst/SKILL.md}"

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/docs/hermes/SKILL.md"
[ -f "$SRC" ] || { echo "missing $SRC" >&2; exit 1; }

if [ "${1:-}" = "--check" ]; then
  [ -f "$HERMES_SKILL_PATH" ] || { echo "not installed: $HERMES_SKILL_PATH"; exit 3; }
  if cmp -s "$SRC" "$HERMES_SKILL_PATH"; then echo "up to date"; exit 0; fi
  echo "differs from docs/hermes/SKILL.md: $HERMES_SKILL_PATH"; exit 1
fi

mkdir -p "$(dirname "$HERMES_SKILL_PATH")"
if [ -f "$HERMES_SKILL_PATH" ]; then
  if cmp -s "$SRC" "$HERMES_SKILL_PATH"; then
    echo "already up to date: $HERMES_SKILL_PATH"
    exit 0
  fi
  BACKUP="$HERMES_SKILL_PATH.bak-$(date -u +%Y%m%dT%H%M%SZ)"
  cp -p "$HERMES_SKILL_PATH" "$BACKUP"
  echo "backup:    $BACKUP"
fi
cp "$SRC" "$HERMES_SKILL_PATH.tmp.$$"
mv "$HERMES_SKILL_PATH.tmp.$$" "$HERMES_SKILL_PATH"
echo "installed: $HERMES_SKILL_PATH"
