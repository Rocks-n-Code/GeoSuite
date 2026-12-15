"""Triangle meshes on a section: cavern STLs from sonar, salt-body or caprock
surfaces from a 3D model (STL, GOCAD TSurf .ts, Wavefront .obj).

The mesh is cut exactly by the vertical plane of each path segment. The cut
lines are chained through shared mesh edges, so a watertight cavern gives a
closed outline (`closed=True`) and an open surface (top of caprock) gives open
polylines.

Mesh coordinates must be in the section CRS (see `transform_mesh`) and z in
section elevation units (`z_scale`): SaltPy STLs, for example, are in UTM
metres.
"""
from __future__ import annotations

import re
import struct
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .geom import Polyline, clip_polyline_d


@dataclass
class Mesh:
    V: np.ndarray        # (n, 3) vertices
    F: np.ndarray        # (m, 3) vertex indices
    source: str = ""

    @property
    def bounds(self):
        return self.V.min(axis=0), self.V.max(axis=0)


@dataclass
class MeshCut:
    """A mesh cut by the section: polylines in section coordinates."""
    name: str
    pieces: list = field(default_factory=list)   # (n, 2) arrays of (d, z)
    closed: list = field(default_factory=list)   # bool per piece
    source: str = ""

    def __len__(self):
        return len(self.pieces)


# ------------------------------------------------------------------- readers

def read_mesh(path) -> Mesh:
    """Read an STL (binary or ASCII), GOCAD TSurf (.ts) or OBJ file.
    Duplicate vertices are merged so neighbouring triangles share edges."""
    p = Path(path)
    ext = p.suffix.lower()
    if ext == ".stl":
        tris = _read_stl(p)
        V, F = _weld(tris.reshape(-1, 3))
    elif ext in (".ts", ".tsurf", ".gocad"):
        V, F = _read_ts(p)
        V, F = _weld(V[F].reshape(-1, 3))
    elif ext == ".obj":
        V, F = _read_obj(p)
        V, F = _weld(V[F].reshape(-1, 3))
    else:
        raise ValueError(f"unsupported mesh format {ext!r} (use .stl, .ts or .obj)")
    return Mesh(V=V, F=F, source=str(p))


def mesh_bounds(path):
    """(xmin, ymin, zmin, xmax, ymax, zmax) of a mesh file, without building
    the mesh (fast for STL: no vertex welding)."""
    p = Path(path)
    if p.suffix.lower() == ".stl":
        P = _read_stl(p).reshape(-1, 3)
    else:
        P = read_mesh(p).V
    if not len(P):
        raise ValueError(f"{p.name}: the mesh has no triangles")
    lo, hi = P.min(axis=0), P.max(axis=0)
    return tuple(float(v) for v in (*lo, *hi))


def _read_stl(p: Path) -> np.ndarray:
    data = p.read_bytes()
    if len(data) >= 84:
        n = struct.unpack("<I", data[80:84])[0]
        if 84 + 50 * n == len(data):
            rec = np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
            return np.frombuffer(data, rec, count=n, offset=84)["v"].astype(float)
    txt = data.decode("ascii", errors="ignore")
    nums = re.findall(r"vertex\s+(\S+)\s+(\S+)\s+(\S+)", txt)
    if not nums or len(nums) % 3:
        raise ValueError(f"{p}: not a valid STL")
    return np.asarray(nums, float).reshape(-1, 3, 3)


def _read_ts(p: Path):
    """GOCAD TSurf: VRTX/PVRTX id x y z, ATOM/PATOM id ref, TRGL a b c.
    ZPOSITIVE Depth flips z to elevation."""
    vid, xyz, atoms, tris = [], [], {}, []
    zsign = 1.0
    with open(p, "r", errors="ignore") as f:
        for line in f:
            t = line.split()
            if not t:
                continue
            k = t[0]
            if k in ("VRTX", "PVRTX"):
                vid.append(int(t[1]))
                xyz.append((float(t[2]), float(t[3]), float(t[4])))
            elif k in ("ATOM", "PATOM"):
                atoms[int(t[1])] = int(t[2])
            elif k == "TRGL":
                tris.append((int(t[1]), int(t[2]), int(t[3])))
            elif k == "ZPOSITIVE" and len(t) > 1 and t[1].lower() == "depth":
                zsign = -1.0
    if not tris:
        raise ValueError(f"{p}: no triangles")
    V = np.asarray(xyz, float)
    V[:, 2] *= zsign
    pos = {v: i for i, v in enumerate(vid)}
    for a, ref in atoms.items():
        pos[a] = pos[ref]
    F = np.array([[pos[a], pos[b], pos[c]] for a, b, c in tris], dtype=np.int64)
    return V, F


def _read_obj(p: Path):
    V, F = [], []
    with open(p, "r", errors="ignore") as f:
        for line in f:
            if line.startswith("v "):
                V.append([float(v) for v in line.split()[1:4]])
            elif line.startswith("f "):
                idx = [int(s.split("/")[0]) for s in line.split()[1:]]
                idx = [i - 1 if i > 0 else len(V) + i for i in idx]
                for j in range(1, len(idx) - 1):          # fan-triangulate polygons
                    F.append([idx[0], idx[j], idx[j + 1]])
    if not F:
        raise ValueError(f"{p}: no faces")
    return np.asarray(V, float), np.asarray(F, np.int64)


def _weld(corners):
    """Merge identical vertices of a triangle soup (n*3, 3) -> V, F.
    Rows are compared as raw bytes (much faster than np.unique(axis=0))."""
    c = np.ascontiguousarray(corners, dtype=float)
    c[c == 0.0] = 0.0                                   # -0.0 -> 0.0 so they weld
    key = c.view(np.dtype((np.void, c.dtype.itemsize * 3))).ravel()
    _, first, inv = np.unique(key, return_index=True, return_inverse=True)
    V = c[first]
    F = np.asarray(inv).reshape(-1, 3)
    good = (F[:, 0] != F[:, 1]) & (F[:, 1] != F[:, 2]) & (F[:, 0] != F[:, 2])
    return V, F[good]


def transform_mesh(mesh: Mesh, src_crs=None, dst_crs=None, z_scale=1.0, z_offset=0.0,
                   xy_scale=1.0) -> Mesh:
    """Reproject a mesh's x, y into the section CRS and convert z."""
    V = mesh.V.copy()
    V[:, :2] *= xy_scale
    if src_crs is not None and dst_crs is not None:
        from .sample import transform_xy
        V[:, 0], V[:, 1] = transform_xy(V[:, 0], V[:, 1], src_crs, dst_crs)
    V[:, 2] = V[:, 2] * z_scale + z_offset
    return Mesh(V=V, F=mesh.F, source=mesh.source)


# ---------------------------------------------------------------------- cut

def cut_mesh(path, mesh: Mesh, name=None, near=None, stitch=None) -> MeshCut:
    """Cut `mesh` by the vertical plane of every segment of `path` and keep the
    part between the segment's ends. `near`: ignore triangles farther than
    this from the path in plan view (speed-up for big models; default: none).
    `stitch`: join open pieces whose ends are closer than this (section units)
    and close the ones that come back on themselves, for meshes that are not
    quite watertight and across bends of the path (None = 5 % of the cut's
    size, 0 = off)."""
    path = path if isinstance(path, Polyline) else Polyline(path)
    V, F = mesh.V, mesh.F
    cut = MeshCut(name=name or Path(mesh.source).stem or "mesh", source=mesh.source)
    nseg = len(path.seglen)
    for i in range(nseg):
        P0, u = path.xy[i], path.unit[i]
        nrm = np.array([-u[1], u[0]])
        s = (V[:, 0] - P0[0]) * nrm[0] + (V[:, 1] - P0[1]) * nrm[1]
        s = np.where(s == 0.0, 1e-9, s)           # vertices on the plane: nudge, consistently
        sF = s[F]
        crosses = (np.sign(sF).min(axis=1) < 0) & (np.sign(sF).max(axis=1) > 0)
        if near is not None:
            t = (V[:, 0] - P0[0]) * u[0] + (V[:, 1] - P0[1]) * u[1]
            tF = t[F]
            crosses &= (tF.max(axis=1) >= -near) & (tF.min(axis=1) <= path.seglen[i] + near)
        Fi = F[crosses]
        if not len(Fi):
            continue
        lo = path.cum[i]
        hi = path.cum[i + 1]
        for pts, closed in _chain(V, s, Fi):
            t = (pts[:, 0] - P0[0]) * u[0] + (pts[:, 1] - P0[1]) * u[1]
            dz = np.column_stack([lo + t, pts[:, 2]])
            for piece, c in clip_polyline_d(dz, lo, hi, closed):
                cut.pieces.append(piece)
                cut.closed.append(c)
    if stitch != 0 and not all(cut.closed):
        if stitch is None:
            allp = np.vstack(cut.pieces)
            stitch = 0.05 * float(max(np.ptp(allp[:, 0]), np.ptp(allp[:, 1]), 1e-9))
        cut.pieces, cut.closed = stitch_pieces(cut.pieces, cut.closed, stitch)
    return cut


def stitch_pieces(pieces, closed, tol):
    """Greedily join open polylines whose ends are within `tol`; close a chain
    whose two ends meet. Returns new (pieces, closed)."""
    done = [(p, True) for p, c in zip(pieces, closed) if c]
    open_ = [np.asarray(p, float) for p, c in zip(pieces, closed) if not c]
    while open_:
        cur = open_.pop(0)
        while True:
            if len(cur) > 3 and np.hypot(*(cur[0] - cur[-1])) <= tol:
                done.append((np.vstack([cur, cur[:1]]), True))
                cur = None
                break
            best = None
            for j, q in enumerate(open_):
                for (end, qi) in (("tail", 0), ("tail", -1), ("head", 0), ("head", -1)):
                    a = cur[-1] if end == "tail" else cur[0]
                    dist = float(np.hypot(*(a - q[qi])))
                    if dist <= tol and (best is None or dist < best[0]):
                        best = (dist, j, end, qi)
            if best is None:
                break
            _, j, end, qi = best
            q = open_.pop(j)
            if end == "tail":
                cur = np.vstack([cur, q if qi == 0 else q[::-1]])
            else:
                cur = np.vstack([q if qi == -1 else q[::-1], cur])
        if cur is not None:
            done.append((cur, False))
    return [p for p, _ in done], [c for _, c in done]


def _chain(V, s, F):
    """Plane/triangle intersection segments chained through shared edges.
    Yields (points (n, 3), closed)."""
    nV = len(V)
    # the two crossing edges of each triangle, as canonical (lo, hi) vertex pairs
    keys = []
    for a, b in ((0, 1), (1, 2), (2, 0)):
        va, vb = F[:, a], F[:, b]
        x = np.sign(s[va]) != np.sign(s[vb])
        lo, hi = np.minimum(va, vb), np.maximum(va, vb)
        keys.append(np.where(x, lo.astype(np.int64) * nV + hi, -1))
    K = np.column_stack(keys)
    K.sort(axis=1)
    K = K[:, 1:]                       # each crossing triangle has exactly two
    # point of each edge key
    uk = np.unique(K)
    lo, hi = uk // nV, uk % nV
    w = s[lo] / (s[lo] - s[hi])
    P = V[lo] + w[:, None] * (V[hi] - V[lo])
    pos = {int(k): j for j, k in enumerate(uk)}
    adj = {}
    for k1, k2 in K:
        adj.setdefault(int(k1), []).append(int(k2))
        adj.setdefault(int(k2), []).append(int(k1))
    seen = set()

    def walk(start):
        line = [start]
        seen.add(start)
        cur = start
        while True:
            nxt = [n for n in adj[cur] if n not in seen]
            if not nxt:
                return line
            cur = nxt[0]
            seen.add(cur)
            line.append(cur)

    # open chains first (start at degree-1 ends), then closed loops
    ends = [k for k, v in adj.items() if len(v) == 1]
    for e in ends:
        if e in seen:
            continue
        line = walk(e)
        yield P[[pos[k] for k in line]], False
    for k in adj:
        if k in seen:
            continue
        line = walk(k)
        closed = line[0] in adj[line[-1]] and len(line) > 2
        idx = [pos[q] for q in line] + ([pos[line[0]]] if closed else [])
        yield P[idx], closed
