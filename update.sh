#!/usr/bin/env bash
# Filmajánló – automatikus frissítés indításkor (Linux/macOS). A filmajanlo.sh hívja.
# Újabb GitHub-verzió esetén letölti és telepíti; a .env és a data/ megmarad. Internet nélkül kihagyja.
REPO="olioe01/MovieRecommendation"
BRANCH="main"
APP_DIR="$(cd "$(dirname "$0")" && pwd)"

local_v="$(tr -d '[:space:]' < "$APP_DIR/VERSION" 2>/dev/null || echo 0)"
remote_v="$(curl -fsS --max-time 8 "https://raw.githubusercontent.com/$REPO/$BRANCH/VERSION" 2>/dev/null | tr -d '[:space:]')"
[ -z "$remote_v" ] && { echo "Frissítés keresése kihagyva (nincs internet)."; exit 0; }
newest="$(printf '%s\n%s\n' "$local_v" "$remote_v" | sort -V | tail -1)"
[ "$newest" = "$local_v" ] && exit 0

echo "Új verzió: $local_v -> $remote_v, frissítés..."
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
if curl -fsSL --max-time 120 "https://github.com/$REPO/archive/refs/heads/$BRANCH.tar.gz" | tar -xz -C "$TMP"; then
  old_req="$(cksum < "$APP_DIR/requirements.txt" 2>/dev/null)"
  src="$(find "$TMP" -mindepth 1 -maxdepth 1 -type d | head -1)"
  (cd "$src" && rm -rf .env data .venv && cp -R . "$APP_DIR"/)
  if [ "$(cksum < "$APP_DIR/requirements.txt")" != "$old_req" ]; then
    echo "Új csomagok telepítése..."
    "$APP_DIR/.venv/bin/python" -m pip install -r "$APP_DIR/requirements.txt" --disable-pip-version-check -q
  fi
  echo "Frissítve: $remote_v"
else
  echo "A frissítés nem sikerült, a jelenlegi verzió indul."
fi
exit 0
