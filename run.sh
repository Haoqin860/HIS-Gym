#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
umask 077
export TZ=Asia/Shanghai
export PYTHONDONTWRITEBYTECODE=1
export TOKENIZERS_PARALLELISM=false
exec python3 -u -m native_ext.profile_material
