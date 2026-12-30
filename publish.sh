#!/bin/bash
# Publish Inner Atlas at https://berardinobarile.it/inner-atlas/
# The domain belongs to the GitHub Pages site of BerardinoB/berardinobarile-site, so the page is
# copied into the inner-atlas/ folder of that site's checkout and pushed there.
# This repo (BerardinoB/inner-atlas) stays the source; its own Pages only redirect (gh-pages branch).
# Usage: bash publish.sh "commit message"
set -euo pipefail
SRC="$(cd "$(dirname "$0")" && pwd)"
SITE="$SRC/../animated_website/.tmp/pages-site"
MSG="${1:-Inner Atlas update}"
GIT=(git -c http.postBuffer=524288000 -c http.version=HTTP/1.1 -c "credential.helper=!gh auth git-credential")

cd "$SITE"
[ "$(cat CNAME)" = "berardinobarile.it" ] || { echo "ERROR: $SITE is not the berardinobarile.it checkout"; exit 1; }
"${GIT[@]}" pull -q --rebase --autostash origin main
mkdir -p inner-atlas
# --delete only inside inner-atlas/, never the rest of the site
rsync -a --delete --exclude .git --exclude .tmp --exclude .gitignore --exclude README.md \
  --exclude publish.sh --exclude redirect --exclude editor "$SRC/" "$SITE/inner-atlas/"
git add inner-atlas sitemap.xml
if git diff --cached --quiet; then echo "OK: nothing to publish"; exit 0; fi
git commit -q -m "$MSG"
"${GIT[@]}" push -q origin main
echo "OK: pushed; live at https://berardinobarile.it/inner-atlas/ in about a minute"
