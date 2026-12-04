#!/bin/sh
set -eu
dir=$(CDPATH='' cd -P "$(dirname "$0")" && pwd)
case "$(uname -m)" in
    aarch64) exec "$dir/launchers/linux-arm64" "$@" ;;
    x86_64) exec "$dir/launchers/linux-amd64" "$@" ;;
esac
exit 1
