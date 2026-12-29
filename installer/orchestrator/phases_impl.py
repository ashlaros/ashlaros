"""What each phase does.

The ordering is the point of the orchestrator: the target's repository stack
must exist before any ashlaros-* package is fetched, and the TPM enrolment
must happen after the bootloader phase has written the initramfs and
crypttab it amends.
"""

from __future__ import annotations

import shutil
import subprocess
import uuid
from dataclasses import replace
from pathlib import Path

from . import archinstall_adapter as arch
from . import livecopy
from .context import InstallContext
from .ui import error, info

# The target's repository stack, byte-identical in intent to iso/pacman.conf:
# pacman takes the FIRST repository carrying a package, not the highest
# version, so the v3 sections must precede core/extra or the installed system
# is a plain x86_64 one that merely has the v3 repos configured.
# Where the ISO keeps the packages it already carries.
#
# Not /var/cache/pacman/pkg: mkarchiso's _cleanup_pacstrap_dir deletes every
# file under exactly that path before it packs the squashfs, which is why
# the published ISO ships an empty one - checked, 0 files. A cache at any
# other path survives, so the build stages one here.
ISO_PACKAGE_CACHES = (Path("/var/cache/ashlaros/pkg"),)

# The sync databases those packages were resolved against, staged beside
# them by seed_install_cache.py.
#
# A cache of packages is not enough to install from. pacman resolves a
# NAME against a database and only then looks for the file, so with no
# database it answers "target not found" however full the cache is -
# which is how an offline install failed two minutes in with the disk
# already partitioned. Offline, this directory is the mirror: see
# medium_pacman_conf.
ISO_PACKAGE_DB = Path("/var/cache/ashlaros/db")

PACMAN_CONF = """\
#
# /etc/pacman.conf
#
# See the pacman.conf(5) manpage for option and repository directives.
#

[options]
HoldPkg     = pacman glibc
# x86_64_v3 must be listed or pacman refuses every v3 package with
# "does not have a valid architecture"
Architecture = x86_64 x86_64_v3

CheckSpace
ParallelDownloads = 8
DownloadUser = alpm

SigLevel    = Required DatabaseOptional
LocalFileSigLevel = Optional

# Repository order is load-bearing. pacman resolves a package from the first
# repository that carries it, so the v3-optimised trees come before core and
# extra; anything without a v3 build falls through to them unchanged.
[cachyos-core-v3]
Include = /etc/pacman.d/cachyos-v3-mirrorlist

[cachyos-extra-v3]
Include = /etc/pacman.d/cachyos-v3-mirrorlist

[cachyos]
Include = /etc/pacman.d/cachyos-mirrorlist

[core]
Include = /etc/pacman.d/mirrorlist

[extra]
Include = /etc/pacman.d/mirrorlist

[multilib]
Include = /etc/pacman.d/mirrorlist

[ashlaros]
Include = /etc/pacman.d/ashlaros-mirrorlist
"""

CACHYOS_V3_MIRRORLIST = "Server = https://mirror.cachyos.org/repo/x86_64_v3/$repo\n"
CACHYOS_MIRRORLIST = "Server = https://mirror.cachyos.org/repo/x86_64/$repo\n"
ASHLAROS_MIRRORLIST = "Server = https://ashlaros.download/packages/$arch\n"

# Installed on the target after the base system exists. base-devel and the
# ashlaros-* set come from the archinstall config's "packages"; these are the
# desktop the ISO promises.
DESKTOP_PACKAGES = [
    "ashlaros-branding",
    # refreshes what add_boot_logo's entries start, on every kernel upgrade
    "ashlaros-boot-logo",
    # The browser. zen-browser-bin comes from CachyOS, which carries it, so
    # there is nothing of ours to build for it.
    "zen-browser-bin",
    "greetd",
    "greetd-tuigreet",
    "networkmanager",
    "bluez",
    "bluez-utils",
    "pipewire",
    "pipewire-pulse",
    "wireplumber",
    "xorg-xwayland",
    "qt5-wayland",
    "qt6-wayland",
    "gnome-keyring",
    # Unlocks that keyring on an autologin with the passphrase typed at the
    # LUKS prompt; see _unlock_keyring_at_login. Built here, not in Arch.
    "pam_fde_boot_pw",
    "polkit-gnome",
    "xdg-desktop-portal-gtk",
    "xdg-desktop-portal-wlr",
    "xdg-user-dirs",
    "pcmanfm-qt",
    "gvfs",
    # gvfs is only the framework; a backend is what actually mounts
    # something. Without these a phone plugged into a running desktop does
    # nothing at all and a share has no way to be reached by name, which
    # reads as "the file manager is broken" rather than as a missing
    # package. pcmanfm-qt names gvfs-mtp in its own optdepends.
    "gvfs-mtp",
    "gvfs-smb",
    "gvfs-nfs",
    "tpm2-tools",
    # External monitor brightness. brightnessctl only drives
    # /sys/class/backlight, which exists on a laptop panel and nowhere
    # else - so on a desktop the brightness keys, the waybar slider and
    # the idle dimming in idle.yaml all ran against nothing. ddcutil
    # speaks DDC/CI over the monitor's i2c line, and wluma already
    # discovers external monitors that way and falls back to raw DDC when
    # ddcutil-service (AUR only) is absent.
    #
    # It needs no configuration: the package ships modules-load.d for
    # i2c-dev and a udev rule tagging display i2c devices uaccess, so the
    # logged-in user reaches them without a group or a sudo rule.
    "ddcutil",
    # The kernel side of the same problem. ddcci-backlight registers a
    # /sys/class/backlight device for every monitor that answers DDC, which
    # is the interface brightnessctl, the waybar module and idle.yaml
    # already speak - so idle dimming, which has no DDC path at all, starts
    # working on a desktop (#65). ddcutil stays: the module binds to some
    # monitors and not others, and ddcutil is both the fallback in
    # brightness.sh and the tool that says what a monitor supports.
    "ddcci-driver-linux-dkms",
    # DKMS and the headers it builds against, together and always. Arch's
    # dkms ships alpm hooks that rebuild every registered module when
    # usr/lib/modules/*/build/include/ changes - which IS the headers
    # package - so a kernel installed without its headers builds no module,
    # attempts no rebuild, and reports no error at all.
    "dkms",
    "linux-cachyos-headers",
    # Printing. cups pulls cups-filters and avahi itself, so neither is
    # listed: cups-pk-helper is what lets a desktop user add a printer
    # without root, and system-config-printer is the dialog that does it.
    "cups",
    "cups-pk-helper",
    "system-config-printer",
    # a printer on USB, which cups only reaches through libusb
    "libusb",
    # .local resolution: avahi arrives with cups, but the glibc side is a
    # separate package, and without it avahi answers on D-Bus while
    # `ping printer.local` still fails
    "nss-mdns",
    # The CLI set. We already ship grml-zsh-config, starship and both zsh
    # plugins - the decision that the shell should be pleasant is made, and
    # stopping before the tools that make it so is the inconsistency.
    # fzf and zoxide are not here: the shipped .zshrc sources them, which
    # makes them dependencies of the settings package instead.
    "ripgrep",
    "fd",
    "bat",
    "eza",
    "tldr",
    # The client half of mosh. .zshrc already aliases ssh to force
    # TERM=xterm-256color because foot's terminfo is absent on most
    # servers; mosh needs no such workaround, since mosh-server normalises
    # TERM itself. Being reachable is a separate decision and is not taken
    # here: no sshd in SERVICES, and no ufw hole for 60001-60999.
    "mosh",
    # plocate rather than mlocate: it enables its own updatedb timer
    "plocate",
    # Runtime version manager. Installed here rather than as a dependency
    # of ashlaros-settings because that package is arch=any and installs on
    # ARM, where mise does not exist at all - neither Arch Linux ARM's
    # extra nor cachyos carries it, and Arch's own package declares
    # arch=('x86_64'), so ALARM will not inherit it later. A hard
    # dependency would make the settings package uninstallable there.
    "mise",
    # Tailscale. The daemon has to be a system unit: a systemd --user unit
    # cannot get the ambient capabilities, and the one unprivileged mode,
    # --tun=userspace-networking, is a different product - no tailscale0, no
    # 100.x on the host, no MagicDNS, reachable only through its own SOCKS5
    # proxy that every application must be pointed at by hand.
    #
    # User-owned control comes from the operator pref instead: tailscaled's
    # socket authorises by SO_PEERCRED, and `tailscale set --operator=$USER`
    # grants rw without sudo or polkit. wheel grants nothing on Linux -
    # isLocalAdmin() finds no system admin group - so the pref is the whole
    # mechanism, and the settings TUI is what sets it.
    "tailscale",
    # We run a third-party rolling kernel, so the window between a
    # linux-cachyos upgrade and a reboot is one a user will sit in: without
    # this the running kernel's modules are gone from disk, and plugging in
    # a USB device in that window fails with "module not found".
    "kernel-modules-hook",
    # laptop power profiles; we ship nothing that offers them today
    "power-profiles-daemon",
    # a firewall, which we had none of
    "ufw",
    # Snapshots of the root subvolume. Installed unconditionally even
    # though the layout may be ext4: the packages are small, and the
    # alternative is a machine where `ashlaros-snapshot` is missing rather
    # than one where it says snapshots are not available here.
    #
    # snap-pac is the cheap half - a pacman hook, so the snapshot exists
    # before the upgrade that broke things without anyone remembering to
    # ask for one.
    "snapper",
    "snap-pac",
    # firmware updates: LVFS metadata is refreshed by a timer, but nothing
    # is ever flashed unattended - see enable_services
    "fwupd",
    # An AppImage is a self-mounting SquashFS, so without FUSE it exits
    # with a confusing error instead of running - the single most common
    # "AppImages do not work on this distro" complaint, for 1 MB.
    #
    # Both, deliberately: fuse2 is deprecated upstream but is what Type 2
    # AppImages link, and those are still the majority. Shipping only
    # fuse3 looks like it works until someone downloads an older one.
    "fuse2",
    "fuse3",
    # Gear Lever: what turns a downloaded AppImage into a launcher entry,
    # and updates it later. FUSE alone runs one; nothing else integrates it.
    # Built here, with the three of its depends that are AUR-only.
    "gearlever",
    # checkupdates.sh already counts flatpak updates and the badge tooltip
    # already claims it does. Without this the branch is dead on every
    # machine and the tooltip is a lie - the same rot as #7, except the
    # command -v guard makes it silent rather than broken.
    "flatpak",
    # Installed everywhere, enabled nowhere. A laptop with a supported
    # reader otherwise has working hardware and no way to reach it, while
    # a machine without one is unaffected: fprintd.service is D-Bus
    # activated, so it needs no SERVICES entry for the same reason fwupd
    # does not, and nothing authenticates against it until someone
    # enrols a finger in the settings TUI and asks for it.
    "fprintd",
    # What makes GNOME Boxes and virt-manager recognise an AshlarOS ISO
    # (#85). Published upstream too, but an entry in osinfo-db reaches a
    # host at its next osinfo-db release; this reaches an AshlarOS host
    # now, which is the machine most likely to be building a VM of us.
    # Inert without libosinfo, so it costs a 3 KiB file on a desktop that
    # never virtualises anything.
    "ashlaros-osinfo",
    # An editor has to exist: $EDITOR is set in the shipped .profile and
    # git, visudo and systemctl edit all consume it, including from a TTY
    # or an ssh session. vim carries the desktop file the mime list points
    # at; nano is 2.7 MiB and is what someone who did not choose vim needs
    # when a commit drops them into it. The live ISO already has both.
    "vim",
    "nano",
    # AUR helper, from the cachyos repository rather than vendored. It is
    # what topgrade updates AUR packages with (arch_package_manager = "yay"
    # in skel's topgrade.toml). Theme packages no longer need it: they are
    # all in a repository, ours or Arch's. Installed here rather than as a
    # depends of ashlaros-settings because that package is arch=any and yay
    # is x86_64 only - a depends would make the settings uninstallable on
    # Arch Linux ARM.
    "yay",
]


def run_command(args: list[str], **kwargs) -> subprocess.CompletedProcess:
    """Run a command, raising with its stderr attached.

    subprocess's own CalledProcessError prints the exit status and nothing
    else, which for cryptsetup and bootctl is never enough to act on.
    """
    result = subprocess.run(args, capture_output=True, text=True, **kwargs)
    if result.returncode != 0:
        raise RuntimeError(
            f"{' '.join(args)} exited {result.returncode}: "
            f"{result.stderr.strip() or result.stdout.strip()}"
        )
    return result


def live_pacman_conf() -> str:
    """PACMAN_CONF with the ISO's own package cache added as a CacheDir.

    Only the live system's copy. Pacman falls through to the mirrors on a
    miss, so this is a shortcut rather than a source of truth, and a cache
    older than the repositories loses to them on version comparison.

    The ISO's own cache is listed first and pacman's default second, so
    anything fetched during this session is reused too.
    """
    caches = [path for path in ISO_PACKAGE_CACHES if path.is_dir()]
    if not caches:
        return PACMAN_CONF
    listed = " ".join(str(path) for path in caches)
    added = (
        "[options]\n"
        "# the ISO's own packages, so an install does not fetch them again\n"
        f"CacheDir = {listed} /var/cache/pacman/pkg\n"
    )
    return PACMAN_CONF.replace("[options]\n", added, 1)


def medium_pacman_conf() -> str:
    """live_pacman_conf with every repository served from the medium.

    For an install with no network. Every pacman call in it refreshes
    first, and none of them can be told not to: archinstall's strap() runs
    `pacman -Syy` before each transaction and raises when it fails, and
    pacstrap itself runs pacman in -Sy mode with no flag to change it. With
    no route, either one stops the install at "installing the base system"
    with the disk already partitioned (#101).

    So rather than stop them refreshing, give them something to refresh
    from: the databases the ISO was built against, as a file:// server.
    Each refresh then copies them into whichever dbpath it runs against -
    the live system's for archinstall, the target's for pacstrap - and the
    packages themselves still come from the CacheDir above. Measured both
    ways with the network namespace empty: the mirror stack fails both
    refreshes, this one passes both and resolves every package from the
    cache.
    """
    server = f"Server = file://{ISO_PACKAGE_DB}/sync"
    return "\n".join(
        server if line.startswith("Include = ") else line
        for line in live_pacman_conf().split("\n")
    )


def write_live_repository_stack() -> bool:
    """Give the LIVE system the repositories the target will be built from.

    Returns whether the mirrors answered, so the caller knows whether this
    install has a network or is being served entirely by the medium.

    archinstall pacstraps with `pacstrap -C /etc/pacman.conf`, so the base
    system is resolved against the live system's configuration, not the
    target's. The ISO is built with a pacman.conf that has the CachyOS
    repositories, but that file configures the BUILD, not the running live
    system - which ships Arch's stock one. So `pacstrap ... linux-cachyos`
    failed with "target not found: linux-cachyos" and the install died at
    minimal_installation.

    Writing the same stack here fixes it at the source: one definition,
    used for the live system and copied to the target.

    The live copy gains a CacheDir the target's does not. pacstrap resolves
    against this file, so a package the ISO carries is copied from disk
    rather than fetched - which since the cache holds the whole dependency
    closure is every package an install needs. The target keeps pacman's
    default cache, because /run/archiso does not exist once the machine
    reboots.
    """
    live = Path("/etc")
    live.joinpath("pacman.conf").write_text(live_pacman_conf())
    pacman_d = live / "pacman.d"
    pacman_d.mkdir(parents=True, exist_ok=True)
    (pacman_d / "cachyos-v3-mirrorlist").write_text(CACHYOS_V3_MIRRORLIST)
    (pacman_d / "cachyos-mirrorlist").write_text(CACHYOS_MIRRORLIST)
    (pacman_d / "ashlaros-mirrorlist").write_text(ASHLAROS_MIRRORLIST)

    # A database sync is how the install learns what the mirrors have, and
    # it is the first thing that fails on a machine with no network. It is
    # not fatal: the ISO carries every package an install needs, with
    # dependencies, so a failed sync means "install what the medium has"
    # rather than "give up". The live ISO already trusts these keys - it
    # installed packages from both repositories at build time - so only the
    # databases were ever being fetched here.
    result = subprocess.run(
        ["pacman", "-Sy", "--noconfirm"], capture_output=True, text=True
    )
    if result.returncode == 0:
        info("› live repositories configured for the target's package stack")
        return True

    # This file is what archinstall and pacstrap both read, so from here on
    # every refresh of the install is served by the medium. The target's
    # own pacman.conf is write_repository_stack's and keeps the mirrors.
    live.joinpath("pacman.conf").write_text(medium_pacman_conf())
    offline = subprocess.run(
        ["pacman", "-Sy", "--noconfirm"], capture_output=True, text=True
    )
    if offline.returncode == 0:
        info("› no usable mirrors; installing from the packages on this medium")
    else:
        error(
            "no usable mirrors, and the databases on this medium would not "
            f"load either: {offline.stderr.strip() or offline.stdout.strip()}"
        )
    return False


def prepare_live(ctx: InstallContext) -> None:
    """Load the archinstall config and check the machine can be installed to."""
    handler = arch.load_arch_config(ctx.config_path, ctx.creds_path)
    ctx.state["arch_config_handler"] = handler
    ctx.state["mirror_handler"] = arch.make_mirror_handler()

    # Recorded, not acted on here: install_system decides what to do with
    # it, and the dashboard has nothing to say about it either way.
    ctx.state["online"] = write_live_repository_stack()

    config = handler.config
    if arch.is_systemd_boot(config) and not arch.has_uefi():
        raise RuntimeError(
            "this ISO boots systemd-boot, which needs UEFI; "
            "the machine reports a legacy BIOS boot"
        )


def install_system(ctx: InstallContext) -> None:
    """Partition, format, and pacstrap the target."""
    handler = ctx.state["arch_config_handler"]
    mirror_handler = ctx.state["mirror_handler"]
    config = handler.config
    online = ctx.state.get("online", True)

    info("› partitioning, formatting and encrypting")
    arch.perform_filesystem_operations(config)

    info("› opening the installer context")
    with arch.open_installer(config, ctx.target, silent=True) as installer:
        installer.mount_ordered_layout()
        # Told whether this install has a network, rather than taking the
        # defaults. sanity_check -> _verify_service_stop loops on
        # `timedatectl show --property=NTPSynchronized` with a 1s sleep and
        # NO ceiling, so with no route it never returns: measured on a
        # NET=no run, the orchestrator sat in nanosleep for half an hour
        # with the disk already partitioned and not one package written.
        # `offline` also skips a 60s reflector wait that has nothing to
        # wait for.
        #
        # Guarded, because archinstall adds and drops parameters between
        # releases and passing one it does not take is a TypeError with a
        # wiped disk behind it.
        checks = {}
        if arch.method_accepts(installer.sanity_check, "skip_ntp"):
            checks["skip_ntp"] = not online
        if arch.method_accepts(installer.sanity_check, "offline"):
            checks["offline"] = not online
        installer.sanity_check(**checks)

        # Seed the target from the medium before anything is installed
        # into it. The ISO already carries a working userland, so this
        # replaces unpacking those packages a second time - and lets the
        # cache carry only what the medium lacks, which is where 1256 MiB
        # of a 3.55 GB image goes (#104).
        #
        # minimal_installation still runs afterwards: it is what writes
        # fstab, the locale and the bootloader, and pacstrapping a package
        # set the target already has is a no-op transaction rather than a
        # second unpack.
        ctx.state["seeded"] = livecopy.seed_target(ctx)

        if arch.is_encrypted(config):
            installer.generate_key_files()

        # set_mirrors ranks and rewrites the mirrorlist, which needs the
        # network it is ranking. Offline it would spend a timeout per
        # mirror to arrive at a list nothing can reach; the stack written
        # by write_live_repository_stack already names servers, and the
        # cache is what actually serves this install.
        if config.mirror_config and online:
            installer.set_mirrors(mirror_handler, config.mirror_config, on_target=False)

        info("› installing the base system")
        # kb_layout blanked: archinstall otherwise boots the target in a
        # container purely to run localectl. The keymap is written directly
        # in configure_system, which needs no such round trip.
        locale_config = (
            replace(config.locale_config, kb_layout="") if config.locale_config else None
        )
        installer.minimal_installation(
            hostname=config.hostname,
            locale_config=locale_config,
        )

        # on_target writes the ranked list into the installed system. Same
        # reason as above offline, and the installed machine gets the
        # stack write_repository_stack puts there either way - so it boots
        # with working mirrors and ranks them when it first has a network.
        if config.mirror_config and online:
            installer.set_mirrors(mirror_handler, config.mirror_config, on_target=True)

        # the repository stack must be in place before any ashlaros-* or
        # cachyos package is requested from the target
        write_repository_stack(ctx)

        if config.swap and config.swap.enabled:
            installer.setup_swap(algo=config.swap.algorithm)

        # One transaction, because that is how seed_install_cache resolved
        # what the medium carries. Split, the first half chooses providers
        # with none of the desktop in view - pulse-native-provider and
        # pipewire-session-manager for ashlaros-settings' pulsemixer, where
        # the desktop's pipewire-pulse and wireplumber would do - and those
        # are packages the medium never staged, so an offline install
        # stopped there (#101).
        info("› installing the AshlarOS package set")
        installer.add_additional_packages([*config.packages, *DESKTOP_PACKAGES])

        info("› creating the user")
        users = arch.users(config)
        if users:
            installer.create_users(users)

        if config.timezone:
            installer.set_timezone(config.timezone)
        if config.ntp:
            installer.activate_time_synchronization()
        if root := arch.root_user(config):
            installer.set_user_password(root)

        installer.genfstab()

        ctx.state["installer_bootloader_done"] = install_bootloader(ctx, installer, config)


def write_repository_stack(ctx: InstallContext) -> None:
    """Give the target the same repositories the live system uses.

    Written before the keyring package exists on the target, so the CachyOS
    and AshlarOS sections are unusable until trust_keys runs - which is why
    that runs in this same phase, immediately after.
    """
    etc = ctx.target / "etc"
    (etc / "pacman.conf").write_text(PACMAN_CONF)

    pacman_d = etc / "pacman.d"
    pacman_d.mkdir(parents=True, exist_ok=True)
    (pacman_d / "cachyos-v3-mirrorlist").write_text(CACHYOS_V3_MIRRORLIST)
    (pacman_d / "cachyos-mirrorlist").write_text(CACHYOS_MIRRORLIST)
    (pacman_d / "ashlaros-mirrorlist").write_text(ASHLAROS_MIRRORLIST)

    trust_keys(ctx)


def trust_keys(ctx: InstallContext) -> None:
    """Trust the keys the target's repositories sign with, before their packages exist.

    The live system already trusts both, so its key material is what the
    target needs - but it cannot be staged under /usr/share/pacman/keyrings:
    ashlaros-keyring owns those paths and pacman refuses to install over
    files it does not own ("ashlaros.gpg exists in filesystem" failed the
    whole pacstrap transaction). The keys go into the keyring database
    instead, which no package owns, and ashlaros-keyring installs its own
    copies of the files later without conflict.
    """
    live_keyrings = Path("/usr/share/pacman/keyrings")
    # not /tmp: arch-chroot mounts a fresh tmpfs over it, so a file staged
    # there is invisible inside the chroot ("gpg: can't open ...")
    staged = ctx.target / "var/cache/ashlaros-keys"
    staged.mkdir(parents=True, exist_ok=True)

    run_command(["arch-chroot", str(ctx.target), "pacman-key", "--init"])
    run_command(["arch-chroot", str(ctx.target), "pacman-key", "--populate", "archlinux"])

    for name in ("cachyos", "ashlaros"):
        keyring = live_keyrings / f"{name}.gpg"
        if not keyring.exists():
            continue
        shutil.copy2(keyring, staged / keyring.name)
        inside = f"/var/cache/ashlaros-keys/{keyring.name}"
        run_command(["arch-chroot", str(ctx.target), "pacman-key", "--add", inside])
        # --add imports without trusting; only a local signature makes
        # pacman accept a database signed with the key
        for fingerprint in key_fingerprints(keyring):
            run_command(
                ["arch-chroot", str(ctx.target), "pacman-key", "--lsign-key", fingerprint]
            )

    shutil.rmtree(staged, ignore_errors=True)


def key_fingerprints(keyring: Path) -> list[str]:
    """Every primary-key fingerprint in a keyring file.

    Only the fpr record following a pub: subkeys emit one too, and
    pacman-key --lsign-key on a subkey fingerprint fails.
    """
    listing = subprocess.run(
        ["gpg", "--show-keys", "--with-colons", str(keyring)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    fingerprints = []
    primary = False
    for line in listing.splitlines():
        record = line.split(":")[0]
        if record == "pub":
            primary = True
        elif record == "fpr" and primary:
            fingerprints.append(line.split(":")[9])
            primary = False
        elif record == "sub":
            primary = False
    return fingerprints


def install_bootloader(ctx: InstallContext, installer, config) -> bool:
    bootloader = arch.bootloader(config)
    if bootloader is None:
        info("› no bootloader requested")
        return False

    info(f"› installing the bootloader ({bootloader.value})")
    installer.add_bootloader(bootloader)
    return True


def configure_system(ctx: InstallContext) -> None:
    """The settings archinstall does not own: the keyboard, for both the
    virtual console and the desktop, and the Wi-Fi the installer used."""
    handler = ctx.state["arch_config_handler"]
    config = handler.config

    keymap = config.locale_config.kb_layout if config.locale_config else ""
    if keymap:
        (ctx.target / "etc/vconsole.conf").write_text(f"KEYMAP={keymap}\n")

    # The configurator asks for the XKB layout, because that is what sway
    # takes and it is the namespace with the layouts people name - EurKEY
    # is `eu` there and has no console keymap at all. Derived from the
    # keymap only for a configuration written before that question existed.
    layout = ctx.ashlaros_install.get("xkb_layout") or ""
    variant = ""
    if not layout and keymap:
        layout, variant = x11_layout_for(keymap)
    if layout:
        write_x11_keymap(ctx, layout, variant)

    write_wifi_connection(ctx)


def write_wifi_connection(ctx: InstallContext) -> None:
    """Carry the installer's Wi-Fi into the installed system.

    A user who typed a passphrase to reach the mirrors should not type it
    again at the first desktop login, on the machine they just installed.

    Translated rather than copied: the ISO associates with iwd, which keeps
    its own state in /var/lib/iwd, and the installed system runs
    NetworkManager, which reads keyfiles from
    /etc/NetworkManager/system-connections. Copying iwd's file across would
    leave it unread by anything.

    0600 and owned by root, which NetworkManager requires: it refuses to
    load a system connection any other user can read, and says so only in
    its journal.
    """
    wifi = ctx.user_credentials.get("wifi") or {}
    ssid = wifi.get("ssid")
    if not ssid:
        return

    passphrase = wifi.get("passphrase") or ""
    security = (
        "\n[wifi-security]\nkey-mgmt=wpa-psk\npsk=" + passphrase + "\n" if passphrase else ""
    )

    directory = ctx.target / "etc/NetworkManager/system-connections"
    directory.mkdir(parents=True, exist_ok=True)
    # the filename is cosmetic to NetworkManager, which reads the id
    # inside; a slash in an SSID would otherwise name a directory
    connection = directory / f"{ssid.replace('/', '_')}.nmconnection"
    connection.write_text(
        "# Written by the AshlarOS installer: the network the install ran over.\n"
        "[connection]\n"
        f"id={ssid}\n"
        # NetworkManager generates one when it is missing, but then rewrites
        # the file to store it; writing it here keeps what ships identical
        # to what runs. Derived from the SSID, so a reinstall onto the same
        # network does not leave two connections that differ only by id.
        f"uuid={uuid.uuid5(uuid.NAMESPACE_DNS, 'ashlaros-wifi:' + ssid)}\n"
        "type=wifi\n"
        "autoconnect=true\n"
        "\n[wifi]\n"
        "mode=infrastructure\n"
        f"ssid={ssid}\n"
        f"{security}"
        "\n[ipv4]\nmethod=auto\n"
        "\n[ipv6]\nmethod=auto\n"
    )
    connection.chmod(0o600)
    info(f"› {ssid}: the installed system will reconnect on its own")


def write_x11_keymap(ctx: InstallContext, layout: str, variant: str = "") -> None:
    """Give the desktop the layout the user chose, not just the console.

    vconsole.conf sets the virtual console alone. The sway config asks
    localectl for the *X11 Layout* (see keyboard.sh) and that comes from
    /etc/X11/xorg.conf.d/00-keyboard.conf, which nothing else writes here -
    so a user who picked `de` got a `us` desktop while the TTY was right.

    localectl itself cannot do this: it has no --root, and running it in
    the chroot needs a dbus the target is not running. The file is small
    and its format is stable, so it is written directly.
    """
    conf = ctx.target / "etc/X11/xorg.conf.d/00-keyboard.conf"
    conf.parent.mkdir(parents=True, exist_ok=True)
    options = [f'Option "XkbLayout" "{layout}"']
    if variant:
        options.append(f'Option "XkbVariant" "{variant}"')
    body = "\n".join(f"        {option}" for option in options)
    conf.write_text(
        "# Written by the AshlarOS installer.\n"
        "# Consumed by localectl, which the sway config reads to set the\n"
        "# desktop layout; keep it in step with /etc/vconsole.conf.\n"
        'Section "InputClass"\n'
        '        Identifier "system-keyboard"\n'
        '        MatchIsKeyboard "on"\n'
        f"{body}\n"
        "EndSection\n"
    )
    info(f"› desktop layout {layout}{f' ({variant})' if variant else ''}")


# Console keymaps and X11 layouts are different namespaces: `de-latin1` is a
# keymap with no layout of that name, and `us` maps to a layout that also
# carries a model. systemd ships the mapping localectl itself uses.
KBD_MODEL_MAP = Path("/usr/share/systemd/kbd-model-map")


def x11_layout_for(keymap: str) -> tuple[str, str]:
    """(layout, variant) for a console keymap, from systemd's own table.

    An unknown keymap falls back to itself: for the common layouts the two
    names coincide, and a wrong-but-stated layout beats silently keeping
    the hardcoded `us`.
    """
    try:
        rows = KBD_MODEL_MAP.read_text().splitlines()
    except OSError:
        return keymap, ""

    for row in rows:
        if row.startswith("#") or not row.strip():
            continue
        fields = row.split()
        if len(fields) < 4 or fields[0] != keymap:
            continue
        layout, variant = fields[1], fields[3]
        return layout, "" if variant == "-" else variant
    return keymap, ""


def enroll_tpm(ctx: InstallContext) -> None:
    """Enrol the LUKS passphrase into the TPM, when that is what was asked for.

    New work: omarchy has no TPM handling at all. PCR 7 is the secure-boot
    policy register - it is stable across kernel updates, unlike PCR 4 or 8,
    so an ordinary upgrade does not invalidate the enrolment.

    This used to enrol whenever a TPM was present, which let hardware
    detection decide a security tradeoff on the user's behalf and left the
    machine unlocking silently forever (#64). The configurator asks now, and
    this obeys the answer; the settings TUI changes it later.

    No TPM is not an error. A machine without one keeps passphrase unlock,
    which is what an unencrypted-adjacent fallback should be: the disk stays
    encrypted, only the convenience is absent.
    """
    if not ctx.encrypt:
        info("› encryption disabled; nothing to enrol")
        return

    if ctx.tpm_unlock == "none":
        info("› passphrase unlock chosen; not enrolling the TPM")
        return

    if not tpm_available():
        info("› no TPM2 device; leaving passphrase unlock in place")
        return

    device = luks_device(ctx)
    if device is None:
        raise RuntimeError("encryption is on but no LUKS partition was found")

    passphrase = ctx.user_credentials.get("encryption_password")
    if not passphrase:
        raise RuntimeError("encryption is on but no passphrase is in user_credentials.json")

    with_pin = ctx.tpm_unlock == "pin"
    info(f"› enrolling {device} into the TPM (PCR 7{', with a PIN' if with_pin else ''})")

    command = ["systemd-cryptenroll", "--tpm2-device=auto", "--tpm2-pcrs=7"]
    # the existing passphrase authorises adding the new keyslot; both it and
    # the PIN travel on the environment rather than the command line, where
    # /proc would expose them to every process on the live system
    env = {"PASSWORD": passphrase, "PATH": "/usr/bin:/bin"}
    if with_pin:
        pin = ctx.user_credentials.get("tpm_pin")
        if not pin:
            raise RuntimeError("TPM+PIN was chosen but no tpm_pin is in user_credentials.json")
        command.append("--tpm2-with-pin=yes")
        # systemd reads the new PIN from NEWPIN, which is why this can run
        # unattended at all - there is no terminal to prompt on here
        env["NEWPIN"] = pin
    command.append(str(device))

    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        env=env,
    )
    if result.returncode != 0:
        # a failed enrolment leaves the passphrase keyslot untouched, so the
        # system still boots; say so rather than failing the install
        error(
            "TPM enrolment failed; the passphrase still unlocks the disk: "
            f"{result.stderr.strip()}"
        )
        return

    add_crypttab_tpm_option(ctx, device)


def tpm_available() -> bool:
    """Whether systemd sees a usable TPM2 device.

    --tpm2-device=list prints a header row and one row per device, so an
    empty body means none.
    """
    result = subprocess.run(
        ["systemd-cryptenroll", "--tpm2-device=list"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return False
    return bool(result.stdout.strip().splitlines()[1:])


def luks_device(ctx: InstallContext) -> Path | None:
    """The block device holding the LUKS2 container."""
    handler = ctx.state["arch_config_handler"]
    for partition in arch.encrypted_partitions(handler.config):
        dev_path = getattr(partition, "dev_path", None)
        if dev_path:
            return Path(dev_path)
    return None


def add_crypttab_tpm_option(ctx: InstallContext, device: Path) -> None:
    """Write the crypttab entry sd-encrypt unlocks root from.

    archinstall needs no crypttab: it passes cryptdevice=...:root on the
    kernel command line, which only the busybox `encrypt` hook parses.
    sd-encrypt reads /etc/crypttab.initramfs, and nothing else creates it -
    the plain /etc/crypttab that systemd ships is a comment-only stub with
    no mapping to amend, which is why an earlier version of this function
    found "no mapping" and returned before switching the hooks.

    So the file is written outright rather than edited: this installer owns
    root's mapping, and there is no prior entry to preserve.
    """
    crypttab = ctx.target / "etc/crypttab.initramfs"
    crypttab.write_text(
        "# written by the AshlarOS installer: sd-encrypt unlocks root from\n"
        "# the TPM2 keyslot enrolled against PCR 7, passphrase as fallback\n"
        f"{mapper_name(ctx)} UUID={device_uuid(device)} none tpm2-device=auto\n"
    )
    info(f"› {crypttab.name}: root unlocks via TPM, passphrase as fallback")

    use_systemd_initramfs(ctx)
    use_sd_encrypt_cmdline(ctx, device)

    # the initramfs embeds crypttab.initramfs and the hook set, so it has to
    # be rebuilt for either to take effect at boot
    run_command(["arch-chroot", str(ctx.target), "mkinitcpio", "-P"])


def mapper_name(ctx: InstallContext) -> str:
    """The device-mapper name the root volume is unlocked as.

    It has to match what the bootloader entry and fstab already reference,
    so it is read back from the running mount rather than assumed.
    """
    if Path("/dev/mapper/root").exists():
        return "root"
    for entry in sorted(Path("/dev/mapper").iterdir()):
        if entry.name != "control":
            return entry.name
    raise RuntimeError("no device-mapper node for the unlocked root volume")


def device_uuid(device: Path) -> str:
    """The LUKS container's UUID, which is what crypttab names it by."""
    return subprocess.run(
        ["blkid", "-s", "UUID", "-o", "value", str(device)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def use_sd_encrypt_cmdline(ctx: InstallContext, device: Path) -> None:
    """Rewrite the boot entry's cryptdevice= for sd-encrypt.

    archinstall writes `cryptdevice=PARTUUID=...:root`, which only the
    busybox hook parses; sd-encrypt looks for rd.luks.*. Left alone the
    initramfs would come up with the crypttab entry but no idea which
    device it names, and drop to a rescue shell.
    """
    uuid = device_uuid(device)
    entries = sorted((ctx.target / "boot/loader/entries").glob("*.conf"))
    if not entries:
        error("no loader entries to amend; the boot line still names cryptdevice=")
        return

    for entry in entries:
        rewritten = []
        for line in entry.read_text().splitlines():
            if not line.startswith("options"):
                rewritten.append(line)
                continue
            kept = [
                word
                for word in line.split()
                if not word.startswith("cryptdevice=")
            ]
            kept.insert(1, f"rd.luks.name={uuid}=root")
            rewritten.append(" ".join(kept))
        entry.write_text("\n".join(rewritten) + "\n")
    info(f"› boot entries: rd.luks.name={uuid}=root")


def use_systemd_initramfs(ctx: InstallContext) -> None:
    """Swap the busybox encrypt hook for the systemd one.

    The stock HOOKS line uses `encrypt`, which is the busybox unlocker: it
    reads neither crypttab nor a TPM2 keyslot and always prompts. Only
    `sd-encrypt`, under the `systemd` init hook, honours tpm2-device=auto -
    so without this the enrolment above succeeds and changes nothing, which
    is exactly what booting the installed system showed.

    udev/keymap/consolefont have systemd equivalents; the whole set has to
    move together, because sd-encrypt requires systemd to have run.

    `autodetect` goes too, and that one is not cosmetic. It prunes the
    initramfs to the modules the machine running mkinitcpio is using - and
    mkinitcpio runs under arch-chroot on the live ISO, so the pruning is
    against the INSTALLER's hardware, not the target's. Measured on a real
    install: the initramfs carried exactly one DRM driver, bochs.ko, which
    is what the ISO's own -vga std adapter uses. A machine that boots on
    anything else (virtio_gpu under Gnome Boxes, i915, amdgpu) gets an
    initramfs with no driver for its display, and early KMS has nothing to
    bring up.

    The cost is a larger initramfs, since every module ships rather than
    the detected subset. That is the right trade for an image built on one
    machine and booted on another.
    """
    conf = ctx.target / "etc/mkinitcpio.conf"
    replacements = {
        "udev": "systemd",
        "keymap": "sd-vconsole",
        "encrypt": "sd-encrypt",
    }
    # sd-vconsole covers both font and keymap; autodetect is wrong here
    # because this runs on the installer's hardware, not the target's
    dropped = {"consolefont", "autodetect"}

    lines = []
    for line in conf.read_text().splitlines():
        if not line.startswith("HOOKS="):
            lines.append(line)
            continue
        hooks = line[len("HOOKS=("):].rstrip(")").split()
        rewritten = [replacements.get(h, h) for h in hooks if h not in dropped]
        # base and systemd together is a mkinitcpio warning: systemd
        # replaces base's early userspace outright
        rewritten = [h for h in rewritten if h != "base"]
        lines.append(f"HOOKS=({' '.join(rewritten)})")
    conf.write_text("\n".join(lines) + "\n")
    info("› initramfs: sd-encrypt, so the TPM keyslot is actually used")


def add_verbose_entry(ctx: InstallContext) -> None:
    """A second boot entry that says what went wrong.

    Nothing configures a serial console, so a boot that dies after the menu
    prints nothing anywhere the owner can reach: the serial log ends at the
    countdown and a black screen is the only symptom, on a machine whose
    owner has no way to get further.

    This copies each entry and keeps everything else - the same kernel, the
    same initramfs, the same root and LUKS options - adding a serial
    console and stripping `quiet` if anything put it there. It costs
    nothing on hardware with no serial port, and in a VM it puts the whole
    boot in the host's log, which is where a bug report can come from.

    No sort-key on either: measured with `bootctl list`, an entry that has
    one sorts ahead of every entry that does not, so giving the verbose
    copy a "later" key would make it the default boot rather than the
    second line. Filename order already puts the ordinary entry first.
    """
    entries = sorted((ctx.target / "boot/loader/entries").glob("*.conf"))
    if not entries:
        error("no loader entries to copy; there will be no verbose entry")
        return

    for entry in entries:
        # skip what this already wrote, or a re-run copies the copy
        if entry.stem.endswith("-verbose"):
            continue
        target = entry.with_name(f"{entry.stem}-verbose.conf")
        if target.exists():
            continue
        rewritten = []
        for line in entry.read_text().splitlines():
            if line.startswith("title"):
                rewritten.append(f"{line} (verbose, for diagnosing a failed boot)")
            elif line.startswith("options"):
                words = [w for w in line.split() if w not in ("quiet", "splash")]
                words.append("console=tty0")
                words.append("console=ttyS0,115200")
                rewritten.append(" ".join(words))
            else:
                rewritten.append(line)
        target.write_text("\n".join(rewritten) + "\n")
    info("› boot entries: a verbose one beside each, for a boot that fails")


def add_boot_logo(ctx: InstallContext) -> None:
    """Point the ordinary entries at the kernel that shows the logo first.

    ashlaros-boot-logo's mkinitcpio hook writes that kernel, for exactly the
    entries that name it, so this has to run before the last mkinitcpio.

    `quiet` because the first line printed replaces the logo. The verbose
    entry keeps the plain kernel as well as its messages, so there is
    always one entry that depends on none of this.
    """
    for entry in sorted((ctx.target / "boot/loader/entries").glob("*.conf")):
        if entry.stem.endswith("-verbose"):
            continue
        rewritten = []
        for old in entry.read_text().splitlines():
            line, words = old, old.split()
            if words[:1] == ["linux"] and words[1].startswith("/vmlinuz-"):
                line = f"linux /ashlaros-{words[1].removeprefix('/vmlinuz-')}.efi"
            elif words[:1] == ["options"] and "quiet" not in words:
                line = f"{line} quiet"
            rewritten.append(line)
        entry.write_text("\n".join(rewritten) + "\n")


def drop_missing_boot_logo(ctx: InstallContext) -> None:
    """Send any entry whose logo kernel was not written back to the plain one."""
    boot = ctx.target / "boot"
    for entry in sorted((boot / "loader/entries").glob("*.conf")):
        rewritten = []
        for old in entry.read_text().splitlines():
            line, words = old, old.split()
            if words[:1] == ["linux"] and words[1].startswith("/ashlaros-"):
                if not (boot / words[1].lstrip("/")).is_file():
                    base = words[1].removeprefix("/ashlaros-").removesuffix(".efi")
                    line = f"linux /vmlinuz-{base}"
                    error(f"no boot logo for {base}; it starts the plain kernel")
            rewritten.append(line)
        entry.write_text("\n".join(rewritten) + "\n")


def drop_autodetect(ctx: InstallContext) -> bool:
    """Remove the autodetect hook, whatever else the install did.

    Split out of use_systemd_initramfs because that one runs only on the
    TPM path and this has to happen on all of them. Idempotent: an install
    that already went through use_systemd_initramfs finds nothing to do.

    Returns whether the file changed, so the caller knows whether a
    rebuild is owed.
    """
    conf = ctx.target / "etc/mkinitcpio.conf"
    lines = []
    changed = False

    for line in conf.read_text().splitlines():
        if not line.startswith("HOOKS=") or "autodetect" not in line:
            lines.append(line)
            continue
        hooks = [h for h in line[len("HOOKS=("):].rstrip(")").split() if h != "autodetect"]
        lines.append(f"HOOKS=({' '.join(hooks)})")
        changed = True

    if changed:
        conf.write_text("\n".join(lines) + "\n")
        info("› initramfs: every module, not just the installer's hardware")
    return changed


def configure_boot_initramfs(ctx: InstallContext) -> None:
    """Get the initramfs right for the machine that will boot it.

    This was configure_splash, and the splash is gone (#106). What is left
    is the part that was never about branding: an initramfs built on the
    installer's hardware, an encrypted disk that unlocks, and a verbose
    entry to debug a boot that goes wrong.
    """
    # Before anything else, and on every install: autodetect prunes the
    # initramfs to the hardware mkinitcpio can see, and mkinitcpio runs
    # under arch-chroot on the live ISO - so it keeps the INSTALLER's
    # drivers. Only bochs, which is what the ISO's own -vga std uses.
    #
    # use_systemd_initramfs drops it, but its one caller is
    # add_crypttab_tpm_option, which runs only after a TPM enrolment.
    drop_autodetect(ctx)

    # The busybox initramfs asks for the passphrase from the `encrypt`
    # hook; the systemd one uses sd-encrypt, which is what the TPM path
    # already needed. Kept on every encrypted install, TPM or not: this is
    # the configuration both paths are tested on.
    device = luks_device(ctx) if ctx.encrypt else None
    if device is not None:
        use_systemd_initramfs(ctx)
        use_sd_encrypt_cmdline(ctx, device)

    # A second loader entry with quiet stripped and a serial console added,
    # so a boot that dies after the menu says so somewhere (#86).
    add_verbose_entry(ctx)

    # After the copy above, which has to keep the plain kernel.
    add_boot_logo(ctx)

    # Unconditional: the hook edits above may be no-ops on a re-run, but
    # the initramfs still has to be rebuilt for the target's own hardware,
    # and mkinitcpio is the only thing that does it.
    run_command(["arch-chroot", str(ctx.target), "mkinitcpio", "-P"])
    info("› initramfs: built for this machine")
    drop_missing_boot_logo(ctx)


def configure_login(ctx: InstallContext) -> None:
    """greetd with tuigreet, and autologin when it was asked for."""
    greetd_dir = ctx.target / "etc/greetd"
    greetd_dir.mkdir(parents=True, exist_ok=True)

    # Not "sway" bare: the shipped ~/.profile holds the session's
    # environment - QT_QPA_PLATFORM, the Qt platform theme, MOZ_ENABLE_WAYLAND,
    # EDITOR - and greetd execs its command directly, so a login shell is
    # the only thing in the chain that reads it.
    #
    # This gets those variables into sway. Getting them into the desktop
    # needs the other half: sway's autostart hands them to the systemd user
    # manager, because everything else here is a user unit and inherits the
    # manager's environment rather than sway's.
    session = "sh -lc sway"

    config = [
        "[terminal]",
        "vt = 1",
        "",
        "[default_session]",
        f'command = "tuigreet --time --remember --cmd \'{session}\'"',
        'user = "greeter"',
    ]

    if ctx.autologin:
        config += [
            "",
            "# autologin: the disk passphrase (or its TPM enrolment) is the",
            "# authentication that matters on a single-user machine",
            "[initial_session]",
            f'command = "{session}"',
            f'user = "{ctx.username}"',
        ]

    (greetd_dir / "config.toml").write_text("\n".join(config) + "\n")
    run_command(["arch-chroot", str(ctx.target), "systemctl", "enable", "greetd.service"])
    _unlock_keyring_at_login(ctx)


def _append_pam_lines(path: Path, lines: list[str]) -> None:
    """Add PAM lines to a stock file, once.

    Appended rather than replaced because both files are package-owned -
    /etc/pam.d/greetd by greetd and /etc/pam.d/passwd by shadow - so
    shipping either as package payload would be a file conflict, and
    overwriting one here would produce a .pacnew on the next upgrade of a
    package we do not control.
    """
    if not path.exists():
        return
    existing = path.read_text()
    new = [line for line in lines if line not in existing]
    if not new:
        return
    path.write_text(existing.rstrip("\n") + "\n" + "\n".join(new) + "\n")


def _insert_pam_lines_before_session(path: Path, lines: list[str]) -> None:
    """Add PAM lines to a stock file ahead of its first session line, once.

    For session modules that must run before the included session stack:
    pam_keyinit in system-login swaps in the user's session keyring, and
    anything after it can no longer see root's.
    """
    if not path.exists():
        return
    existing = path.read_text().splitlines()
    new = [line for line in lines if line not in existing]
    if not new:
        return
    at = next(
        (i for i, line in enumerate(existing) if line.split()[:1] == ["session"]),
        len(existing),
    )
    path.write_text("\n".join(existing[:at] + new + existing[at:]) + "\n")


def _unlock_keyring_at_login(ctx: InstallContext) -> None:
    """Unlock the login keyring with the password already being typed.

    gnome-keyring is installed on every machine and its daemon starts, but
    without PAM the keyring is never unlocked - so the first thing wanting
    a secret (a saved browser password, a Wi-Fi PSK, an ssh key) prompts
    for a keyring password the user may never have set deliberately.

    `optional` on both lines is deliberate and load-bearing: a keyring
    failure must never be able to deny a session. Authentication is
    decided by the system-local-login stack these files include; this only
    hands that password on to the keyring afterwards.
    """
    pam_dir = ctx.target / "etc/pam.d"

    # greetd: unlock at login. auto_start creates the keyring on first
    # login for a user who has none yet.
    _append_pam_lines(
        pam_dir / "greetd",
        [
            "auth       optional     pam_gnome_keyring.so",
            "session    optional     pam_gnome_keyring.so auto_start",
        ],
    )

    # passwd: keep the keyring password in step with the account password.
    # The one that gets forgotten, and whose absence fails weeks later -
    # `passwd` changes the account password, the keyring keeps the old
    # one, and unlocking silently stops working with no obvious cause.
    _append_pam_lines(
        pam_dir / "passwd",
        ["password   optional     pam_gnome_keyring.so"],
    )

    # Autologin means no password is typed, so without more PAM has nothing
    # to unlock with. When the disk opens with a typed passphrase - which
    # the configurator makes the user password, so it is also the keyring
    # password - systemd-cryptsetup caches it in root's kernel keyring as
    # "cryptsetup" for 150 seconds, and pam_fde_boot_pw hands it to
    # pam_gnome_keyring when the autologin session opens. greetd.service
    # already sets KeyringMode=shared, which is what lets greetd see it.
    #
    # The lines go ahead of the session include, for two reasons. pam_keyinit
    # in that include replaces the session keyring, after which root's
    # "cryptsetup" key is out of reach. And the pam_succeed_if line skips
    # the injection for the greeter: it runs this same stack as a system
    # user, and a greeter started inside those 150 seconds - a session that
    # crashed straight after boot - would get a login keyring of its own,
    # encrypted with the user's password.
    #
    # A later `passwd` moves the keyring password (the passwd line above)
    # but not the disk passphrase; from then on the injected passphrase is
    # refused, optional does its job, and the keyring prompts as before.
    #
    # Written for TPM installs too. The TPM unlocks with nothing typed and
    # there is then no key - the module logs that and changes nothing - but
    # PCR 7 moves with every Secure Boot or dbx change, and each boot after
    # that falls back to the passphrase, which this then passes on.
    #
    # TPM + PIN caches the PIN instead, as "luks2-pin": systemd-cryptsetup
    # tries libcryptsetup's token plugins before anything TPM-specific, and
    # that is the name it asks under. "tpm2-pin" is the name on the path it
    # falls back to when the plugins are missing. Passed on only when
    # the PIN IS the password: otherwise the first autologin would create
    # the login keyring with the PIN, which a password login and `passwd`
    # could never open again. The keys never hold different values then,
    # so which module line runs last does not matter.
    if ctx.autologin and ctx.encrypt:
        injections = []
        pin = ctx.user_credentials.get("tpm_pin")
        pin_is_password = (
            ctx.tpm_unlock == "pin"
            and pin
            and pin == ctx.user_credentials.get("encryption_password")
        )
        if pin_is_password:
            injections += [
                f"session    optional     pam_fde_boot_pw.so inject_for=gkr keyname={name}"
                for name in ("luks2-pin", "tpm2-pin")
            ]
        injections.append("session    optional     pam_fde_boot_pw.so inject_for=gkr")
        _insert_pam_lines_before_session(
            pam_dir / "greetd",
            [
                f"session    [success={len(injections)} default=ignore] "
                "pam_succeed_if.so quiet uid < 1000",
                *injections,
            ],
        )
        if ctx.tpm_unlock == "none":
            info("› keyring: unlocked at autologin with the disk passphrase")
        elif pin_is_password:
            info("› keyring: unlocked at autologin with the TPM PIN, which is the password")
        else:
            info("› keyring: unlocked at autologin when the disk falls back to its passphrase")
    elif ctx.autologin:
        # The alternative is a blank keyring password, which stores its
        # contents unencrypted - not something to do silently on a user's
        # behalf, even with the disk encrypted.
        info("› keyring: autologin types no password, so it prompts on first use")


# fwupd.service is deliberately absent: it is Type=dbus with a D-Bus
# activation file and no [Install] section, so it cannot be enabled and
# does not need to be - it starts when something talks to it.
#
# fwupd-refresh.timer only downloads LVFS metadata. Applying an update
# stays an explicit `fwupdmgr update`: a bad capsule bricks a board, and
# there is no rollback from the OS side on hardware we do not control.
SERVICES = (
    "NetworkManager.service",
    "bluetooth.service",
    "systemd-timesyncd.service",
    "fwupd-refresh.timer",
    # printing, and the mDNS responder that finds a network printer without
    # anyone typing an address
    "cups.service",
    "avahi-daemon.service",
    # Both carry [Install] sections, so neither starts on its own -
    # power-profiles-daemon is Type=dbus but is still WantedBy graphical,
    # and the cleanup service is what removes the kept module trees.
    "power-profiles-daemon.service",
    "linux-modules-cleanup.service",
    "ufw.service",
    # The daemon, not tailscale-wait-online.service: that one blocks boot
    # until the node is logged in, which on a fresh install never happens.
    #
    # A logged-out node peers with nothing, so enabling this by default
    # exposes no surface. Once someone does log in, tailscale inserts its
    # own ts-input jump at position 1 of INPUT and accepts anything arriving
    # on tailscale0 - ahead of ufw's rules. That is tailscale working as
    # designed and it is the point of joining a tailnet: an authenticated
    # network whose peers are meant to reach you.
    "tailscaled.service",
)


# systemd's own preset (90-systemd.preset) enables systemd-networkd and its
# wait-online unit, and the first boot applies it, so an install came up
# with two network managers. networkd manages nothing - NetworkManager has
# every link - but whatever pulls in network-online.target (fwupd-refresh,
# the keyring WKD sync) then waited the full two minutes for networkd and
# left a failed unit behind. Masked rather than disabled: a preset only
# ever enables, and a disabled unit is exactly what the first boot's
# preset pass turns back on.
#
# Every unit the service's Also= enables with it, sockets included: a
# socket left listening would activate a masked service and fail on each
# connection instead of never being there.
PRESET_CONFLICTS = (
    "systemd-networkd.service",
    "systemd-networkd-wait-online.service",
    "systemd-networkd.socket",
    "systemd-networkd-varlink.socket",
    "systemd-networkd-varlink-metrics.socket",
    "systemd-networkd-resolve-hook.socket",
)


def enable_services(ctx: InstallContext) -> None:
    for service in SERVICES:
        run_command(["arch-chroot", str(ctx.target), "systemctl", "enable", service])
    run_command(["arch-chroot", str(ctx.target), "systemctl", "mask", *PRESET_CONFLICTS])


# Snapper's own template keeps 50 numbered snapshots and creates a timeline
# one every hour forever. On a root subvolume that is a disk that fills up
# quietly, so the numbers below are the retention policy rather than a
# preference: a bounded number of snapshots around package transactions,
# and no timeline at all.
SNAPPER_ROOT_CONFIG = {
    # snap-pac brackets every pacman transaction, so updates are what
    # produce snapshots here - not the clock
    "TIMELINE_CREATE": "no",
    "TIMELINE_CLEANUP": "yes",
    "NUMBER_CLEANUP": "yes",
    # half an hour before a snapshot may be cleaned. Measured on a real
    # install: twenty transactions in four minutes leave 82 snapshots and
    # cleanup removes none of them, because every one is younger than this
    # - the count only falls to the limit once they age past it. That is
    # the intended behaviour (an update that breaks the machine must still
    # have its snapshot half an hour later) but it means the bound is
    # NUMBER_LIMIT plus whatever half an hour of transactions produces,
    # not NUMBER_LIMIT.
    "NUMBER_MIN_AGE": "1800",
    "NUMBER_LIMIT": "12",
    "NUMBER_LIMIT_IMPORTANT": "6",
    # stop making snapshots rather than fill the disk: below these the
    # cleanup runs harder, and a machine that cannot boot for lack of space
    # is worse than one missing its oldest snapshot
    "SPACE_LIMIT": "0.3",
    "FREE_LIMIT": "0.2",
}


def configure_snapshots(ctx: InstallContext) -> None:
    """Configure snapper, when the root is btrfs.

    The configurator offers ext4 as well, so this has to be a no-op there
    rather than a failure - nothing in the update path may depend on
    snapshots existing.

    create-config makes /.snapshots itself; the subvolume layout the
    configurator asks archinstall for (@ for root, @home separate) is what
    makes a root rollback leave $HOME alone.
    """
    fstype = subprocess.run(
        ["findmnt", "-no", "FSTYPE", str(ctx.target)],
        capture_output=True,
        text=True,
    ).stdout.strip()
    if fstype != "btrfs":
        info(f"› root is {fstype or 'not btrfs'}, so snapshots are not configured")
        return

    result = subprocess.run(
        ["arch-chroot", str(ctx.target), "snapper", "--no-dbus", "-c", "root",
         "create-config", "/"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        # not fatal: an installed system without snapshots still boots, and
        # ashlaros-snapshot says loudly that it has no config rather than
        # pretending a snapshot was taken
        error(f"snapper create-config failed: {result.stderr.strip()}")
        return

    config = ctx.target / "etc/snapper/configs/root"
    lines = config.read_text().splitlines()
    for index, line in enumerate(lines):
        key = line.split("=", 1)[0]
        if key in SNAPPER_ROOT_CONFIG:
            lines[index] = f'{key}="{SNAPPER_ROOT_CONFIG[key]}"'
    config.write_text("\n".join(lines) + "\n")

    # the timeline timer is what the config just turned off; cleanup is what
    # enforces the numbers above
    run_command(
        ["arch-chroot", str(ctx.target), "systemctl", "enable", "snapper-cleanup.timer"]
    )
    info("› snapshots configured, keeping 12 around package transactions")


def configure_firewall(ctx: InstallContext) -> None:
    """Deny incoming, allow outgoing.

    A desktop listens for nothing by default, so the policy costs nothing
    and the machine stops answering whatever a hotel or conference network
    probes for. Enabling ufw.service without this leaves the defaults ufw
    ships, which is a firewall that is running and permitting everything.

    No hole for mDNS: ufw's before.rules already ACCEPTs udp to
    224.0.0.251:5353, and ufw-not-local RETURNs on MULTICAST before the
    drop, so .local resolution and printer discovery survive. Checked
    against the shipped rules rather than assumed, because a firewall that
    silently breaks printing is worse than no firewall.

    Printing itself needs no hole either: cups talks outbound to a printer,
    and only sharing a local queue would need 631 inbound.
    """
    for args in (
        ["default", "deny", "incoming"],
        ["default", "allow", "outgoing"],
        # `ufw default` writes policy and nothing else: ENABLED stays "no"
        # in /etc/ufw/ufw.conf, and ufw.service honours that flag - so
        # enabling the unit alone starts a firewall that is switched off.
        # Verified on an installed machine, where `ufw status` read
        # "inactive" with the service enabled.
        #
        # --force because `ufw enable` prompts about disrupting ssh, and
        # there is no one at the other end of an install.
        ["--force", "enable"],
    ):
        run_command(["arch-chroot", str(ctx.target), "ufw", *args])
    info("› firewall active: denies incoming, allows outgoing")


def configure_mdns(ctx: InstallContext) -> None:
    """Teach the resolver about .local names.

    Installing nss-mdns drops the libraries in and changes nothing: the
    `hosts:` line decides what glibc actually consults, and Arch ships it
    without mdns. So avahi answers on D-Bus while `ping printer.local`
    still fails, which looks like a broken printer rather than an unedited
    config file.

    mdns4_minimal goes before `resolve`, and carries [NOTFOUND=return] so a
    name that is not on the link falls through to DNS instead of ending the
    lookup.
    """
    nsswitch = ctx.target / "etc/nsswitch.conf"
    lines = nsswitch.read_text().splitlines()
    for index, line in enumerate(lines):
        if not line.startswith("hosts:"):
            continue
        if "mdns" in line:
            return
        entries = line.split()
        # after `files`/`myhostname` if present, so a local override still
        # wins, and before `resolve` and `dns`, which is the point
        cut = next(
            (i for i, e in enumerate(entries) if e in ("resolve", "dns")),
            len(entries),
        )
        entries.insert(cut, "mdns4_minimal [NOTFOUND=return]")
        lines[index] = " ".join(entries)
        nsswitch.write_text("\n".join(lines) + "\n")
        info("› .local names resolve over mdns")
        return
    error("no hosts: line in nsswitch.conf - .local names will not resolve")


def run_hardware_detection(ctx: InstallContext) -> None:
    """Let chwd configure this machine's hardware - all of it, not the GPU.

    This asked for `-a 0300`, PCI class 0300, display controllers. chwd
    ships six profile sets and that used one of them: network_drivers
    (Broadcom wireless, with an exact device-id list, a module blacklist
    and an initramfs rebuild), t2-macbook, power_management, handhelds,
    and profiles/usb/fprint were all being discarded (#66).

    `-a` takes the class id as an OPTIONAL argument - `[<classid>]` in
    --help, checked against the shipped 1.24.1 rather than inferred - and
    bare it means "any", which walks every PCI and USB device that has a
    profile. ai_sdk is gated behind its own --ai_sdk flag, so widening
    does not pull in an AI toolchain.

    It also gets quieter, not noisier: with a specific class id a device
    with no profile logs "No config found for device"; under any that is
    deliberately suppressed.

    A machine chwd has no profile for is still not a failure - the
    kernel's built-in drivers bring up a display - which is why this
    reports and returns rather than raising.
    """
    result = subprocess.run(
        ["arch-chroot", str(ctx.target), "chwd", "-a"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        error(f"chwd found no profile to install: {result.stderr.strip()}")
        return
    info("› chwd configured the hardware it recognised")


def lock_boot_editor(ctx: InstallContext) -> None:
    """Turn off systemd-boot's kernel command-line editor.

    It defaults to on, and on a machine whose TPM unlocks the disk that is
    a full compromise in about fifteen seconds: press `e` at the menu,
    append init=/bin/bash, boot to a root shell on the decrypted
    filesystem. The TPM releases the key because PCR 7 measures Secure
    Boot policy, and editing a command line does not change Secure Boot
    policy (#63).

    Amended, never clobbered: archinstall writes this file - read off a
    real install, it carries `timeout 3` - and rewriting it wholesale
    would silently drop that.

    This does not make TPM unlock sound. With Secure Boot off, an attacker
    boots their own binary and never sees this menu; even with it on, PCR 7
    measures neither the kernel nor the initramfs. Those belong to the
    enrolment-policy question. This closes the free one.
    """
    esp = ctx.target / ctx.esp_mount.lstrip("/")
    conf = esp / "loader/loader.conf"
    conf.parent.mkdir(parents=True, exist_ok=True)

    note = "# the cmdline editor is a root shell on a TPM-unlocked disk (#63)"
    lines = conf.read_text().splitlines() if conf.exists() else []
    kept = [
        line
        for line in lines
        # Both, or a re-run stacks a second copy of the comment while the
        # setting itself stays correct - which is how this was caught.
        # An existing `editor` setting is the thing being overridden.
        if line.strip() != note
        and not line.strip().lstrip("#").strip().startswith("editor")
    ]
    kept.append(note)
    kept.append("editor no")
    conf.write_text("\n".join(kept) + "\n")
    info("› boot menu: the command-line editor is off")


def validate_boot(ctx: InstallContext) -> None:
    """Fail here rather than at the boot menu.

    A missing loader entry is the one failure mode that looks like a
    successful install right up until the machine does not boot.
    """
    esp = ctx.target / ctx.esp_mount.lstrip("/")
    entries = sorted((esp / "loader/entries").glob("*.conf"))
    if not entries:
        raise RuntimeError(f"no systemd-boot entries were written to {esp}/loader/entries")

    efi = esp / "EFI/systemd/systemd-bootx64.efi"
    if not efi.exists():
        raise RuntimeError(f"{efi} is missing; the ESP holds no bootloader")

    info(f"› {len(entries)} boot entry/entries and systemd-boot present on the ESP")
