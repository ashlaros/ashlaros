#!/bin/bash
# Turn /work/root into the disk the browser machine boots.
set -euo pipefail
root=/work/root
desktop=$root/usr/share/sway

# --- what the skipped scriptlets and hooks would have done
systemd-sysusers --root="$root" 2>/dev/null
glib-compile-schemas "$root/usr/share/glib-2.0/schemas" 2>/dev/null
update-mime-database "$root/usr/share/mime" 2>/dev/null
update-desktop-database "$root/usr/share/applications" 2>/dev/null
for icons in Papirus Papirus-Dark hicolor; do
    gtk-update-icon-cache -qtf "$root/usr/share/icons/$icons" 2>/dev/null
done
# without these, fontconfig ignores the fonts the theme picks for the user
for conf in "$root"/usr/share/fontconfig/conf.default/*; do
    ln -sf "${conf#"$root"}" "$root/etc/fonts/conf.d/"
done

# --- the program that shows sway on the page
protocol=/usr/share/wlr-protocols/unstable/wlr-screencopy-unstable-v1.xml
wayland-scanner client-header "$protocol" /tmp/wlr-screencopy-client.h
wayland-scanner private-code "$protocol" /tmp/wlr-screencopy.c
aarch64-linux-gnu-gcc -O2 -Wall --sysroot="$root" -B"$root/usr/lib" -isystem "$root/usr/include" -I/tmp \
    -o "$root/usr/local/bin/ashlar-screen" /browser/guest/ashlar-screen.c /tmp/wlr-screencopy.c -lwayland-client

aarch64-linux-gnu-gcc -O2 -Wall --sysroot="$root" -B"$root/usr/lib" -isystem "$root/usr/include" \
    -o "$root/usr/local/bin/ashlar-shell" /browser/guest/ashlar-shell.c

# --- the session
install -Dm755 /browser/guest/kw-init "$root/usr/local/sbin/kw-init"
install -Dm755 /browser/guest/ashlar-session "$root/usr/local/bin/ashlar-session"
echo ashlaros >"$root/etc/hostname"
echo ashlaros >"$root/usr/lib/kw-distro"
echo "ashlaros-$(date +%Y%m%d%H%M%S)" >"$root/usr/lib/kw-image"
rm -f "$root/etc/machine-id"

# Most autostarts talk to hardware, systemd or the network, none of which is
# here. The wallpaper is the one that has something to show.
printf 'exec_always {\n    $apply_background\n}\n' \
    >"$root/etc/sway/config.d/99-autostart-applications.conf"

rm -rf "$root/home/ashlar"
grep -q '^ashlar:' "$root/etc/passwd" ||
    useradd -P "$root" -u 1000 -G video,input,audio,wheel -s /bin/zsh ashlar
cp -a "$root/etc/skel" "$root/home/ashlar"
mkdir -p "$root/home/ashlar"/{.local,.cache,.config/waybar}
# how a shell started ahead of time (ashlar-shell) draws itself afresh
cat >>"$root/home/ashlar/.config/zsh/.zshrc" <<'EOF'

if [[ -n $ASHLAR_SPARE ]]; then
    unset ASHLAR_SPARE
    TRAPUSR1() { print -n '\e[H\e[2J'; zle && zle reset-prompt }
fi
EOF
# a shell costs a second or more of an emulated processor: parse it here once
find "$root/etc/zsh" "$root/usr/share/zsh/plugins" "$root/usr/share/fzf" "$root/home/ashlar/.config/zsh" \
    \( -name '*.zsh' -o -name zshrc -o -name .zshrc \) \
    -exec zsh -fc 'for f; do zcompile -R "$f"; done' zsh {} +
touch "$root/home/ashlar/.local/help_disabled"
# bluetooth takes the whole bar down where there is no bluetooth stack: see
# screenshots/session.sh
python3 - "$desktop/templates/waybar/config.jsonc" "$root/home/ashlar/.config/waybar/config.jsonc" <<'EOF'
import json, re, sys
config = json.loads(re.sub(r'^\s*//.*$', '', open(sys.argv[1]).read(), flags=re.M))
for bar in config if isinstance(config, list) else [config]:
    lists = [bar[s] for s in ('modules-left', 'modules-center', 'modules-right') if s in bar]
    lists += [v['modules'] for k, v in bar.items() if k.startswith('group/') and 'modules' in v]
    for modules in lists:
        modules[:] = [m for m in modules if m not in ('bluetooth', 'network')]
json.dump(config, open(sys.argv[2], 'w'), indent=2)
EOF
chown -R 1000:1000 "$root/home/ashlar"

# --- pack it
#
# The page fetches the disk in pieces as the machine reads it, so what a visit
# reads comes first and in the order it is read: one stretch to download
# instead of hundreds of places. trace.mjs records that list.
#
# mkfs.erofs has no option for that which survives compression. It does store
# a file where it first meets it, so these get a second name in a directory
# that sorts before every other.
hot=/browser/hot-files
[[ -f $hot ]] || hot=/dev/null
rm -rf "$root/.first"
mkdir "$root/.first"
n=10000
while read -r file; do
    # files after this line are kept together but not fetched ahead
    [[ $file == "# later"* ]] && later=$n
    [[ -f $root/$file ]] && ln "$root/$file" "$root/.first/$((n++))"
done <$hot
ahead=$((${later:-$n} - 10000))

skip='boot|usr/include|usr/bin/(mise|bluetuith)|usr/lib/(firmware|modules|perl5)'
skip+='|usr/share/(man|doc|gtk-doc|info|gir-1.0|tessdata|locale|perl5|qt/doc)'
skip+='|usr/share/icons/(HighContrast|AdwaitaLegacy|Papirus[^/]*/(64x64|84x84|96x96|128x128))'
skip+='|usr/share/fonts/TTF/JetBrainsMono(NL|NerdFontPropo).*'
skip+='|var/cache/pacman|usr/lib/.*\.a'

image=/work/out/desktop.erofs
# FAST=1 while working on it: larger, and done in seconds
pack=("-zzstd,level=12" "-C131072")
[[ -z ${FAST:-} ]] || pack=(-zlz4 "-C65536")
rm -f "$image"
# --MZ and no inline data: every look at a file or directory reads the index,
# which otherwise lies in crumbs between the files all over the disk
mkfs.erofs --quiet -L kwroot "${pack[@]}" --workers=10 --MZ -Enoinline_data \
    --exclude-regex="^($skip)\$" "$image" "$root"
python3 /browser/ahead.py "$image" "$ahead" "$(<"$root/usr/lib/kw-image")"
sha256sum "$image" | cut -d' ' -f1 >/work/out/desktop.sha256
chmod a+r /work/out/*
