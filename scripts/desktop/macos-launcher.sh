#!/bin/sh
set -eu
dir=$(CDPATH='' cd -P "$(/usr/bin/dirname "$0")" && pwd)
case "$(/usr/bin/uname -m)" in
    arm64) exec "$dir/install-arm64" "$@" ;;
    x86_64) exec "$dir/install-amd64" "$@" ;;
esac
exit 1
