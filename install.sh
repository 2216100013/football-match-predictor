#!/usr/bin/env sh
set -eu

REPO="${1:-https://github.com/2216100013/football-match-predictor.git}"
DEST="$HOME/.dsh/skills/football-match-predictor"

if [ -f "$DEST/SKILL.md" ]; then
  echo "Already installed at $DEST"
  echo "Update with: git -C \"$DEST\" pull"
  exit 0
fi

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
if [ -f "$SCRIPT_DIR/SKILL.md" ]; then
  mkdir -p "$DEST"
  cp "$SCRIPT_DIR/SKILL.md" "$DEST/SKILL.md"
  cp -R "$SCRIPT_DIR/scripts" "$DEST/scripts"
  cp "$SCRIPT_DIR/README.md" "$DEST/README.md"
  echo "Installed from local folder to $DEST"
else
  mkdir -p "$(dirname "$DEST")"
  git clone "$REPO" "$DEST"
  echo "Installed from $REPO to $DEST"
fi

echo "Restart DSH or open a new session; the skill is named 'football-match-predictor'."
