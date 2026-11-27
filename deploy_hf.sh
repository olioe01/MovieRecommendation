#!/usr/bin/env bash
# A weboldal feltöltése Hugging Face Spaces-re.  Használat:  HF_TOKEN=hf_... ./deploy_hf.sh felhasznalo/filmajanlo
set -euo pipefail
SPACE="${1:?Add meg a Space nevét, pl. felhasznalo/filmajanlo}"
: "${HF_TOKEN:?HF_TOKEN kell}"
ROOT="$(cd "$(dirname "$0")" && pwd)"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
git -C "$ROOT" archive HEAD | tar -x -C "$TMP"
rm -f "$TMP/shared_config.enc"     # a weboldal titkos környezeti változókból kapja a beállításokat
cat > "$TMP/README.md" <<'MD'
---
title: Filmajánló
emoji: 🎬
colorFrom: red
colorTo: gray
sdk: docker
app_port: 7860
pinned: false
---

Személyre szabott MI-filmajánló. Forráskód: https://github.com/olioe01/MovieRecommendation
MD
cd "$TMP"
git init -q -b main
git add -A
git -c user.name=deploy -c user.email=deploy@localhost commit -q -m "Telepítés: $(git -C "$ROOT" rev-parse --short HEAD)"
git push -q --force "https://user:${HF_TOKEN}@huggingface.co/spaces/${SPACE}" main
echo "Feltöltve: https://huggingface.co/spaces/${SPACE}"
