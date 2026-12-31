#!/bin/zsh
# Render the banners from marketing/banner.html: docs/screens/banner.jpg (README) and marketing/social.png (GitHub's link
# picture). They show docs/screens/image.jpg. The README's screens are taken from a server with results fit to publish,
# never from the owner's running app: tools/mac-capture/show.cjs in the design repository (docs/handbook, configuration page).
set -e
cd "$(dirname "$0")/.."
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
scripts/render.sh marketing/banner.html "$TMP/banner.png" 1600 900
sips -s format jpeg -s formatOptions 88 "$TMP/banner.png" --out docs/screens/banner.jpg > /dev/null
scripts/render.sh marketing/banner.html marketing/social.png 1280 640
echo "docs/screens/banner.jpg and marketing/social.png updated"
