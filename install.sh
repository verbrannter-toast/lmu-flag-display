#!/usr/bin/env bash
# Installs the lmu-socket plugin (by pitpipe) into Le Mans Ultimate and enables it.
# The DLL is downloaded from the author's GitLab releases, it is not part of this repo.
#
# Usage:
#   ./install.sh                         # find LMU in your Steam libraries
#   ./install.sh "/path/to/Le Mans Ultimate"

set -euo pipefail

RELEASE_URL="https://gitlab.com/pitpipe/lmu-socket/-/releases/permalink/latest/downloads"
DLL_NAME="LeMansUltimateTelemetryPlugin.dll"

die() { echo "Error: $*" >&2; exit 1; }

# --- Find the game folder ----------------------------------------------------
find_lmu() {
    local vdf lib
    for vdf in "$HOME/.local/share/Steam/steamapps/libraryfolders.vdf" \
               "$HOME/.steam/steam/steamapps/libraryfolders.vdf" \
               "$HOME/.var/app/com.valvesoftware.Steam/.local/share/Steam/steamapps/libraryfolders.vdf"; do
        [[ -f "$vdf" ]] || continue
        while IFS= read -r lib; do
            if [[ -d "$lib/steamapps/common/Le Mans Ultimate" ]]; then
                echo "$lib/steamapps/common/Le Mans Ultimate"
                return 0
            fi
        done < <(grep '"path"' "$vdf" | sed -E 's/.*"path"[[:space:]]*"([^"]+)".*/\1/')
    done
    return 1
}

LMU="${1:-}"
if [[ -z "$LMU" ]]; then
    LMU="$(find_lmu)" || die "Le Mans Ultimate not found. Pass its folder: ./install.sh \"/path/to/Le Mans Ultimate\""
fi
[[ -d "$LMU" ]] || die "Folder not found: $LMU"
echo "Le Mans Ultimate: $LMU"

if pgrep -f "Le Mans Ultimate.exe" > /dev/null; then
    die "Le Mans Ultimate is running. Close it first, it overwrites the plugin settings on exit."
fi

command -v curl > /dev/null || die "curl is missing"
command -v python3 > /dev/null || die "python3 is missing"

# --- Download -----------------------------------------------------------------
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

echo "Downloading $DLL_NAME (latest release) ..."
curl -fsSL -o "$TMP/$DLL_NAME" "$RELEASE_URL/$DLL_NAME" || die "Download failed"

# A Windows DLL starts with "MZ"; anything else is probably an error page
[[ "$(head -c 2 "$TMP/$DLL_NAME")" == "MZ" ]] || die "Downloaded file is not a DLL"

if curl -fsSL -o "$TMP/SHA256SUMS" "$RELEASE_URL/SHA256SUMS" 2> /dev/null; then
    expected="$(grep "$DLL_NAME" "$TMP/SHA256SUMS" | awk '{print $1}')"
    actual="$(sha256sum "$TMP/$DLL_NAME" | awk '{print $1}')"
    [[ -n "$expected" ]] || die "SHA256SUMS has no entry for $DLL_NAME"
    [[ "$expected" == "$actual" ]] || die "Checksum mismatch, not installing"
    echo "Checksum OK"
else
    echo "Warning: no SHA256SUMS found for this release, skipping checksum check"
fi

# --- Install -----------------------------------------------------------------
mkdir -p "$LMU/Plugins"
cp "$TMP/$DLL_NAME" "$LMU/Plugins/$DLL_NAME"
echo "Installed to $LMU/Plugins/"

# --- Enable in CustomPluginVariables.JSON ------------------------------------
CFG="$LMU/UserData/player/CustomPluginVariables.JSON"
mkdir -p "$(dirname "$CFG")"
[[ -f "$CFG" ]] && cp "$CFG" "$CFG.bak"

python3 - "$CFG" "$DLL_NAME" <<'EOF'
import json, os, sys
path, dll = sys.argv[1], sys.argv[2]

merged = {}
if os.path.exists(path):
    text = open(path).read()
    dec, pos = json.JSONDecoder(), 0
    # Also repairs files with several objects in a row
    while pos < len(text):
        while pos < len(text) and text[pos].isspace():
            pos += 1
        if pos >= len(text):
            break
        obj, pos = dec.raw_decode(text, pos)
        merged.update(obj)

section = merged.setdefault(dll, {})
section[" Enabled"] = 1
section["scoring"] = 1
section.setdefault("telemetry", 0)
section.setdefault("debug", 0)
section.setdefault("broadcast", 0)

with open(path, "w") as f:
    json.dump(merged, f, indent=2)
print("Plugin enabled in", os.path.basename(path))
EOF

echo
echo "Done. In LMU, make sure Settings > Gameplay > Enable Plugins is on."
