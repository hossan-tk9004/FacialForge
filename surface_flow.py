"""Trace unambiguous edge loops and propagate local Shape Key offsets."""
from heapq import heappop, heappush

import numpy as np


class SurfaceFlow:
    def __init__(self, mesh):
        self.points = mesh.basis.copy()
        self.linear = mesh.matrix_world[:3, :3].copy()
        self.neighbors = [[] for _ in self.points]
        for u, v in mesh.edges.tolist():
            self.neighbors[u].append(v)
            self.neighbors[v].append(u)

        # Two consecutive edges share a polygon. Loop continuation is the
        # unique opposite edge at an interior vertex with four quad faces.
        faces = {}
        for face, triangle in zip(mesh.triangle_faces.tolist(), mesh.triangles.tolist()):
            faces.setdefault(face, set()).update(triangle)
        incident = [[] for _ in self.points]
        for vertices in faces.values():
            for vertex in vertices:
                incident[vertex].append(vertices)
        self.opposite = {}
        for vertex, polygons in enumerate(incident):
            adjacent = self.neighbors[vertex]
            if len(adjacent) != 4 or len(polygons) != 4 or any(len(p) != 4 for p in polygons):
                continue
            for previous in adjacent:
                shared = [p for p in polygons if previous in p]
                if len(shared) == 2:
                    remaining = set(adjacent).difference(*shared)
                    if len(remaining) == 1:
                        self.opposite[previous, vertex] = remaining.pop()

    def loops(self, region, minimum=5, limit=12):
        """Ordered chains of original vertex IDs confined to the requested region."""
        from .modeling_tools import _selection
        allowed = set(_selection(region, len(self.points)).tolist())
        seen = set()
        chains = []
        for u in sorted(allowed):
            for v in self.neighbors[u]:
                if v not in allowed or (u, v) in seen:
                    continue
                chain = [u, v]
                visited = {u, v}
                for _ in range(2):
                    while True:
                        other = self.opposite.get((chain[-2], chain[-1]))
                        if other not in allowed or other in visited:
                            break
                        chain.append(other)
                        visited.add(other)
                    chain.reverse()
                for a, b in zip(chain, chain[1:]):
                    seen.update(((a, b), (b, a)))
                if self.opposite.get((chain[-2], chain[-1])) == chain[0]:
                    seen.update(((chain[-1], chain[0]), (chain[0], chain[-1])))
                if len(chain) >= minimum:
                    chains.append(np.array(chain, dtype=np.intp))
        return sorted(chains, key=len, reverse=True)[:limit]

    def weights(self, seeds, region, radius, protected=()):
        """Smooth geodesic falloff in world units, bounded by region and barriers."""
        from .modeling_tools import _selection
        count = len(self.points)
        allowed = np.zeros(count, dtype=bool)
        allowed[_selection(region, count)] = True
        allowed[_selection(protected, count)] = False
        anchors = _selection(seeds, count)
        if not len(anchors) or not allowed[anchors].all() or not np.isfinite(radius) or radius <= 0:
            raise ValueError('Choose unprotected anchors inside the region and a positive finite radius')
        distance = np.full(count, np.inf)
        distance[anchors] = 0
        queue = [(0., index) for index in sorted(set(anchors.tolist()))]
        world = self.points @ self.linear.T
        while queue:
            cost, u = heappop(queue)
            if cost > distance[u]:
                continue
            for v in self.neighbors[u]:
                if not allowed[v] or distance[v] <= cost:
                    continue
                candidate = cost + np.linalg.norm(world[v] - world[u])
                if candidate < radius and candidate < distance[v]:
                    distance[v] = candidate
                    heappush(queue, (candidate, v))
        t = 1 - np.minimum(distance / radius, 1)
        return t * t * (3 - 2 * t)

    def deform(self, base, target, seeds, region, radius, protected=()):
        """Blend a proposed local-space deformation into a copy, without writing Blender data."""
        base = np.asarray(base, dtype=float)
        target = np.asarray(target, dtype=float)
        for array in (base, target):
            if array.shape != self.points.shape or not np.isfinite(array).all():
                raise ValueError('Expected finite coordinates for every vertex')
        weights = self.weights(seeds, region, radius, protected)
        result = base.copy()
        changed = weights > 0
        result[changed] += weights[changed, None] * (target[changed] - base[changed])
        return result
