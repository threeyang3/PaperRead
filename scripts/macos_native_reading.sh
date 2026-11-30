#!/usr/bin/env bash
# Verify the Windows-built distribution in both native Mac reading clients.
set -euo pipefail
if [[ "$(uname -s)" != Darwin || "${RUNNER_ENVIRONMENT:-}" != github-hosted ]]; then
  echo 'This check requires a dedicated GitHub-hosted macOS desktop.' >&2
  exit 1
fi
cd "$(dirname "$0")/.."
dist=$(cd "${1:-dist}" && pwd)
stage=$(mktemp -d)
zotero_volume="$stage/Zotero"
obsidian_volume="$stage/Obsidian"
mkdir "$zotero_volume" "$obsidian_volume"
cleanup() {
  for volume in "$obsidian_volume" "$zotero_volume"; do
    if [[ -d "$volume/Obsidian.app" || -d "$volume/Zotero.app" ]]; then
      hdiutil detach "$volume" -quiet || true
    fi
  done
}
trap cleanup EXIT

bundle=$(python - "$dist" "$stage" <<'PY'
import hashlib
import sys
from pathlib import Path
from zipfile import ZipFile

dist, stage = map(Path, sys.argv[1:])
archive, = dist.glob("PaperFlow-Offline-Installer-*.zip")
hashes = {}
for line in (dist / "SHA256SUMS").read_text().splitlines():
    digest, filename = line.split("  ", 1)
    hashes[filename] = digest
if hashlib.sha256(archive.read_bytes()).hexdigest() != hashes[archive.name]:
    raise SystemExit(f"Checksum mismatch for {archive.name}")
with ZipFile(archive) as package:
    package.extractall(stage)
print(stage / archive.stem)
PY
)
python -m venv "$stage/Reading environment"
source "$stage/Reading environment/bin/activate"
python -m pip install --require-hashes -r requirements/release-py312.txt
PIP_NO_INDEX=1 sh "$bundle/install.sh" pip
version=$(cat "$bundle/VERSION" | tr -d '\r\n')

mount_release() {
  local url=$1 digest=$2 volume=$3
  curl --fail --silent --show-error --location --retry 2 "$url" --output "$volume.dmg"
  printf '%s  %s\n' "$digest" "$volume.dmg" | shasum -a 256 -c -
  hdiutil attach "$volume.dmg" -readonly -nobrowse -mountpoint "$volume" -quiet
}
mount_release 'https://download.zotero.org/client/release/10.0.8/Zotero-10.0.8.dmg' \
  bf6192a0745ae67efbb7ff4e7f1953d8b78f5eed7083f4eefa12b762ecddcabe "$zotero_volume"
mount_release 'https://github.com/obsidianmd/obsidian-releases/releases/download/v1.15.1/Obsidian-1.15.1.dmg' \
  e05c7e3e2262b14c965bb246dcb74a30fc9098bd669e42957c4d9f788d04fdf4 "$obsidian_volume"

mkdir -p var
profile=$(mktemp -d "$PWD/var/native-mac-XXXXXX")
zotero_app="$zotero_volume/Zotero.app/Contents"
executable=$(/usr/libexec/PlistBuddy -c 'Print :CFBundleExecutable' "$zotero_app/Info.plist")
python scripts/zotero_native_e2e.py --launch --profile-path "$profile" \
  --zotero "$zotero_app/MacOS/$executable" --xpi "$bundle/clients/PaperFlow-Zotero-$version.xpi" \
  --wait-seconds 180
python scripts/obsidian_native_smoke.py --app "$obsidian_volume/Obsidian.app" \
  --profile-path "$profile" --plugin-zip "$bundle/clients/PaperFlow-Obsidian-$version.zip"
