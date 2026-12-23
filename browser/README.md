# AshlarOS in a browser tab

The real desktop - sway, the bar, the shell, from the published aarch64
packages - running on the visitor's own computer, with no server behind it.

The kernel is [unkernel](https://github.com/pithings/unkernel), Linux compiled
to WebAssembly, which runs ordinary aarch64 programs. Starting a desktop there
takes the better part of a minute, so the build does that once and saves the
running machine; the page downloads and resumes it.

    browser/build.sh ~/.cache/ashlar-browser        # needs docker; FAST=1 for a quick one
    node browser/serve.mjs ~/.cache/ashlar-browser  # http://localhost:8930/
    node browser/test/drive.mjs http://localhost:8930/ /tmp/shots
    node --test browser/test/keys.test.mjs

| | |
|---|---|
| `root.sh` | installs the packages, signatures checked, without running any of them |
| `disk.sh` | turns them into the disk, what a visit reads first |
| `snapshot.mjs` | boots it, waits for the desktop to settle, saves the machine |
| `trace.mjs` | records what a visit reads, into `hot-files` (`build.sh WORK trace`, then build again) |
| `guest/ashlar-screen.c` | copies what changed on sway's output to the page's screen |
| `guest/ashlar-shell.c` | keeps a zsh started ahead of time for the next terminal |
| `page/` | the page: `keys.mjs` decides who gets a key press |
| `upload.py` | publishes a build and deletes old ones |

It is published at https://ashlaros.download/try, and is not linked from
anywhere yet. `.github/workflows/browser.yml` builds it, visits it with
`test/drive.mjs`, uploads it with `upload.py` and visits it again there. It runs
when something here changes, after packages are published, and weekly. The
worker's part is `worker/src/try.js`.

The disk and the saved machine belong together: the page refuses a pair that
does not match, and each build is uploaded into a directory of its own. Serving
them needs `Cross-Origin-Opener-Policy: same-origin`
and `Cross-Origin-Embedder-Policy: require-corp`, range requests on the disk,
and `Content-Encoding: br` on the saved machine.
