#!/usr/bin/env bash
# Filmajánló – egysoros telepítő Linuxra és macOS-re.
#
#   curl -fsSL https://raw.githubusercontent.com/olioe01/MovieRecommendation/main/install.sh | bash
#
# Letölti a programot ide: ~/Filmajanlo (FILMAJANLO_DIR-rel módosítható), létrehozza a saját
# Python-környezetét, telepíti a csomagokat és az MI-modellt, majd elindítja (FILMAJANLO_NO_START=1: nem indítja).
# Újrafuttatva frissít; a beállítások (.env) és az adatok (data/) megmaradnak.
set -euo pipefail

REPO="olioe01/MovieRecommendation"
BRANCH="main"
APP_DIR="${FILMAJANLO_DIR:-$HOME/Filmajanlo}"

step() { printf '\n\033[36m==> %s\033[0m\n' "$1"; }
ok() { printf '    \033[32m%s\033[0m\n' "$1"; }
fail() { printf '\n\033[31mHiba: %s\033[0m\n' "$1" >&2; exit 1; }

printf '\033[31mFilmajánló telepítése\033[0m\n'

step "Python keresése…"
PYTHON=""
for candidate in python3.12 python3.11 python3.13 python3.10 python3; do
  if command -v "$candidate" >/dev/null 2>&1 &&
     "$candidate" -c 'import sys; sys.exit(0 if (3, 10) <= sys.version_info[:2] <= (3, 13) else 1)' 2>/dev/null; then
    PYTHON="$(command -v "$candidate")"; break
  fi
done
if [ -z "$PYTHON" ]; then
  if [ "$(uname)" = "Darwin" ]; then
    fail "Python 3.10–3.13 kell. Telepítés: brew install python@3.12 (vagy python.org), majd futtasd újra."
  fi
  fail "Python 3.10–3.13 kell. Telepítés pl.: sudo apt install python3 python3-venv, majd futtasd újra."
fi
ok "Python: $PYTHON ($("$PYTHON" --version))"

step "Program letöltése a GitHubról ($REPO)…"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
curl -fsSL "https://github.com/$REPO/archive/refs/heads/$BRANCH.tar.gz" | tar -xz -C "$TMP"
mkdir -p "$APP_DIR"
cp -R "$TMP"/*/. "$APP_DIR"/
ok "Helye: $APP_DIR"

if [ ! -x "$APP_DIR/.venv/bin/python" ]; then
  step "Saját Python-környezet létrehozása…"
  "$PYTHON" -m venv "$APP_DIR/.venv" ||
    fail "A venv nem jött létre. Debian/Ubuntu alatt: sudo apt install python3-venv"
fi
VPY="$APP_DIR/.venv/bin/python"

step "Csomagok telepítése (első alkalommal 3–6 perc)…"
"$VPY" -m pip install --upgrade pip --disable-pip-version-check -q
if [ "$(uname)" = "Darwin" ]; then
  "$VPY" -m pip install torch --disable-pip-version-check -q
else
  "$VPY" -m pip install torch --index-url https://download.pytorch.org/whl/cpu --disable-pip-version-check -q
fi
"$VPY" -m pip install -r "$APP_DIR/requirements.txt" --disable-pip-version-check -q
ok "Csomagok telepítve."

step "MI-modell letöltése (all-MiniLM-L6-v2, kb. 90 MB)…"
"$VPY" -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('all-MiniLM-L6-v2', device='cpu')" >/dev/null 2>&1 || true
ok "Modell kész."

[ -f "$APP_DIR/.env" ] || cp "$APP_DIR/.env.example" "$APP_DIR/.env"

cat > "$APP_DIR/filmajanlo.sh" <<'LAUNCH'
#!/usr/bin/env bash
cd "$(dirname "$0")"
[ -x ./update.sh ] && ./update.sh   # automatikus frissítés indításkor
URL="http://localhost:8501"
( sleep 6
  if command -v xdg-open >/dev/null 2>&1; then xdg-open "$URL" >/dev/null 2>&1
  elif command -v open >/dev/null 2>&1; then open "$URL"; fi ) &
echo "A Filmajánló fut: $URL  (leállítás: Ctrl+C)"
exec .venv/bin/python -m streamlit run app.py --server.port 8501
LAUNCH
chmod +x "$APP_DIR/filmajanlo.sh"

if [ "$(uname)" != "Darwin" ] && [ -d "$HOME/.local/share" ]; then
  mkdir -p "$HOME/.local/share/applications"
  cat > "$HOME/.local/share/applications/filmajanlo.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Filmajánló
Comment=Személyre szabott filmajánló
Exec=$APP_DIR/filmajanlo.sh
Terminal=true
Icon=applications-multimedia
DESKTOP
fi

printf '\n\033[32mKész!\033[0m Indítás később: %s/filmajanlo.sh  (vagy a menüben: Filmajánló)\n' "$APP_DIR"
if [ "${FILMAJANLO_NO_START:-0}" != "1" ]; then
  exec "$APP_DIR/filmajanlo.sh"
fi
