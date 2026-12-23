#!/bin/bash
# Install the aarch64 desktop into /work/root without running any of it.
set -euo pipefail
root=/work/root
# Arch Linux ARM's package signing key, pinned as in image/build-image.sh
alarm=68B3537F39A313B3E574D06777193F152BDBE6A6

keys=/work/keys
rm -rf "$keys"
install -d -m 700 "$keys"
pacman-key --gpgdir "$keys" --init 2>/dev/null
# Their published keyring, of which only the pinned key is taken: where it
# comes from does not matter when the fingerprint decides.
curl -fsSL https://raw.githubusercontent.com/archlinuxarm/archlinuxarm-keyring/master/archlinuxarm.gpg -o /tmp/alarm.gpg
export GNUPGHOME=/tmp/gnupg
install -d -m 700 "$GNUPGHOME"
gpg --batch --quiet --import /tmp/alarm.gpg
gpg --batch --armor --export "$alarm" >/tmp/alarm.asc
[[ -s /tmp/alarm.asc ]] || { echo "the pinned key is not in Arch Linux ARM's keyring" >&2; exit 1; }
pacman-key --gpgdir "$keys" --add /tmp/alarm.asc
pacman-key --gpgdir "$keys" --add /ashlaros.asc
ours=$(gpg --show-keys --with-colons /ashlaros.asc | awk -F: '/^fpr:/{print $10; exit}')
for key in "$alarm" "$ours"; do pacman-key --gpgdir "$keys" --lsign-key "$key"; done

cat >/tmp/pacman.conf <<EOF
[options]
Architecture = aarch64
SigLevel = Required DatabaseOptional
GPGDir = $keys
DisableSandbox
ParallelDownloads = 8
[ashlaros]
Server = https://ashlaros.download/packages/aarch64
$(for repo in core extra alarm aur; do printf '[%s]\nServer = http://mirror.archlinuxarm.org/aarch64/%s\n' "$repo" "$repo"; done)
EOF

mkdir -p "$root/var/lib/pacman" /work/packages /tmp/no-hooks
# no scriptlets and no hooks: both would run aarch64 programs. disk.sh does
# the few that matter with this machine's own tools.
pacman --config /tmp/pacman.conf --root "$root" --dbpath "$root/var/lib/pacman" \
    --cachedir /work/packages --hookdir /tmp/no-hooks \
    -Syu --noconfirm --needed --noscriptlet --noprogressbar \
    base diffutils ashlaros-settings ashlaros-branding ashlaros-release
