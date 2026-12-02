#!/usr/bin/env sh
set -eu

METHOD="${1:-pipx}"
SOURCE="${2:-}"

if [ -z "$SOURCE" ]; then
  script_dir=$(CDPATH='' cd -P "$(dirname "$0")" && pwd)
  set -- "$script_dir"/paperflow-*.whl
  if [ "$#" = 1 ] && [ -f "$1" ]; then
    SOURCE=$1
  elif [ -f "$script_dir/../pyproject.toml" ] && [ -d "$script_dir/../src/paperflow" ]; then
    SOURCE="$script_dir/.."
  else
    echo 'Expected one PaperFlow wheel next to install.sh. Extract the complete bundle or pass its wheel as the second argument.' >&2
    exit 1
  fi
fi

python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else "Python 3.11+ required")'
case "$METHOD" in
  pipx) pipx install "$SOURCE" ;;
  uv) uv tool install "$SOURCE" ;;
  pip) python3 -m pip install "$SOURCE" ;;
  *) echo "Usage: install.sh [pipx|uv|pip] [source]" >&2; exit 2 ;;
esac
if [ "$METHOD" = pip ]; then
  paperflow="$(python3 -c 'import sysconfig; print(sysconfig.get_path("scripts"))')/paperflow"
else
  paperflow=$(command -v paperflow) || {
    echo "Add the selected tool's bin directory to PATH, then run paperflow --version." >&2
    exit 1
  }
fi
"$paperflow" --version
"$paperflow" --help >/dev/null
echo 'Existing Vault: paperflow workspace onboard --vault "/path/to/Vault"'
echo 'New Vault: open the PaperFlow setup wizard in Obsidian.'
