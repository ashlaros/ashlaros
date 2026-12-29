#!/usr/bin/env bash
# Front end for the VM harness. Keeps the working directory, the image and
# the container name in one place so a session does not reinvent them.
#
#   run.sh fetch [version]   download an ISO into the workspace
#   run.sh install           boot the ISO and drive the installer
#   run.sh install-start     boot the ISO and stop at the first screen
#   run.sh live-desktop      boot the ISO's default entry, the desktop, and
#                            open the installer from its launcher
#   run.sh collect-timing    per-phase install timings off the live ISO
#   run.sh wait-installed [s]  wait for the installed system to reach sway
#   run.sh boot              boot the installed disk
#   run.sh shot <name>       screenshot the framebuffer, as PNG
#   run.sh film <name> [n] [gap]  sample the framebuffer repeatedly, for
#                            anything that moves faster than a single shot
#   run.sh run '<cmd>' <name>  type a command on the guest, screenshot it
#   run.sh de '<cmd>' <name>   the same, on an installed (de keymap) guest
#   run.sh stop              kill the VM
#   run.sh clean             remove the workspace entirely
#
# WORKSPACE defaults to /tmp/ashlaros-vm and holds the ISO, the target
# disk, the firmware vars and out/.
set -euo pipefail

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
workspace="${WORKSPACE:-/tmp/ashlaros-vm}"
image="${IMAGE:-ashlaros-vm}"
container="${CONTAINER:-ashlaros-vm}"
iso_url="${ISO_URL:-https://ashlaros.download/iso}"

ensure_image() {
  docker image inspect "$image" >/dev/null 2>&1 && return
  echo "## building $image"
  docker build -q -t "$image" "$here" >/dev/null
}

# the scripts are copied in rather than bind-mounted from the repository:
# the workspace is what the container sees as /vm, and a run must not be
# able to write to a checkout
sync_scripts() {
  mkdir -p "$workspace/out"
  cp "$here/boot.sh" "$here/qmp.py" "$here/install.py" "$here/unlock.py" \
    "$here/pick_entry.py" "$here/verbose_boot.py" "$here/collect_timing.py" \
    "$workspace/"
}

start() {
  ensure_image
  sync_scripts
  docker rm -f "$container" >/dev/null 2>&1 || true
  # pick_entry.py reads the boot menu here, and must not find the last run's
  rm -f "$workspace/out/serial.log"
  docker run -d --rm --name "$container" --platform linux/amd64 \
    --device /dev/kvm -v "$workspace:/vm" \
    ${TPM:+-e "TPM=$TPM"} ${CDROM:+-e "CDROM=$CDROM"} ${LID:+-e "LID=$LID"} \
    ${VGA:+-e "VGA=$VGA"} ${NET:+-e "NET=$NET"} ${RES:+-e "RES=$RES"} \
    "$image" bash /vm/boot.sh "${SECONDS_TO_RUN:-10800}" >/dev/null
  echo "## $container started, workspace $workspace"
  # boot.sh runs detached, so its own output goes to the container's log
  # rather than here. Whether the run got KVM or fell back to emulation is
  # the difference between five minutes and an hour: worth surfacing where
  # someone reading a CI log will see it.
  sleep 2
  docker logs "$container" 2>&1 | grep -E '^## (KVM|no KVM)' || true
}

# The medium boots to the desktop unless told otherwise (#101). Every run
# that is about the installer takes the entry that goes straight to it.
pick_installer_entry() {
  docker exec "$container" python3 /vm/pick_entry.py "Install AshlarOS" | sed 's/^/   /'
}

# The ISO takes several minutes to reach the installer under TCG, and a
# driver started before it is up types into a void - the keystrokes are
# swallowed by the boot menu and the installer sits on screen 1 forever.
#
# "Something is on screen" is not enough, because the boot menu draws too.
# The installer's own logo is: it is the only screen with a large light
# grey block, and no boot menu or kernel log has one.
#
# Two shades, because the logo is drawn on two different surfaces. On the
# VGA text console it lands on the 0xaa grey of the standard palette; in
# the sway session the installer now boots into, foot renders the same
# block as 0xe6 - the theme's #eee after foot's own colour handling, not
# the literal #eee. Measured off real frames from both: 208 and 156
# consecutive pixels respectively, and zero of the other shade in each.
# Matching only one is how a working windowed installer reported
# "never appeared" for 16 minutes.
wait_for_installer() {
  local deadline=$((SECONDS + ${1:-900}))
  while ((SECONDS < deadline)); do
    sleep 20
    docker exec "$container" python3 /vm/qmp.py '' probe 1 >/dev/null 2>&1 || continue
    if docker exec "$container" python3 -c "
import sys
raw = open('/vm/out/probe.ppm','rb').read()
# the logo block, measured off real installer screens on both surfaces. A
# run this long appears on no boot menu and in no kernel log.
sys.exit(0 if any(bytes([v, v, v]) * 16 in raw for v in (0xaa, 0xe6)) else 1)
" 2>/dev/null; then
      echo "## installer is up"
      return 0
    fi
  done
  echo "## installer never appeared" >&2
  return 1
}

# Follow the driver's log until it stops, for a caller with no screen to
# watch. install.py runs detached so the interactive user keeps control;
# this is how the non-interactive one learns anything before the end.
follow_install() {
  local deadline=$((SECONDS + ${1:-1800}))
  local seen=0 lines
  while ((SECONDS < deadline)); do
    sleep 30
    lines=$(docker exec "$container" sh -c 'wc -l < /vm/out/install.log' 2>/dev/null || echo 0)
    # docker prints its own errors on stdout when the container is gone -
    # "DeadlineExceeded" landed in $lines and killed the watcher under
    # `set -u` with "unbound variable", which reads as a harness bug in a
    # script that was only trying to report progress
    [[ $lines =~ ^[0-9]+$ ]] || lines=$seen
    if ((lines > seen)); then
      docker exec "$container" sh -c "tail -n +$((seen + 1)) /vm/out/install.log" 2>/dev/null |
        sed 's/^/   /'
      seen=$lines
    fi
    if docker exec "$container" grep -qE '^(rebooting|install did not finish)' \
      /vm/out/install.log 2>/dev/null; then
      return 0
    fi
    # A driver that died says nothing more, and neither of the two endings
    # above will ever appear - so waiting out the deadline spends an hour
    # and a half to learn what its exit already said. install.py raises
    # SystemExit when a screen does not arrive; that is a failed install,
    # not a slow one. Measured: a run that exited in four minutes held the
    # job for ninety-two.
    if ! docker exec "$container" pgrep -f install.py >/dev/null 2>&1; then
      echo "## the driver exited without finishing the install" >&2
      docker exec "$container" sh -c 'tail -n 20 /vm/out/install.log' 2>/dev/null |
        sed 's/^/   /' >&2
      return 1
    fi
  done
  echo "## the driver never reported finishing" >&2
  return 1
}

# The installed system with autologin - the default - lands in sway, whose
# wallpaper fills the screen with one colour no text console ever shows:
# the framebuffer stops being mostly black. greetd's tuigreet, a kernel
# panic and the loader menu are all text on black, so this distinguishes a
# desktop from every way the boot can go wrong.
wait_for_desktop() {
  local deadline=$((SECONDS + ${1:-600}))
  # A boot that is going to work repaints: the loader counts down, the
  # console scrolls, the greeter draws. One that is waiting on something
  # nobody answered is a still frame and stays one - which is how a failed
  # passphrase prompt spent 90 minutes here reporting nothing, when the
  # evidence was complete at minute five (#86). install.py:161 already
  # gives up on ten identical samples; this is the same bound.
  local stuck_limit=15 unchanged=0 last='' now
  while ((SECONDS < deadline)); do
    sleep 20
    docker exec "$container" python3 /vm/qmp.py '' probe 1 >/dev/null 2>&1 || continue
    now=$(docker exec "$container" sha256sum /vm/out/probe.ppm 2>/dev/null | cut -d' ' -f1)
    if [ -n "$now" ] && [ "$now" = "$last" ]; then
      unchanged=$((unchanged + 1))
      if ((unchanged >= stuck_limit)); then
        echo "## the screen has not changed in $((stuck_limit * 20))s;" \
          "the boot is waiting on something nothing answered" >&2
        return 1
      fi
    else
      unchanged=0
    fi
    last=$now
    if docker exec "$container" python3 -c "
import sys
raw = open('/vm/out/probe.ppm','rb').read()
body = raw[raw.index(b'255\n') + 4:]
pixels = [body[i:i+3] for i in range(0, len(body) - 2, 3)]
dark = sum(1 for p in pixels if max(p) < 24)
# a console is nearly all black; a wallpaper is nearly none of it
sys.exit(0 if pixels and dark < len(pixels) * 0.5 else 1)
" 2>/dev/null; then
      echo "## the desktop is up"
      return 0
    fi
  done
  echo "## no desktop within ${1:-600}s" >&2
  return 1
}

png() {
  docker exec "$container" python3 -c "
import struct, sys, zlib
name = sys.argv[1]
raw = open(f'/vm/out/{name}.ppm','rb').read()
# P6 <w> <h> <max>\n, whitespace-separated
parts, index = [], 2
while len(parts) < 3:
    while raw[index:index+1].isspace(): index += 1
    if raw[index:index+1] == b'#':
        while raw[index:index+1] != b'\n': index += 1
        continue
    start = index
    while not raw[index:index+1].isspace(): index += 1
    parts.append(int(raw[start:index]))
width, height, _ = parts
body = raw[index+1:]
rows = b''.join(b'\x00' + body[y*width*3:(y+1)*width*3] for y in range(height))
def chunk(tag, data):
    return (struct.pack('>I', len(data)) + tag + data
            + struct.pack('>I', zlib.crc32(tag + data)))
open(f'/vm/out/{name}.png','wb').write(
    b'\x89PNG\r\n\x1a\n'
    + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0))
    + chunk(b'IDAT', zlib.compress(rows))
    + chunk(b'IEND', b''))
print(f'/vm/out/{name}.png')
" "$1"
  echo "$workspace/out/$1.png"
}

case "${1:-}" in
fetch)
  version="${2:-latest}"
  mkdir -p "$workspace"
  if [[ $version == latest ]]; then
    url="$iso_url/latest/ashlaros.iso"
  else
    url="$iso_url/$version/ashlaros-$version-x86_64.iso"
  fi
  echo "## fetching $url"
  curl -fsSL --max-time 900 -o "$workspace/ashlaros.iso" "$url"
  ls -l "$workspace/ashlaros.iso"
  ;;
install)
  rm -f "$workspace/target.qcow2" "$workspace/ovmf_vars.fd" \
    "$workspace/qmp.sock" "$workspace"/out/*.ppm "$workspace"/out/*.png
  start
  pick_installer_entry
  wait_for_installer 900
  # detached, so the interactive caller gets control back to take
  # screenshots while it runs - but tee'd to a file, or the driver's own
  # account of what it is doing goes nowhere and a slow install cannot be
  # told from a stuck one
  docker exec -d "$container" \
    bash -c 'python3 -u /vm/install.py 2>&1 | tee /vm/out/install.log'
  echo "## driving the installer"
  ;;
# Everything `install` does except the driving: boot the ISO and wait for
# the first screen. That alone is worth a test - it covers systemd-boot
# finding the entry, the squashfs mounting and the orchestrator importing
# - and it answers in a couple of minutes rather than an hour.
install-start)
  rm -f "$workspace/target.qcow2" "$workspace/ovmf_vars.fd" \
    "$workspace/qmp.sock" "$workspace"/out/*.ppm "$workspace"/out/*.png
  start
  pick_installer_entry
  wait_for_installer "${2:-900}"
  ;;
# The installer reboots into what it wrote, so the same VM comes back on
# the disk. Waiting for the desktop rather than for the installer's own
# "done": an install that finishes and leaves an unbootable system is
# exactly the failure a completion message cannot report.
follow-install)
  follow_install "${2:-1800}"
  ;;
# The per-phase timings, off the live ISO while it is still up. Must run
# before the reboot: /run/ is a tmpfs and the same document on the target
# is inside the LUKS volume, which is a boot and an unlock away.
collect-timing)
  docker exec "$container" python3 /vm/collect_timing.py | sed 's/^/   /'
  ;;
wait-installed)
  # The installed disk asks for the LUKS passphrase before anything else,
  # since that is what the installer offers by default. Nothing typed it,
  # and wait_for_desktop sat on a black screen until its deadline.
  docker exec "$container" python3 /vm/unlock.py | sed 's/^/   /'
  wait_for_desktop "${2:-600}"
  ;;
boot)
  CDROM=no start
  ;;
# Boot what was installed on the verbose loader entry, which carries a
# serial console - so the initramfs says on the host's log what the
# framebuffer alone would not (#86).
verbose-boot)
  CDROM=no start
  docker exec "$container" python3 /vm/verbose_boot.py | sed 's/^/   /'
  for shot in verbose-menu verbose-prompt verbose-after; do
    png "$shot" 2>/dev/null || true
  done
  echo "## serial log from the verbose boot"
  docker exec "$container" sh -c 'cat /vm/out/serial.log' | sed 's/^/   /'
  ;;
# What someone trying the distribution gets: the default entry, untouched,
# has to reach the desktop, and the installer has to open from there. No
# `install` run would notice either breaking, since those skip the desktop.
live-desktop)
  rm -f "$workspace/target.qcow2" "$workspace/ovmf_vars.fd" \
    "$workspace/qmp.sock"
  start
  wait_for_desktop "${2:-600}"
  # the wallpaper is up before the bar and the launcher's config are
  sleep 20
  docker exec "$container" python3 /vm/qmp.py '' live-desktop 1 >/dev/null
  png live-desktop
  # by name, through the launcher everyone has
  docker exec "$container" python3 -c "
import sys, time
sys.path.insert(0, '/vm')
from qmp import Qmp
q = Qmp()
q.key('meta_l-d')
time.sleep(3)
q.type('install ashlar')
time.sleep(2)
q.shot('live-launcher')
q.key('ret')
"
  png live-launcher
  wait_for_installer 180
  docker exec "$container" python3 /vm/qmp.py '' live-installer 1 >/dev/null
  png live-installer
  ;;
shot)
  docker exec "$container" python3 /vm/qmp.py '' "$2" 1 >/dev/null
  png "$2"
  ;;
# Convert a .ppm the driver already sampled, without taking a new one.
# install.py writes .ppm and nothing else; on a failed run that is every
# picture of what went wrong.
png)
  png "$2"
  ;;
film)
  # One shot cannot catch a sub-second animation: by the time a screenshot
  # is asked for, it has finished and the settled screen is all that is
  # left. Sampling on a tight loop is the only way to show it ever moved.
  count="${3:-20}"
  gap="${4:-0.15}"
  docker exec "$container" python3 -c "
import sys, time
sys.path.insert(0, '/vm')
from qmp import Qmp
q = Qmp()
name, count, gap = sys.argv[1], int(sys.argv[2]), float(sys.argv[3])
for i in range(count):
    q.shot(f'{name}-{i:02d}')
    time.sleep(gap)
" "$2" "$count" "$gap" >/dev/null
  for ((i = 0; i < count; i++)); do
    png "$(printf '%s-%02d' "$2" "$i")" >/dev/null
  done
  echo "$workspace/out/$2-*.png"
  ;;
run)
  docker exec "$container" python3 /vm/qmp.py "$2" "$3" "${4:-6}" >/dev/null
  png "$3"
  ;;
de)
  docker exec "$container" python3 -c "
import sys, time
sys.path.insert(0, '/vm')
from qmp import Qmp
q = Qmp()
q.type_de(sys.argv[1])
q.key('ret')
time.sleep(float(sys.argv[3]))
q.shot(sys.argv[2])
" "$2" "$3" "${4:-6}" >/dev/null
  png "$3"
  ;;
stop)
  docker rm -f "$container" >/dev/null 2>&1 || true
  echo "## stopped"
  ;;
clean)
  docker rm -f "$container" >/dev/null 2>&1 || true
  # the guest writes as root, so removal happens in a container
  docker run --rm -v "$(dirname "$workspace"):/parent" archlinux:base \
    rm -rf "/parent/$(basename "$workspace")" >/dev/null 2>&1 || true
  echo "## removed $workspace"
  ;;
*)
  sed -n '2,20p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  exit 1
  ;;
esac
