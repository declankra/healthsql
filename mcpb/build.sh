#!/bin/sh
# Builds the bundle that Claude Desktop installs with a double-click: the command, a manifest and an icon.
#   mcpb/build.sh [out.mcpb]
# It needs npx: the official packer also checks the manifest.
set -eu
cd "$(dirname "$0")/.."
out="${1:-dist/healthsql.mcpb}"
stage="$(mktemp -d)"
cp healthsql.py LICENSE mcpb/manifest.json mcpb/pyproject.toml mcpb/server.py mcpb/icon.png "$stage/"
mkdir -p "$(dirname "$out")"
npx -y @anthropic-ai/mcpb@2.1.2 pack "$stage" "$out"
