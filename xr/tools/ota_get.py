#!/usr/bin/env python3
"""Extract files from the read-only OTA/GSI ext4 images.

usage: ota_get.py OUTDIR partition/path ...     (v2.10 OTA)   |   ota_get.py --grep REGEX partition
Paths are relative to the partition, for example system_ext/lib64/libossdk.oculus.so.
"""
import importlib.util
import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
V210 = REPO / "artifacts" / "ota" / "extracted" / "q2_52371960014100150"


def reader_type():
    spec = importlib.util.spec_from_file_location("hzos_ext4", REPO / "vendor/meta/hollywood/extract-files.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.Ext4Image


class Images:
    """Cached readers for the partitions of one build."""

    def __init__(self, root=V210):
        self.root, self.type, self.open = root, reader_type(), {}

    def image(self, partition):
        if partition not in self.open:
            self.open[partition] = self.type(self.root / f"{partition}.img")
        return self.open[partition]

    def read(self, path):
        partition, inner = path.split("/", 1)
        return b"".join(self.image(partition).chunks(inner))

    def has(self, path):
        partition, inner = path.split("/", 1)
        return self.image(partition).is_file(inner)


if __name__ == "__main__":
    images = Images()
    if sys.argv[1] == "--grep":
        for name in images.image(sys.argv[3]).paths():
            if re.search(sys.argv[2], name):
                print(f"{sys.argv[3]}/{name}")
        raise SystemExit
    for path in sys.argv[2:]:
        target = pathlib.Path(sys.argv[1]) / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(images.read(path))
        print(path, target.stat().st_size)
