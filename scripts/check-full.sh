#!/usr/bin/env bash

set -euo pipefail

repository_root="$(git rev-parse --show-toplevel && printf '.')"
repository_root="${repository_root%.}"
repository_root="${repository_root%$'\n'}"
CDPATH= cd "$repository_root"

scripts/check-fast.sh
.venv/bin/python scripts/_shared/h2h_dev_tools/git_environment.py \
    --repository "$repository_root" -- .venv/bin/python scripts/pytest-source.py --check-backend-pairs

.venv/bin/python scripts/_shared/h2h_dev_tools/offline_wheel.py \
    --repository "$repository_root" \
    --smoke-script scripts/check-installed-wheel.py
