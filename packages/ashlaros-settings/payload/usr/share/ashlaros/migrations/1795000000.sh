#!/usr/bin/env bash
#
# Orca's window gets an icon in its workspace name. sworkstyle matches
# app_id, class and title, and Orca reports app_id "orca-ide", which
# neither upstream's compiled table nor a config made before skel carried
# the entry maps - so the workspace shows the fallback until this runs.
# Same shape as 1794951429.
set -uo pipefail

echo "Show an icon for the Orca window"

config="$HOME/.config/sworkstyle/config.toml"

if [ ! -f "$config" ]; then
    echo "  no sworkstyle config; sworkstyle uses its defaults"
elif grep -q "^[[:space:]]*['\"]orca-ide['\"][[:space:]]*=" "$config"; then
    echo "  sworkstyle already has an orca-ide entry"
elif ! grep -q '^\[matching\]' "$config"; then
    echo "  no [matching] table; not guessing where the entry belongs"
else
    # md-fish (U+F023A) as its UTF-8 bytes, so this file stays ASCII
    tmp=$(mktemp "${config}.XXXXXX") || exit 1
    awk -v line="'orca-ide' = '"$'\xf3\xb0\x88\xba'"'" \
        '{ print } /^\[matching\]/ { print line }' "$config" >"$tmp" ||
        { rm -f "$tmp"; exit 1; }
    chmod --reference="$config" "$tmp" 2>/dev/null || true
    mv -- "$tmp" "$config"
    echo "  added orca-ide under [matching]"
fi
