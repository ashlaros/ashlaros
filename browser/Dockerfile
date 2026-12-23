FROM archlinux:base-devel
# erofs-utils packs the disk; the cross compiler builds ashlar-screen
RUN pacman -Syu --noconfirm --needed erofs-utils glib2 shared-mime-info \
    desktop-file-utils gtk-update-icon-cache \
    aarch64-linux-gnu-gcc wayland wlr-protocols python zsh && pacman -Scc --noconfirm
