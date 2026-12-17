#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if [ "$(uname -s)" != "Darwin" ]; then
  echo "This script builds the Mac app and only runs on macOS." >&2
  exit 1
fi

case "$(uname -m)" in
  x86_64) BUILD_ARCH="x64" ;;
  arm64)  BUILD_ARCH="arm64" ;;
  *) echo "Can't build for $(uname -m): only x86_64 and arm64." >&2; exit 1 ;;
esac

[ -d node_modules ] || npm ci --no-audit --no-fund

echo "==> Running the tests"
npm test

echo "==> Building the disk image and zip for $BUILD_ARCH"
npx electron-builder --mac dmg zip "--$BUILD_ARCH"

DMG="$(ls -t release/starfire-*.dmg 2>/dev/null | head -1 || true)"
ZIP="$(ls -t release/starfire-*-mac.zip 2>/dev/null | head -1 || true)"

echo
if [ -n "$DMG" ]; then
  echo "Done."
  echo "  $DMG ($(du -h "$DMG" | cut -f1))"
  [ -z "$ZIP" ] || echo "  $ZIP ($(du -h "$ZIP" | cut -f1))"
else
  echo "No disk image was produced." >&2
  exit 1
fi
