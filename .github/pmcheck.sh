#!/bin/bash
# PortMaster's port checker, at the version this repo is used to
set -euo pipefail
sudo apt-get install -y -qq shellcheck binutils p7zip-full squashfs-tools >/dev/null || true
python3 -m venv "$RUNNER_TEMP/pmcheck"
"$RUNNER_TEMP/pmcheck/bin/pip" install -q "git+https://github.com/PortsMaster/pmcheck@$(cat "$(dirname "$0")/../tools/pmcheck.version")"
echo "PMCHECK=$RUNNER_TEMP/pmcheck/bin/pmcheck" >> "$GITHUB_ENV"
