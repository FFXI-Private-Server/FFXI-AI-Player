import ctypes
import math
import threading
from pathlib import Path

F = ctypes.POINTER(ctypes.c_float)
# PyDLL: one call at a time, because the helper reuses its buffers and the players are threads
lib = ctypes.PyDLL(str(Path(__file__).with_name("libnav.so")))
lib.nav_load.restype = ctypes.c_void_p
lib.nav_load.argtypes = [ctypes.c_char_p, ctypes.c_int]
lib.nav_free.argtypes = [ctypes.c_void_p]
lib.nav_path.argtypes = [ctypes.c_void_p, F, F, F, ctypes.c_int]
lib.nav_random.argtypes = [ctypes.c_void_p, F, ctypes.c_float, F]
lib.nav_floor.argtypes = [ctypes.c_void_p, F, ctypes.c_float, F]
lib.nav_height.argtypes = [ctypes.c_void_p, F, F]
MAX = 1024
# Places where the server's mesh has a hole that players walk across
GAPS = {"zeruhn_mines": [((-62.7, 2.0, -12.0), (-62.2, 2.8, -16.7))]}

DROPS = {}              # place -> [(top, bottom)]: where people drop down, see drops.py


meshes, lock = {}, threading.Lock()     # (file, with ledges?) -> [handle, how many use it]: players in one zone share its mesh


def borrow(file, climbing):
    with lock:
        mesh = meshes.get((file, climbing))
        if not mesh:
            handle = lib.nav_load(file, climbing)
            if not handle:
                return None
            mesh = meshes[file, climbing] = [handle, 0]
        mesh[1] += 1
        return mesh[0]


def give_back(file, climbing):
    with lock:
        mesh = meshes[file, climbing]
        mesh[1] -= 1
        if not mesh[1]:
            lib.nav_free(meshes.pop((file, climbing))[0])


def point(p):
    return (ctypes.c_float * 3)(*p)


def distance(a, b):
    """Flat distance; heights differ a little between the mesh and the server."""
    return math.hypot(a[0] - b[0], a[2] - b[2])


def apart(a, b):
    """Like distance, but someone on another floor isn't near."""
    height = abs(a[1] - b[1])
    return max(distance(a, b), height) if height > 4 else distance(a, b)


class Nav:
    def __init__(self, path):
        self.place = Path(path).stem.lower()
        self.gaps = GAPS.get(Path(path).stem.lower(), ())
        self.file, self.climbing = str(path).encode(), None     # climbing: the same mesh with ledges that go up, loaded when needed
        self.handle = borrow(self.file, 0)
        if not self.handle:
            raise OSError(f"can't load {path}")

    def close(self):
        if self.handle:
            give_back(self.file, 0)
        if self.climbing:
            give_back(self.file, 1)
        self.handle = self.climbing = None

    def path(self, a, b):
        """The way a player would walk. Climbs a ledge only if there is no other way: some are just steep spots."""
        found = self.walk(a, b) or self.down(a, b)
        if not found:
            self.climbing = self.climbing or borrow(self.file, 1)
            found = self._path(a, b, self.climbing)
        return found

    def down(self, a, b):
        """A way that drops down somewhere the map has no link, but people have jumped."""
        best = []
        for top, bottom in DROPS.get(self.place, ()):
            first = self.walk(a, top)
            second = self.walk(bottom, b) if first else []
            if second and (not best or len(first) + len(second) < len(best)):
                best = first + second
        return best

    def floor(self, p, reach):
        """The height of the ground exactly here, or None."""
        y = ctypes.c_float()
        return y.value if lib.nav_floor(self.handle, point(p), reach, ctypes.byref(y)) else None

    def edge_above(self, a, b, reach=30):
        """Someone at b is below a: (top, bottom) of the nearest open edge to drop down from, or None.
        Open means that nothing is above the bottom, and there is ground to stand on right next to that."""
        def above(x, z):
            for up in range(5, 41, 3):
                y = self.floor((x, b[1] - up, z), 1.5)
                if y is not None:
                    return y
            return None
        cells = sorted((math.hypot(i, j), i, j) for i in range(-reach, reach + 1) for j in range(-reach, reach + 1) if math.hypot(i, j) <= reach)
        tried = 0
        for _, i, j in cells:
            x, z = b[0] + i, b[2] + j
            low = self.floor((x, b[1], z), 3)
            if low is None or above(x, z) is not None:
                continue
            # A crack in the map isn't a hole: there has to be room to fall
            if sum(self.floor((x + k, b[1], z + m), 3) is not None and above(x + k, z + m) is None for k in (-1, 0, 1) for m in (-1, 0, 1)) < 5:
                continue
            for dx, dz in ((1.5, 0), (-1.5, 0), (0, 1.5), (0, -1.5)):
                high = above(x + dx, z + dz)
                if high is None:
                    continue
                tried += 1
                top, bottom = (x + dx, high, z + dz), (x, low, z)
                if self.walk(bottom, b) and self.walk(a, top):
                    return top, bottom
                if tried > 60:
                    return None
        return None

    def there_and_back(self, a, b):
        """Can b be walked to, and back, without climbing? Ledges can be dropped down but not climbed."""
        return bool(self.walk(a, b) and self.walk(b, a))

    def walk(self, a, b):
        found = self._path(a, b)
        for gap in self.gaps if not found else ():
            for near, far in (gap, gap[::-1]):
                first, second = self._path(a, near), self._path(far, b)
                if first and second:
                    return first + second
        return found

    def _path(self, a, b, mesh=None):
        out = (ctypes.c_float * (MAX * 3))()
        n = lib.nav_path(mesh or self.handle, point(a), point(b), out, MAX)
        return [tuple(out[i * 3:i * 3 + 3]) for i in range(n)]

    def random(self, around, radius):
        out = (ctypes.c_float * 3)()
        return tuple(out) if lib.nav_random(self.handle, point(around), radius, out) else None

    def height(self, p):
        y = ctypes.c_float()
        return y.value if lib.nav_height(self.handle, point(p), ctypes.byref(y)) else p[1]
