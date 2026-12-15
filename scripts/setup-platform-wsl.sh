#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "$0")/.."
factor_python=${FACTOR_PLATFORM_PYTHON:-"$HOME/miniforge3/envs/lp001py310/bin/python"}
cairn_python=${CAIRN_PLATFORM_PYTHON:-"$HOME/miniforge3/bin/python"}
cairn_rev=8e7e0ea67552383851dfcabfba0c4e9c8d007878
cairn_dir=artifacts/cache/platform/cairn

if [[ $(findmnt -n -o FSTYPE -T .) != ext4 ]]; then
    echo "Run inside Ubuntu from the WSL Linux filesystem (ext4)." >&2
    exit 1
fi

"$factor_python" -m venv .venv/factor-platform
"$cairn_python" -m venv .venv/cairn-platform
.venv/factor-platform/bin/python -m pip install -r configs/platform-requirements.txt
.venv/factor-platform/bin/python -m pip check
mkdir -p "$(dirname "$cairn_dir")"
if [[ ! -d "$cairn_dir/.git" ]]; then
    git clone https://github.com/oritera/Cairn.git "$cairn_dir"
fi
git -C "$cairn_dir" checkout --detach "$cairn_rev"
.venv/cairn-platform/bin/python -m pip install -r configs/cairn-platform-requirements.txt
.venv/cairn-platform/bin/python -m pip install --no-deps "$cairn_dir/cairn"
.venv/cairn-platform/bin/python -m pip check
