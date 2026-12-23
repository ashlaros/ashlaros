"""Tell the page how much of the disk to fetch ahead: ahead.py IMAGE COUNT ID

disk.sh has put what nearly every visit reads first, as /.first/10000 and up;
COUNT of those are worth having early. Where they end goes in unkernel's own
header, in the kilobyte erofs leaves free at the start of a disk.
"""

import re
import struct
import subprocess
import sys

MB = 2**20
image, count, image_id = sys.argv[1], int(sys.argv[2]), sys.argv[3]

end = 0
last = 0
for n in range(10000, 10000 + count):
    dump = subprocess.run(
        ["dump.erofs", f"--path=/.first/{n}", "-e", image], capture_output=True, text=True
    ).stdout
    # "0:  0.. 331192 | 331192 :  23769088.. 23896064 | 126976"; the second
    # pair is the place on the disk
    for start, stop in re.findall(r":\s*(\d+)\.\.\s*(\d+)\s*\|\s*\d+\s*$", dump, re.M):
        # Every visitor downloads up to here, so a file that is not where it
        # was put must stop the build rather than stretch this.
        if int(start) > last + 8 * MB:
            sys.exit(f"/.first/{n} is not next to the others: {start}")
        last = int(start)
        end = max(end, int(stop))

with open(image, "r+b") as f:
    size = f.seek(0, 2)
    ahead = min(-(-end // MB) * MB, size)
    f.seek(0)
    if f.read(1024).strip(b"\0"):
        sys.exit("the header space is taken")
    if ahead > MB:
        header = struct.pack(
            "<8sIIQQ32s64sQ", b"KWDISTRO", 1, 136, size, MB, b"ashlaros", image_id.encode(), ahead
        )
        f.seek(0)
        f.write(header)
print(
    f"{size / 1e6:.0f} MB, of which the page fetches {ahead / 1e6:.0f} MB ahead", file=sys.stderr
)
