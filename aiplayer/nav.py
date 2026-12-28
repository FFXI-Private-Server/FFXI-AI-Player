import ctypes
import math
from pathlib import Path

F = ctypes.POINTER(ctypes.c_float)
# PyDLL: one call at a time, because the helper reuses its buffers and the players are threads
lib = ctypes.PyDLL(str(Path(__file__).with_name("libnav.so")))
lib.nav_load.restype = ctypes.c_void_p
lib.nav_load.argtypes = [ctypes.c_char_p, ctypes.c_int]
lib.nav_free.argtypes = [ctypes.c_void_p]
lib.nav_path.argtypes = [ctypes.c_void_p, F, F, F, ctypes.c_int]
lib.nav_random.argtypes = [ctypes.c_void_p, F, ctypes.c_float, F]
lib.nav_height.argtypes = [ctypes.c_void_p, F, F]
MAX = 1024
# Places where the server's mesh has a hole that players walk across
GAPS = {"zeruhn_mines": [((-62.7, 2.0, -12.0), (-62.2, 2.8, -16.7))]}


def point(p):
    return (ctypes.c_float * 3)(*p)


def distance(a, b):
    """Flat distance; heights differ a little between the mesh and the server."""
    return math.hypot(a[0] - b[0], a[2] - b[2])


class Nav:
    def __init__(self, path):
        self.gaps = GAPS.get(Path(path).stem.lower(), ())
        self.file, self.climbing = str(path).encode(), None     # climbing: the same mesh with ledges that go up, loaded when needed
        self.handle = lib.nav_load(self.file, 0)
        if not self.handle:
            raise OSError(f"can't load {path}")

    def close(self):
        lib.nav_free(self.handle)
        if self.climbing:
            lib.nav_free(self.climbing)
        self.handle = self.climbing = None

    def path(self, a, b):
        """The way a player would walk. Climbs a ledge only if there is no other way: some are just steep spots."""
        found = self.walk(a, b)
        if not found:
            self.climbing = self.climbing or lib.nav_load(self.file, 1)
            found = self._path(a, b, self.climbing)
        return found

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
