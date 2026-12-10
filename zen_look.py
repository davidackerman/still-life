"""The zen garden look (as the zen garden Shorts): the board as pale raked sand, every living cell a round satin
river stone, the rake lines running in straight rows and circling each stone.

Everything is drawn from tiles, one per cell, baked once per cell size (a few seconds, numpy only) and then laid
out per frame with one gather, as cheap as the knitted look. A cell's tile depends on its own state and which of
its 8 neighbours hold stones (their rings and soft shadows reach into it), so a tile is keyed by

    dead cell:  (the 8 neighbours, how deep its dimple is: 0 none .. 3 a stone just sank)
    stone:      (the 8 neighbours, its mineral, its shape)

Every stone's ring, shadow and dimple stays within 1.5 cells of its centre, so neighbouring tiles always agree at
their edges: the rake lines run unbroken across the board. Minerals (the zen sand v2 palette): unpainted cells are
speckled granite, jade, rose quartz or red jasper by a fixed hash of their place; painted cells take a muted mineral
tint of their paint; a dead universe's stones are grey (and its sand drained of colour). Small stones (SMALLS) are
the half-way frame of a generation's change: a newborn stone rising out of the sand, a dying one sinking.

Baked tiles are also kept on disk (_cache_path), so a restart doesn't bake them again. Petals: a few cherry petals
drifting over the finished frame, touching only their own pixels. The live page uses the same tiles (docs/zen,
export()).
"""
from __future__ import annotations

import json
import os

import numpy as np

SS = 4  # supersampling while baking (each tile is drawn 4x bigger, then averaged down)
STONE_R = 0.45  # a stone's radius, in cells: a stone fills about 90% of its cell
STONE_R_SMALL = 0.47  # in small cells (the legend's little films), where rings can't show: a little bigger still
SMALL = 0.55  # a stone rising or sinking (half way through a generation's change) is this big
RING_ZONE = 0.5  # how far its rings reach past its edge
RING_A = 0.6  # the rings' depth, against the straight lines' (only a hint of them)
RAKE_L = 0.5  # rake line spacing in cells (two lines a cell: lines at whole and half cells, so tiles join)
RING_L = 0.36  # ring spacing
AMP = 0.05  # groove depth (cells)
NV = 3  # stone shapes per mineral


def _lin(c):
    c = np.asarray(c, np.float32)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def _srgb(c):
    c = np.clip(c, 0, 1)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * c ** (1 / 2.4) - 0.055)


# minerals, sRGB: the four unpainted ones (zen_sand_v2's STONE_SRGB), then the paints' tints, then grey (a dead world)
MINERALS = {
    "granite": (0.66, 0.64, 0.61), "jade": (0.50, 0.66, 0.58), "rose quartz": (0.84, 0.64, 0.66),
    "red jasper": (0.74, 0.33, 0.22),
    "red": (0.78, 0.26, 0.20), "orange": (0.82, 0.50, 0.28), "yellow": (0.84, 0.72, 0.38), "blue": (0.38, 0.52, 0.76),
    "purple": (0.60, 0.47, 0.74), "pink": (0.90, 0.56, 0.68), "cyan": (0.36, 0.70, 0.72),
    "grey": (0.55, 0.55, 0.55),
}
UNPAINTED = ["granite", "jade", "rose quartz", "red jasper"]
PAINTS = ["red", "orange", "yellow", "blue", "purple", "pink", "cyan"]  # commands.COLORS order (paint 1..7)
ORDER = UNPAINTED + PAINTS + ["grey"]
NC = len(ORDER)
GREY = ORDER.index("grey")
FLECKS = {"granite": 1.6, "grey": 0.8}  # how speckled (granite flecks); the others a faint grain
SAND = (0.91, 0.87, 0.79)
SUN = np.array([-0.52, -0.42, 0.74])  # towards the light: low, from the upper left (shadows fall right and down)
SUN = SUN / np.linalg.norm(SUN)
NB = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]  # (dy, dx), bit k = neighbour k


def place_hash(x, y):
    """A fixed hash of a cell's place (the live page computes the same): picks its mineral and shape."""
    x = np.asarray(x, np.int64)
    y = np.asarray(y, np.int64)
    return (x * 92821 + y * 68917 + x * y * 12391) % 1000


def mineral_of(h):
    """Unpainted cells: granite 40%, jade 30%, rose quartz 20%, red jasper 10%."""
    d = np.asarray(h) % 10
    return np.where(d < 4, 0, np.where(d < 7, 1, np.where(d < 9, 2, 3)))


def shape_of(h):
    return (np.asarray(h) // 10) % NV


def _prof(q):
    return (0.5 + 0.5 * np.cos(2 * np.pi * q)) ** 0.65


def _sand(nbits: np.ndarray, centre: bool, dimple: float, T: int, rad: float = STONE_R):
    """Sand tiles (n, T, T, 3) linear RGB for n neighbour bit patterns, the centre holding a stone or not."""
    n = len(nbits)
    u = (np.arange(T) + 0.5) / T
    Y, X = np.meshgrid(u, u, indexing="ij")  # cell units, the tile is [0, 1]^2
    stones = [(dy, dx) for dy, dx in NB]
    has = np.array([[(b >> k) & 1 for k in range(8)] for b in nbits], bool)  # (n, 8)
    KS = 0.06
    ssum = np.zeros((n, T, T), np.float32)
    shadow = np.zeros((n, T, T), np.float32)
    off = -SUN[:2] / np.linalg.norm(SUN[:2]) * 0.28  # a stone's shadow centre, away from the sun
    centres = [(dy, dx, has[:, k]) for k, (dy, dx) in enumerate(stones)]
    if centre:
        centres.append((0, 0, np.ones(n, bool)))
    for dy, dx, on in centres:
        cy, cx = 0.5 + dy, 0.5 + dx
        r = np.hypot(X - cx, Y - cy)
        ssum += on[:, None, None] * np.exp(-np.clip(r - rad, -1, 9) / KS)
        rs = np.hypot(X - cx - off[0], Y - cy - off[1])
        sh = 1 - np.clip((rs - rad * 0.8) / (rad * 0.45), 0, 1)
        shadow = np.maximum(shadow, on[:, None, None] * sh)
    d = -KS * np.log(ssum + 1e-30)  # distance past the nearest stone's edge (soft)
    w = 1 - np.clip((d - (RING_ZONE - 0.18)) / 0.18, 0, 1)  # rings near stones, straight lines further off
    w = w * w * (3 - 2 * w)
    H = AMP * (RING_A * w * _prof(np.maximum(d, 0) / RING_L) + (1 - w) * _prof(Y / RAKE_L)[None])
    H += 0.02 * np.exp(-np.maximum(d, 0) / 0.05) * (d > -0.02)  # a little sand pushed up against each stone
    if dimple > 0:  # where a stone just sank: a hint of a dimple, a faint lip round it
        r0 = np.hypot(X - 0.5, Y - 0.5)
        H = H - dimple * (0.045 * np.exp(-r0 ** 2 / (2 * 0.2 ** 2)) - 0.012 * np.exp(-((r0 - 0.36) / 0.08) ** 2))[None]
    gy, gx = np.gradient(H, 1.0 / T, axis=(1, 2))
    nz = 1.0 / np.sqrt(1 + gx * gx + gy * gy)
    lam = (-gx * SUN[0] - gy * SUN[1] + SUN[2]) * nz
    ao = 1 - 0.18 * np.exp(-np.maximum(d, 0) / 0.08)
    light = (0.55 + 0.6 * np.clip(lam, 0, None)) * ao * (1 - 0.38 * shadow)
    grain = 1 + 0.03 * np.sin(X * 91.0 + Y * 37.0) * np.sin(Y * 73.0 - X * 29.0)
    alb = _lin(SAND)
    return alb[None, None, None, :] * (light * grain)[..., None]


def _stone(mineral: str, shape: int, T: int, scale: float = 1.0, rad: float = STONE_R):
    """A stone sprite at the centre of a T x T tile: (rgb linear, alpha)."""
    rng = np.random.default_rng(100 + 7 * shape)
    u = (np.arange(T) + 0.5) / T
    Y, X = np.meshgrid(u, u, indexing="ij")
    ang = rng.uniform(0, np.pi)
    ex, ey = 1.0 + 0.05 * (shape - 1), 1.0 - 0.05 * (shape - 1)  # round, a touch oval in two of the shapes
    R = rad * rng.uniform(0.97, 1.0) * scale
    ca, sa = np.cos(ang), np.sin(ang)
    lx = ((X - 0.5) * ca + (Y - 0.5) * sa) / ex
    ly = (-(X - 0.5) * sa + (Y - 0.5) * ca) / ey
    rr = np.hypot(lx, ly) / R
    alpha = np.clip((1 - rr) * T * 0.5, 0, 1)  # anti-aliased edge (and supersampled on top)
    zz = np.sqrt(np.clip(1 - rr ** 2, 0, 1))
    hgt = 0.62  # a satin river stone: rounded, a bit flatter than a ball
    nx, ny, nzz = lx / R, ly / R, zz / hgt
    # back to screen axes
    sx, sy = nx * ca - ny * sa, nx * sa + ny * ca
    nrm = np.sqrt(sx * sx + sy * sy + nzz * nzz) + 1e-6
    sx, sy, nzz = sx / nrm, sy / nrm, nzz / nrm
    lam = np.clip(sx * SUN[0] + sy * SUN[1] + nzz * SUN[2], 0, None)
    hv = SUN + np.array([0, 0, 1.0])
    hv = hv / np.linalg.norm(hv)
    spec = np.clip(sx * hv[0] + sy * hv[1] + nzz * hv[2], 0, None) ** 12  # satin: a soft, broad sheen
    base = _lin(MINERALS[mineral])
    fl = FLECKS.get(mineral, 0.25)
    noise = rng.random((T, T))
    fleck = np.where(noise > 0.93, 1.35, np.where(noise < 0.08, 0.6, 1.0))
    tone = 1 + fl * (fleck - 1) + 0.06 * np.sin(X * 23 + rng.uniform(0, 6)) * np.sin(Y * 19)
    rgb = base[None, None, :] * (0.30 + 0.85 * lam)[..., None] * tone[..., None] + 0.16 * spec[..., None]
    return rgb, alpha


_tiles: dict = {}
STONES = 1024  # where the stone tiles start (before them: the dead cells' 256 x 4)
NSTONE = 256 * NC * NV
SMALLS = STONES + NSTONE  # the small (rising or sinking) stones


def _down(lin, cell):
    """Linear (..., T, T, 3) -> sRGB uint8 at `cell` px (averaging the supersamples)."""
    sh = lin.shape[:-3] + (cell, SS, cell, SS, lin.shape[-1])
    avg = lin.reshape(sh).mean(axis=(-4, -2))
    return (np.clip(_srgb(avg), 0, 1) * 255 + 0.5).astype(np.uint8)


def tiles(cell: int, dead_world: bool = False, smalls: bool = False):
    """All tiles at `cell` px: (N, cell, cell, 3) uint8 sRGB. Index: a dead cell nb * 4 + dimple; a stone
    STONES + (nb * NC + mineral) * NV + shape; a small stone SMALLS + the same (made only once `smalls` asks for
    them: the legend's films never need them). `dead_world`: the garden gone still and grey (the same tiles, the
    colour drained out of the sand)."""
    key = (cell, dead_world)
    if key in _tiles and (not smalls or len(_tiles[key]) > SMALLS):
        return _tiles[key]
    if not dead_world:
        got = _load(cell, smalls)
        if got is not None:
            _tiles[key] = got
            return got
    if dead_world:
        t = tiles(cell, smalls=smalls).astype(np.float32)
        lum = t @ np.array([0.299, 0.587, 0.114], np.float32)
        out = (t * 0.2 + lum[..., None] * 0.8 * 0.94).astype(np.uint8)
        _tiles[key] = out
        return out
    T = cell * SS
    rad = STONE_R if cell >= 9 else STONE_R_SMALL
    nbits = np.arange(256)
    out = np.zeros((SMALLS + NSTONE if smalls else SMALLS, cell, cell, 3), np.uint8)
    for dim in range(4):
        out[dim:STONES:4] = _down(_sand(nbits, False, dim / 3.0, T, rad), cell)
    sand_c = _sand(nbits, True, 0.0, T, rad)  # (256, T, T, 3): the sand round a stone, its rings
    for base, scale in ((STONES, 1.0), (SMALLS, SMALL))[:2 if smalls else 1]:
        for m, name in enumerate(ORDER):
            for v in range(NV):
                rgb, al = _stone(name, v, T, scale, rad)
                comp = sand_c * (1 - al[None, ..., None]) + rgb[None] * al[None, ..., None]
                out[base + (nbits * NC + m) * NV + v] = _down(comp, cell)
    _tiles[key] = out
    _save(cell, smalls, out)
    return out


# Baked tiles are kept on disk too (a few MB), so a restart (new code, a lost connection) needn't bake them again:
# under STILL_LIFE_CACHE (default ~/.cache/still-life), named for this file's own source, so a change bakes anew.
def _cache_path(cell: int, smalls: bool) -> str | None:
    try:
        import hashlib
        src = open(os.path.abspath(__file__), "rb").read()
        tag = hashlib.blake2b(src, digest_size=8).hexdigest()
        root = os.environ.get("STILL_LIFE_CACHE") or os.path.join(os.path.expanduser("~"), ".cache", "still-life")
        return os.path.join(root, f"zen_{tag}_{cell}{'s' if smalls else ''}.npy")
    except Exception:  # noqa: BLE001 - no cache: bake
        return None


def _load(cell: int, smalls: bool):
    for sm in ((True, False) if not smalls else (True,)):
        p = _cache_path(cell, sm)
        try:
            if p and os.path.exists(p):
                t = np.load(p)
                if t.shape == ((SMALLS + NSTONE) if sm else SMALLS, cell, cell, 3) and t.dtype == np.uint8:
                    return t
        except Exception:  # noqa: BLE001 - a broken file: bake (and write it again)
            pass
    return None


def _save(cell: int, smalls: bool, t: np.ndarray) -> None:
    p = _cache_path(cell, smalls)
    if not p:
        return
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = f"{p}.{os.getpid()}.tmp"
        with open(tmp, "wb") as f:
            np.save(f, t)
        os.replace(tmp, p)
    except Exception:  # noqa: BLE001 - a read-only disk: it bakes each time, that's all
        pass


_hash: dict = {}


def _per_place(h: int, w: int):
    """Each place's own (mineral, shape), from its hash."""
    if (h, w) not in _hash:
        yy, xx = np.mgrid[0:h, 0:w]
        hh = place_hash(xx, yy)
        _hash[(h, w)] = (mineral_of(hh).astype(np.int32), shape_of(hh).astype(np.int32))
    return _hash[(h, w)]


def neighbours(alive: np.ndarray) -> np.ndarray:
    """Each cell's 8 neighbours as bits (bit k: NB[k] holds a stone); the board wraps (a torus)."""
    a = alive.astype(np.int32)
    nb = np.zeros(a.shape, np.int32)
    for k, (dy, dx) in enumerate(NB):
        nb |= np.roll(np.roll(a, -dy, 0), -dx, 1) << k
    return nb


def layout(alive: np.ndarray, mineral: np.ndarray, dimple: np.ndarray, cell: int, small: np.ndarray | None = None,
           dead_world: bool = False) -> np.ndarray:
    """The board's pixels: alive (h, w) bool, mineral (h, w) index into ORDER, dimple (h, w) 0..3, small (h, w) bool:
    the stones half way up (or down)."""
    h, w = alive.shape
    t = tiles(cell, dead_world, small is not None)
    nb = neighbours(alive)
    shape = _per_place(h, w)[1]
    stone = (nb * NC + mineral) * NV + shape
    idx = np.where(alive, STONES + stone, nb * 4 + dimple)
    if small is not None:
        idx = np.where(alive & small, SMALLS + stone, idx)
    return t[idx].transpose(0, 2, 1, 3, 4).reshape(h * cell, w * cell, 3)


def minerals(alive: np.ndarray, paint: np.ndarray | None, dead_world: bool) -> np.ndarray:
    """Each cell's mineral: grey in a dead world; else its paint's tint, or its place's own stone."""
    h, w = alive.shape
    if dead_world:
        return np.full((h, w), GREY, np.int32)
    m = _per_place(h, w)[0]
    if paint is not None and paint.any():
        p = paint.astype(np.int32)
        m = np.where(p > 0, len(UNPAINTED) + p - 1, m)
    return m


def export(out_dir: str, cell: int = 24) -> None:
    """The tiles for the live page (docs/zen), in two levels so they stay small: sand.png, the 1280 sand tiles
    (a dead cell's 256 neighbourhoods x 4 dimples, then the 256 sand-round-a-stone), 64 a row; stones.png, the
    stone sprites with alpha (NC minerals x NV shapes, then the small ones), drawn over their sand tile."""
    from PIL import Image
    T = cell * SS
    nbits = np.arange(256)
    sand = np.zeros((1280, cell, cell, 3), np.uint8)
    for dim in range(4):
        sand[dim:1024:4] = _down(_sand(nbits, False, dim / 3.0, T), cell)
    sand[1024:] = _down(_sand(nbits, True, 0.0, T), cell)
    per = 64
    rows = 1280 // per
    sheet = sand.reshape(rows, per, cell, cell, 3).transpose(0, 2, 1, 3, 4).reshape(rows * cell, per * cell, 3)
    os.makedirs(out_dir, exist_ok=True)
    Image.fromarray(sheet).save(os.path.join(out_dir, "sand.png"), optimize=True)
    spr = []
    for scale in (1.0, SMALL):
        for name in ORDER:
            for v in range(NV):
                rgb, al = _stone(name, v, T, scale)
                lin = np.concatenate([rgb * al[..., None], al[..., None]], -1)  # premultiplied while averaging
                sh = (cell, SS, cell, SS, 4)
                avg = lin.reshape(sh).mean(axis=(1, 3))
                a = avg[..., 3:]
                col = np.where(a > 1e-4, avg[..., :3] / np.maximum(a, 1e-4), 0)
                spr.append(np.concatenate([_srgb(col), a], -1))
    spr = (np.clip(np.stack(spr), 0, 1) * 255 + 0.5).astype(np.uint8)  # (2 * NC * NV, cell, cell, 4)
    Image.fromarray(np.concatenate(list(spr), 1)).save(os.path.join(out_dir, "stones.png"), optimize=True)
    key = {"cell": cell, "per_row": per, "nc": NC, "nv": NV, "order": ORDER, "grey": GREY, "unpainted": len(UNPAINTED),
           "nb": NB,
           "sand": "dead cell: nb*4 + dimple (0..3); round a stone: 1024 + nb. "
                   "nb bit k: NB[k] = [dy, dx] holds a stone",
           "stones": "one row: (small ? nc*nv : 0) + mineral*nv + shape, RGBA, drawn over the sand round a stone",
           "hash": "(x*92821 + y*68917 + x*y*12391) % 1000; mineral: d = h % 10, d<4 granite, <7 jade, <9 rose quartz, "
                   "else red jasper; shape: floor(h/10) % nv; paint p (1..7): mineral unpainted + p - 1; "
                   "a dead world: grey"}
    with open(os.path.join(out_dir, "atlas.json"), "w") as f:
        json.dump(key, f, indent=1)


class Petals:
    """A few cherry petals, pink and white, drifting slowly across the garden on a light wind, turning as they go: an
    overlay on the finished frame. Where each one is is a function of the clock alone (no state to keep), and a frame
    only touches the petals' own few pixels: draw() puts back what the last frame's petals covered (from `base`, the
    frame without petals) and lays the new ones on `buf`. `rect`: the garden (x, y, w, h) px; they wrap round it."""
    ANGLES, TURNS = 24, 5  # sprites per petal: its heading, and how far it has tipped over (seen edge on)

    def __init__(self, rect, n: int = 10, size: float = 17.0, seed: int = 11):
        self.x, self.y, self.w, self.h = rect
        rng = np.random.default_rng(seed)
        self.n = n
        self.p0 = rng.uniform(0, 1, (n, 2)) * [self.w, self.h]
        sp = rng.uniform(9, 16, n)  # px a second, down the wind (from the left, a little downwards)
        ang = rng.uniform(0.15, 0.45, n)
        self.v = np.stack([sp * np.cos(ang), sp * np.sin(ang)], 1)
        self.sway = np.stack([rng.uniform(6, 14, n), rng.uniform(5, 9, n), rng.uniform(0, 2 * np.pi, n)], 1)
        self.spin = rng.uniform(-0.5, 0.5, n) + np.sign(rng.uniform(-1, 1, n)) * 0.25  # turns a second
        self.tip = np.stack([rng.uniform(0.08, 0.2, n), rng.uniform(0, 2 * np.pi, n)], 1)
        kinds = [(0.96, 0.62, 0.72), (1.0, 0.93, 0.93), (0.91, 0.48, 0.62)]  # cherry pink, blushed white, deeper pink
        self.kind = rng.integers(0, len(kinds), n)
        self.spr = [self._sprites(c, size) for c in kinds]
        self._drawn: list = []

    def _sprites(self, col, size):
        """(ANGLES, TURNS, s, s, 4) float32: premultiplied RGBA, a soft shadow on the sand under it."""
        S = int(np.ceil(size * 1.6)) | 1
        ss = 4
        u = (np.arange(S * ss) + 0.5) / ss - S / 2
        Y, X = np.meshgrid(u, u, indexing="ij")
        out = np.zeros((self.ANGLES, self.TURNS, S, S, 4), np.float32)
        L, W = size / 2, size * 0.32
        col = np.array(col, np.float32)
        for a in range(self.ANGLES):
            th = 2 * np.pi * a / self.ANGLES
            for t in range(self.TURNS):
                wv = W * (1 - 0.75 * t / (self.TURNS - 1))  # tipping: seen more and more edge on

                def shape(dx, dy):
                    lx = (X - dx) * np.cos(th) + (Y - dy) * np.sin(th)
                    ly = -(X - dx) * np.sin(th) + (Y - dy) * np.cos(th)
                    q = lx / L  # a teardrop: round at one end, a little notch at the other
                    half = wv * np.sqrt(np.clip(1 - q * q, 0, 1)) * (1 - 0.35 * np.clip(q, 0, 1))
                    m = np.clip((half - np.abs(ly)) * ss * 0.5 + 0.5, 0, 1) * (np.abs(q) < 1)
                    notch = np.exp(-((lx + L) ** 2 + ly ** 2) / (0.06 * L * L))
                    return np.clip(m - notch, 0, 1), q, ly
                m, q, ly = shape(0, 0)
                sh, _, _ = shape(2.0, 3.0)  # its shadow, down and to the right of it (the sun's upper left)
                sh = sh * (1 - m)
                shade = 0.9 + 0.1 * q - 0.1 * np.abs(ly) / max(wv, 1e-3) * (t > 0)
                rgb = col[None, None, :] * np.clip(shade, 0.7, 1.05)[..., None]
                a_p, a_s = m * 0.97, sh * 0.30
                prem = np.concatenate([rgb * a_p[..., None], (a_p + a_s)[..., None]], -1)
                out[a, t] = prem.reshape(S, ss, S, ss, 4).mean(axis=(1, 3))
        return out

    @property
    def rect(self):
        return self.x, self.y, self.w, self.h

    def fit(self, rect) -> None:
        """Over another garden (a new universe of another size): the same petals, spread over it."""
        sx, sy = rect[2] / self.w, rect[3] / self.h
        self.p0 = self.p0 * [sx, sy]
        self.x, self.y, self.w, self.h = rect
        self._drawn = []

    def where(self, now: float):
        """Each petal's top-left px on the frame and its sprite, now."""
        t = now % 100000.0
        p = self.p0 + self.v * t
        p[:, 1] += self.sway[:, 0] * np.sin(2 * np.pi * t / self.sway[:, 1] + self.sway[:, 2])
        p %= [self.w, self.h]
        heading = (self.spin * t) % 1.0
        tipped = np.abs(np.sin(2 * np.pi * self.tip[:, 0] * t + self.tip[:, 1]))
        out = []
        for i in range(self.n):
            spr = self.spr[self.kind[i]][int(heading[i] * self.ANGLES) % self.ANGLES,
                                         min(self.TURNS - 1, int(tipped[i] ** 2 * self.TURNS))]
            s = spr.shape[0]
            out.append((int(self.x + p[i, 0] - s / 2), int(self.y + p[i, 1] - s / 2), spr))
        return out

    def forget(self) -> None:
        """A new base frame: nothing of the last petals is on it."""
        self._drawn = []

    def draw(self, buf: np.ndarray, base: np.ndarray, now: float, on: bool = True) -> None:
        for y0, y1, x0, x1 in self._drawn:
            buf[y0:y1, x0:x1] = base[y0:y1, x0:x1]
        self._drawn = []
        if not on:
            return
        for x, y, spr in self.where(now):
            s = spr.shape[0]
            x0, y0 = max(x, self.x), max(y, self.y)  # (inside the garden only)
            x1, y1 = min(x + s, self.x + self.w), min(y + s, self.y + self.h)
            if x1 <= x0 or y1 <= y0:
                continue
            sp = spr[y0 - y:y1 - y, x0 - x:x1 - x]
            reg = buf[y0:y1, x0:x1].astype(np.float32)
            buf[y0:y1, x0:x1] = (reg * (1 - sp[..., 3:]) + sp[..., :3] * 255.0).astype(np.uint8)
            self._drawn.append((y0, y1, x0, x1))

    def over(self, img: np.ndarray, now: float) -> np.ndarray:
        """`img` with the petals on it (a copy): for one still frame."""
        buf = img.copy()
        self.forget()
        self.draw(buf, img, now)
        self.forget()
        return buf
