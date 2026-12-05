#!/usr/bin/env bash
# Install the pinned standards tools into a user-space prefix. No root, no system packages.
# Versions: tools.lock.json; exact hash-locked trees: lock/requirements.txt (pip) and lock/package-lock.json (npm).
# Usage: install-tools.sh [PREFIX]   (default /srv/zerone/work/tools/standards; CI passes $RUNNER_TEMP/zstd-tools)
# Then: export PATH="$PREFIX/bin:$PATH"
set -euo pipefail
PREFIX="${1:-/srv/zerone/work/tools/standards}"
LOCK="$(cd "$(dirname "$0")" && pwd)/tools.lock.json"
mkdir -p "$PREFIX/bin" "$PREFIX/dl" "$PREFIX/node"

HERE="$(dirname "$LOCK")"
python3 -m venv "$PREFIX/py"
# every Python package (transitive included) pinned by version AND sha256: lock/requirements.txt
"$PREFIX/py/bin/pip" install -q --disable-pip-version-check --require-hashes --no-deps -r "$HERE/lock/requirements.txt"
for t in ruff vulture semgrep pysemgrep pre-commit; do ln -sf "$PREFIX/py/bin/$t" "$PREFIX/bin/$t"; done

# npm: exact tree from lock/package-lock.json (integrity sha512 for every package); npm ci refuses any mismatch
cp "$HERE/lock/package.json" "$HERE/lock/package-lock.json" "$PREFIX/node/"
(cd "$PREFIX/node" && npm ci --silent --no-audit --no-fund >/dev/null)
for t in knip jscpd stylelint ast-grep; do ln -sf "$PREFIX/node/node_modules/.bin/$t" "$PREFIX/bin/$t"; done

fetch() {  # name
  read -r url sum < <(python3 -c "import json,sys; b=json.load(open('$LOCK'))['binaries'][sys.argv[1]]; print(b['url'], b['sha256'])" "$1")
  f="$PREFIX/dl/$(basename "$url")"
  [ -f "$f" ] || curl -fsSL --retry 3 -o "$f" "$url"
  echo "$sum  $f" | sha256sum -c --quiet - || { echo "checksum mismatch for $1" >&2; exit 1; }
  echo "$f"
}
f=$(fetch actionlint); tar -xzf "$f" -C "$PREFIX/bin" actionlint
f=$(fetch gitleaks);   tar -xzf "$f" -C "$PREFIX/bin" gitleaks
f=$(fetch shellcheck); tar -xJf "$f" -C "$PREFIX/dl" && cp "$PREFIX/dl/shellcheck-v0.11.0/shellcheck" "$PREFIX/bin/shellcheck"

export PATH="$PREFIX/bin:$PATH"
ruff --version; vulture --version; semgrep --version; pre-commit --version
knip --version; jscpd --version; stylelint --version; ast-grep --version
actionlint -version | head -1; gitleaks version; shellcheck --version | sed -n 2p
