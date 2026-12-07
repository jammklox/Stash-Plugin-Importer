#!/bin/bash
# Builds a Stash plugin source (index.yml + one zip per plugin) into $1 (default _site).
# Follows the layout of the official stashapp/plugins-repo-template.
set -euo pipefail

outdir="${1:-_site}"
rm -rf "$outdir"
mkdir -p "$outdir"
: > "$outdir/index.yml"

build_plugin() {
    local manifest="$1"
    local dir plugin_id commit updated zipfile name description version
    dir=$(dirname "$manifest")
    plugin_id=$(basename "$manifest" .yml)
    echo "Processing $plugin_id"

    commit=$(git log -n 1 --pretty=format:%h -- "$dir")
    updated=$(TZ=UTC0 git log -n 1 --date="format-local:%F %T" --pretty=format:%ad -- "$dir")
    zipfile=$(realpath "$outdir")/"$plugin_id.zip"

    python3 - "$dir" "$zipfile" <<'PY'
import os, sys, zipfile
src, dst = sys.argv[1], sys.argv[2]
with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as z:
    for base, dirs, files in os.walk(src):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        for name in sorted(files):
            if name.endswith(".pyc"):
                continue
            path = os.path.join(base, name)
            z.write(path, os.path.relpath(path, src))
PY

    field() { grep "^$1:" "$manifest" | head -n 1 | cut -d' ' -f2- | sed -e 's/\r//' -e 's/^"\(.*\)"$/\1/'; }
    name=$(field name)
    description=$(field description)
    version="$(field version)-$commit"

    cat >> "$outdir/index.yml" <<EOF
- id: $plugin_id
  name: $name
  metadata:
    description: $description
  version: $version
  date: $updated
  path: $plugin_id.zip
  sha256: $(sha256sum "$zipfile" | cut -d' ' -f1)

EOF
}

find ./plugins -mindepth 2 -maxdepth 2 -name "*.yml" | sort | while read -r manifest; do
    build_plugin "$manifest"
done
