#!/usr/bin/env bash
#
# .zshrc loaded /etc/zsh/zshrc, which zsh has already loaded by then, so
# every terminal did that work twice. Skel no longer does; this takes the
# line out of a .zshrc made before that and puts in what skel has instead
# (the two things that relied on the second load). Only the line exactly as
# it was shipped: anything else there is the user's.
set -uo pipefail

echo "Load the shell's system configuration once instead of twice"

zshrc="${ZDOTDIR:-$HOME/.config/zsh}/.zshrc"
skel_zshrc=/etc/skel/.config/zsh/.zshrc

if [ ! -f "$zshrc" ]; then
    echo "  no .zshrc; nothing to change"
elif ! grep -qx 'source /etc/zsh/zshrc' "$zshrc"; then
    echo "  .zshrc does not load it a second time; leaving it alone"
elif [ ! -f "$skel_zshrc" ]; then
    echo "  $skel_zshrc is missing"
    exit 1
else
    # as skel carries it: from its first comment line to the closing brace
    block=$(awk '
        /^# zsh loads \/etc\/zsh\/zshrc by itself/ { f = 1 }
        f { print }
        f && /^}$/ { exit }' "$skel_zshrc")
    if [ -z "$block" ]; then
        echo "  the shipped .zshrc has no replacement"
        exit 1
    fi
    # .zshrc may be a link into a dotfiles repository: write through it
    zshrc=$(readlink -f -- "$zshrc")
    tmp=$(mktemp "${zshrc}.XXXXXX") || exit 1
    # through the environment, not -v, which processes backslash escapes
    BLOCK=$block awk '
        $0 == "source /etc/zsh/zshrc" { if (!done) print ENVIRON["BLOCK"]; done = 1; next }
        { print }' "$zshrc" >"$tmp" || { rm -f "$tmp"; exit 1; }
    chmod --reference="$zshrc" "$tmp" 2>/dev/null || true
    mv -- "$tmp" "$zshrc"
    echo "  .zshrc updated"
fi
