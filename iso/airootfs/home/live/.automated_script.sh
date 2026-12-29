#!/usr/bin/env bash
#
# Live ISO installer script: set the console up, run the configurator,
# then hand off to the dashboard.
#
# Run in a terminal window by ashlaros-live-install, as the live user; it
# re-executes itself as root first, since every step after the forms -
# partitioning, cryptsetup, pacstrap - needs root, and the configurator
# writes its JSON to /root where the orchestrator reads it (#101). The live
# user's sudo is passwordless (etc/sudoers.d/live), so this asks nothing.
#
# The stream contract matters:
#   - stdout is teed to the log with the CSI sequences stripped, and to the tty
#   - CLICOLOR_FORCE/FORCE_COLOR so gum still emits colour with stdout piped
#   - COLUMNS/LINES so gum picks up the real terminal size
set -uo pipefail

# Before anything is set up, so the log, the tee and the tty are all root's.
# --preserve-env names what sudo's env_reset would otherwise drop: TERM, or
# the TUI draws for a "dumb" terminal, the locale, and SWAYSOCK, which the
# configurator switches the keyboard layout through. `ps` then shows two
# sudo processes - sudo keeps a parent to hold the pty it allocated - which
# is one re-exec, not two.
if [ "$(id -u)" -ne 0 ]; then
  exec sudo --preserve-env=TERM,LANG,LC_ALL,WAYLAND_DISPLAY,XDG_RUNTIME_DIR,SWAYSOCK "$0" "$@"
fi

export ASHLAROS_PATH=/usr/share/ashlaros
export ASHLAROS_INSTALL_LOG_FILE=/var/log/ashlaros-install.log

mkdir -p /var/log /run/ashlaros-install
touch "$ASHLAROS_INSTALL_LOG_FILE"

COLUMNS=$(tput cols)
LINES=$(tput lines)
export COLUMNS LINES
exec > >(tee >(sed -u 's/\x1b\[[0-9;?]*[A-Za-z]//g' >>"$ASHLAROS_INSTALL_LOG_FILE") 2>/dev/null) 2>/dev/tty
export CLICOLOR_FORCE=1
export FORCE_COLOR=1

# The keyring has to be usable before the installer fetches anything from
# the cachyos or ashlaros repositories.
#
# --no-block, and a timeout on the wait. pacman-init is ordered
# After=time-sync.target, and systemd-time-wait-sync.service holds that
# target with TimeoutStartSec=infinity - so on a machine with no network
# the clock never syncs, the target never arrives, and a blocking start
# here waits for it forever. Measured: the ISO sat on the login banner
# with the installer never drawn, which reads as a hung boot rather than
# as a missing network.
#
# Waiting at all is worth it: a keyring that is not yet populated fails
# every signature check. But an install served entirely from the medium's
# own cache needs no keyring at all, so a timeout is the right answer and
# carrying on is better than stopping.
systemctl start --no-block pacman-init.service 2>/dev/null
for _ in $(seq 1 30); do
  systemctl is-active --quiet pacman-init.service && break
  sleep 1
done

cd /root || exit 1

# Leave a root shell in this window instead of ending. The terminal closes
# with its command, so ending here took the failure screen - which phase,
# what error, where the log is - off the display as it was drawn, and left
# an empty session with no installer in it.
#
# On the tty, not the stdout tee: a shell on a pipe is not interactive.
keep_window() {
  exec </dev/tty >/dev/tty 2>&1
  if (($1 != 0)); then
    printf '\n  This window is now a root shell. To start the installer again:\n'
    printf '  /home/live/.automated_script.sh\n\n'
  fi
  exec "${SHELL:-/bin/bash}" -i
}

# Ctrl-C reaches this script as well as what it runs. Handled rather than
# ignored, so children still get the default and stop.
trap : INT

# The one place the mark can animate without repeating: the configurator's
# clear_logo runs before every form and the dashboard redraws each second,
# so both of those stay static. Drawn on the tty directly, ahead of the
# stdout tee, because the frames are overdrawn - the log wants the result,
# not twelve copies of a wall being built.
ashlaros-logo-animate 2>/dev/null >/dev/tty

ashlaros-configurator || keep_window $?

ASHLAROS_DASHBOARD_TTY=$(tty)
export ASHLAROS_DASHBOARD_TTY
rm -f /run/ashlaros-install/state.json
ashlaros-install-dashboard \
  "$ASHLAROS_INSTALL_LOG_FILE" \
  /run/ashlaros-install/state.json \
  -- \
  ashlaros-install
# also after "Stay here", and for the moment a reboot takes to begin
keep_window $?
