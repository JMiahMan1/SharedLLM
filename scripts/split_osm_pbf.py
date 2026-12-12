#!/usr/bin/env python3
"""Split an OSM extract into chunks for Nominatim's add-data.

Run inside the Nominatim container (it has pyosmium). Each chunk is loaded
by its own add-data run, which is the point: a single run over a whole
state keeps one Postgres connection open while the place_insert trigger
leaks memory outside Postgres's own accounting (about 270 bytes per OSM
object), and the container was OOM killed partway through every state on
2026-12-12, at 4 GB and at 6 GB. A fresh connection per chunk frees it.
The default is 1M objects per chunk: 2M still ran out of memory in
Denver's part of Colorado.

Objects keep the file's order (nodes, then ways, then relations), so a way
in a later chunk finds its nodes in osm2pgsql's middle tables from an
earlier one.

Usage: split_osm_pbf.py INPUT.osm.pbf OUTPUT_PREFIX [OBJECTS_PER_CHUNK]
Prints one chunk path per line.
"""
import sys

import osmium


class Splitter(osmium.SimpleHandler):
    def __init__(self, prefix: str, size: int) -> None:
        super().__init__()
        self.prefix = prefix
        self.size = size
        self.count = 0
        self.paths: list[str] = []
        self.writer = None

    def _writer(self):
        if self.writer is None or self.count >= self.size:
            if self.writer is not None:
                self.writer.close()
            path = f"{self.prefix}-{len(self.paths):03d}.osm.pbf"
            self.paths.append(path)
            self.writer = osmium.SimpleWriter(path)
            self.count = 0
        self.count += 1
        return self.writer

    def node(self, n) -> None:
        self._writer().add_node(n)

    def way(self, w) -> None:
        self._writer().add_way(w)

    def relation(self, r) -> None:
        self._writer().add_relation(r)

    def close(self) -> None:
        if self.writer is not None:
            self.writer.close()


def main() -> int:
    if len(sys.argv) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    size = int(sys.argv[3]) if len(sys.argv) > 3 else 1_000_000
    splitter = Splitter(sys.argv[2], size)
    splitter.apply_file(sys.argv[1])
    splitter.close()
    print("\n".join(splitter.paths))
    return 0


if __name__ == "__main__":
    sys.exit(main())
