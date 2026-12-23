#!/usr/bin/env bash
# The AshlarOS Camera in the bar, and the settings ashlaros-reactions reads.
#
# status:            the JSON waybar renders; empty while nothing is using
#                    the camera, which hides the module
# menu:              what is worth changing in the middle of a call
# toggle-reactions:  every reaction off, or back to the ones chosen
# images:            the images offered as a background, one path a line
# get KEY, set KEY VALUE:
#                    one setting; KEY without its ASHLAROS_REACTIONS_ prefix
#
# The service writes the state file while an application reads the virtual
# camera, and looks at the settings every second while it does - so a change
# is on the call at once, and nothing restarts under it.
set -uo pipefail

conf="${XDG_CONFIG_HOME:-$HOME/.config}/ashlaros/reactions.conf"
state="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/ashlaros-reactions/state"

get() {
    local value
    value=$(sed -n "s/^[[:space:]]*ASHLAROS_REACTIONS_$1=//p" "$conf" 2>/dev/null | head -1)
    value=${value#\"}
    printf '%s' "${value%\"}"
}

set_value() {
    local tmp
    mkdir -p "$(dirname "$conf")" || return 1
    [ -e "$conf" ] || echo "# written by AshlarOS Settings" >"$conf" || return 1
    tmp=$(mktemp) || return 1
    # through the environment: awk -v would read backslashes as escapes
    KEY="ASHLAROS_REACTIONS_$1" VALUE=$2 awk '
        BEGIN { line = ENVIRON["KEY"] "=\"" ENVIRON["VALUE"] "\"" }
        { key = $0; sub(/^[ \t]+/, "", key) }
        index(key, ENVIRON["KEY"] "=") == 1 { if (!done) print line; done = 1; next }
        { print }
        END { if (!done) print line }' "$conf" >"$tmp" &&
        # in place rather than moved over: it may be a symlink into a
        # dotfiles repository
        cat -- "$tmp" >"$conf"
    local status=$?
    rm -f -- "$tmp"
    waybar-signal camera >/dev/null 2>&1
    return "$status"
}

images() {
    local dir pictures
    pictures=$(xdg-user-dir PICTURES 2>/dev/null || echo "$HOME/Pictures")
    # no .svg, which OpenCV does not read, and no name with the two
    # characters that end or escape a quoted value
    for dir in "$pictures" "$HOME/.local/share/backgrounds" /usr/share/backgrounds; do
        [ -d "$dir" ] || continue
        find "$dir" -maxdepth 2 -type f \
            \( -iname '*.jpg' -o -iname '*.jpeg' -o -iname '*.png' -o -iname '*.webp' \) \
            2>/dev/null | sort
    done | grep -v '["\\]'
}

background() {
    local now
    now=$(get BACKGROUND)
    case $now in
        "") echo "your room, as it is" ;;
        blur) echo "blurred" ;;
        *) if [ -r "$now" ]; then basename "$now"; else echo "blurred (the image is gone)"; fi ;;
    esac
}

pick() {
    fuzzel --dmenu --only-match --minimal-lines --prompt "$1"
}

menu() {
    local reactions="Turn reactions off" choice image
    [ "$(get PAUSED)" = 1 ] && reactions="Turn reactions on"
    choice=$(printf '%s\n' "$reactions" "Background: your room, as it is" \
        "Background: blurred" "Background: an image…" "All camera settings" |
        pick "Camera: ") || return 0
    case $choice in
        "Turn reactions off") set_value PAUSED 1 ;;
        "Turn reactions on") set_value PAUSED 0 ;;
        "Background: your room"*) set_value BACKGROUND "" ;;
        "Background: blurred") set_value BACKGROUND blur ;;
        "Background: an image…")
            image=$(images)
            if [ -z "$image" ]; then
                notify-send "Camera" "No images found in your Pictures folder."
                return 0
            fi
            image=$(sed "s|^$HOME/|~/|" <<<"$image" | pick "Background: ") || return 0
            [ -n "$image" ] && set_value BACKGROUND "${image/#\~\//$HOME/}"
            ;;
        "All camera settings")
            # sway's variable, for sway to expand
            # shellcheck disable=SC2016
            swaymsg exec '$settings' >/dev/null
            ;;
    esac
}

status() {
    local line reactions="on" class="on"
    line=$(head -1 "$state" 2>/dev/null)
    [ -n "$line" ] || return 0
    [ "$(get PAUSED)" = 1 ] && reactions="off" class="paused"
    [[ $line == problem:* ]] && class="problem"
    # @html: waybar reads a tooltip as markup, and file names have &
    jq -cn --arg class "$class" --arg line "$line" --arg reactions "$reactions" \
        --arg background "$(background)" '{
            text: "󰄀", class: $class,
            tooltip: ("AshlarOS Camera in use\n\($line)\nReactions: \($reactions)\n"
                + "Background: \($background)\n\nClick to change, right-click for reactions" | @html)
        }'
}

case ${1:-} in
    status) status ;;
    menu) menu ;;
    toggle-reactions)
        if [ "$(get PAUSED)" = 1 ]; then set_value PAUSED 0; else set_value PAUSED 1; fi
        ;;
    images) images ;;
    get) get "$2" ;;
    set) set_value "$2" "$3" ;;
    *)
        echo "usage: $(basename "$0") status|menu|toggle-reactions|images|get KEY|set KEY VALUE" >&2
        exit 2
        ;;
esac
