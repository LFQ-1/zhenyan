import io
import zipfile
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image

FILE = Path(__file__).with_name("bluecards.npz")


def feature(im):
    return np.asarray(
        im.convert("RGB").resize((32, 32)).crop((5, 7, 27, 23)), dtype=np.float32
    )


@lru_cache(maxsize=1)
class Cards:
    def __init__(self):
        with np.load(FILE) as data:
            self.names = data["names"].tolist()
            self.lib = data["features"]

    def rank(self, im):
        dist = np.abs(self.lib - feature(im)).mean(axis=(1, 2, 3))
        i = dist.argmin()
        name = self.names[i]
        other = dist[self.labels != name].min()
        return name, float(dist[i]), float(other - dist[i])

    @property
    def labels(self):
        if not hasattr(self, "_labels"):
            self._labels = np.asarray(self.names)
        return self._labels

    def match(self, im):
        return self.rank(im)[:2]

    def strongholds(self, im):
        # A visible card must win against other building types, not just levels.
        import tray

        hits = {}
        for x in tray.cells(im):
            if not 69 < x < 1330:
                continue
            c = round(x)
            name, d, gap = self.rank(im.crop((c - 69, 771, c + 69, 913)))
            if name in ("town_hall", "clan_castle") and d < 32 and gap >= 6:
                if name in hits:
                    return {}
                hits[name] = x
        if (
            len(hits) == 2
            and abs(hits["clan_castle"] - hits["town_hall"] - tray.PITCH) > 3
        ):
            return {}
        return hits

    def scan(self, im):
        import tray

        for x in tray.cells(im):
            if 69 < x < 1330:
                c = round(x)
                name, d = self.match(im.crop((c - 69, 771, c + 69, 913)))
                yield x, name, d


if __name__ == "__main__":
    import sys

    with zipfile.ZipFile(sys.argv[1]) as z:

        def samples(folder):
            for f in z.namelist():
                if f.startswith(folder + "/") and f.endswith(".png"):
                    yield f.split("/")[1], Image.open(io.BytesIO(z.read(f)))

        names, features = zip(*[(n, feature(im)) for n, im in samples("蓝卡数据集")])
        np.savez_compressed(FILE, names=names, features=features)
        model = Cards()
        rows = [(n, *model.match(im)) for n, im in samples("验证集")]
        print(
            len(names),
            len(set(names)),
            len(rows),
            sum(n == m for n, m, d in rows),
            [(n, m, round(d)) for n, m, d in rows if n != m][:12],
        )
