"""Read-only access to the prepared expression meshes, for BlenderMCP sculpting."""


def _coordinates(key):
    import numpy as np

    values = np.empty((len(key.data), 3), dtype=np.float32)
    key.data.foreach_get('co', values.ravel())
    return values.astype(np.float64)


def _bounds(points):
    return [points.min(axis=0).round(3).tolist(), points.max(axis=0).round(3).tolist()]


def _box(bounds):
    import numpy as np

    box = np.asarray(bounds, dtype=float)
    if box.shape != (2, 3) or not np.isfinite(box).all() or (box[0] > box[1]).any():
        raise ValueError('bounds must be [[xmin,ymin,zmin],[xmax,ymax,zmax]] in mesh-local units')
    return box


class MeshData:
    """Coordinate copies use mesh-local units and original Blender vertex indices."""

    def __init__(self, obj, key_name, source_name):
        import numpy as np

        self.object_name = obj.name
        self.key_name = key_name
        self.matrix_world = np.array(obj.matrix_world, dtype=float)
        keys = obj.data.shape_keys
        self.basis = _coordinates(keys.reference_key)
        self.current = _coordinates(keys.key_blocks[key_name])
        source_key = keys.key_blocks.get(source_name) if source_name else None
        self.source = _coordinates(source_key) if source_key else None
        self.source_name = source_key.name if source_key else None
        self.edges = np.empty((len(obj.data.edges), 2), dtype=np.int32)
        obj.data.edges.foreach_get('vertices', self.edges.ravel())
        obj.data.calc_loop_triangles()
        triangles = obj.data.loop_triangles
        self.triangles = np.empty((len(triangles), 3), dtype=np.int32)
        self.triangle_faces = np.empty(len(triangles), dtype=np.int32)
        triangles.foreach_get('vertices', self.triangles.ravel())
        triangles.foreach_get('polygon_index', self.triangle_faces)
        self._components = {}

    def components(self, weld=False):
        """Return a local array of component IDs without merging any vertices in Blender."""
        import numpy as np

        if weld not in self._components:
            parents = list(range(len(self.basis)))

            def find(index):
                while parents[index] != index:
                    parents[index] = parents[parents[index]]
                    index = parents[index]
                return index

            for first, second in self.edges.tolist():
                parents[find(second)] = find(first)
            if weld:
                _, first, inverse = np.unique(self.basis, axis=0, return_index=True, return_inverse=True)
                for index, other in enumerate(first[inverse.reshape(-1)].tolist()):
                    parents[find(index)] = find(other)
            ids = {}
            self._components[weld] = np.array(
                [ids.setdefault(find(index), len(ids)) for index in range(len(parents))], dtype=np.int32)
        return self._components[weld]

    def region(self, bounds=None, component=None, *, weld=False):
        """Return local vertex IDs matching an optional Basis box and component."""
        import numpy as np

        selected = np.ones(len(self.basis), dtype=bool)
        if bounds is not None:
            low, high = _box(bounds)
            selected &= ((self.basis >= low) & (self.basis <= high)).all(axis=1)
        if component is not None:
            selected &= self.components(weld) == component
        return np.flatnonzero(selected)

    def check(self, positions=None, *, reference='basis', bounds=None, intersections=False):
        """Inspect a candidate array or the loaded key without writing coordinates."""
        import numpy as np

        references = {'basis': self.basis, 'source': self.source, 'current': self.current}
        if reference not in references or references[reference] is None:
            raise ValueError('reference must be basis, current, or an available source key')
        before = references[reference]
        after = self.current if positions is None else np.asarray(positions, dtype=float)
        if after.shape != before.shape or not np.isfinite(before).all() or not np.isfinite(after).all():
            raise ValueError('candidate and reference must contain finite coordinates for every vertex')
        region = self.region(bounds)
        mask = np.zeros(len(before), dtype=bool)
        mask[region] = True
        world = self.matrix_world[:3, :3].T
        delta = np.linalg.norm((after[region] - before[region]) @ world, axis=1)

        edges = self.edges
        edge_ids = np.flatnonzero(mask[edges].any(axis=1))
        a, b = edges[edge_ids].T
        old = np.linalg.norm((before[a] - before[b]) @ world, axis=1)
        new = np.linalg.norm((after[a] - after[b]) @ world, axis=1)
        stretch = edge_ids[(old > 1e-10) & (new > old * 3)]

        tri_ids = np.flatnonzero(mask[self.triangles].any(axis=1))
        faces = self.triangle_faces[tri_ids]
        a, b, c = self.triangles[tri_ids].T
        old_n = np.cross((before[b] - before[a]) @ world, (before[c] - before[a]) @ world)
        new_n = np.cross((after[b] - after[a]) @ world, (after[c] - after[a]) @ world)
        old_area = np.linalg.norm(old_n, axis=1)
        new_area = np.linalg.norm(new_n, axis=1)
        valid = old_area >= 1e-12
        collapsed = np.unique(faces[valid & (new_area < old_area * .02)])
        dot = np.sum(old_n * new_n, axis=1)
        reversed_faces = np.unique(faces[valid & (new_area >= old_area * .02) & (new_area > 1e-12)
                                         & (dot < -.25 * old_area * new_area)])
        result = dict(advisory_only=True, reference=reference, sampled_vertices=len(region),
                      moved_vertices=int(np.count_nonzero(delta > 1e-7)),
                      max_world_displacement=round(float(delta.max(initial=0)), 6),
                      edge_stretch_over_3=len(stretch), edge_ids=stretch[:8].tolist(),
                      collapsed_faces=len(collapsed), collapsed_face_ids=collapsed[:8].tolist(),
                      reversed_face_candidates=len(reversed_faces), reversed_face_ids=reversed_faces[:8].tolist())
        if intersections:
            result['intersection_candidates'] = self._intersections(before, after, tri_ids)
        return result

    def _intersections(self, before, after, tri_ids):
        import numpy as np
        from mathutils.bvhtree import BVHTree

        if len(tri_ids) > 5000:
            raise ValueError('Use a smaller bounds box for intersection checks (maximum 5000 triangles)')
        _, coincident = np.unique(before, axis=0, return_inverse=True)
        triangles = self.triangles[tri_ids]
        if not len(triangles):
            return dict(new_polygon_pairs=0, example_pairs=[])
        seam_ids = [set(row) for row in coincident.reshape(-1)[triangles].tolist()]
        polygons = self.triangle_faces[tri_ids].tolist()

        def overlaps(points):
            tree = BVHTree.FromPolygons(points.tolist(), triangles.tolist(), all_triangles=True)
            return {tuple(sorted((polygons[a], polygons[b]))) for a, b in tree.overlap(tree)
                    if a < b and polygons[a] != polygons[b] and seam_ids[a].isdisjoint(seam_ids[b])}

        pairs = overlaps(after) - overlaps(before)
        return dict(new_polygon_pairs=len(pairs), example_pairs=sorted(pairs)[:8])


def _object(folder, target=None):
    import bpy
    from . import native_sculpt

    _, manifest, scene = native_sculpt.load_job(folder)
    if bpy.context.scene != scene:
        raise ValueError('造形ジョブの対象シーンを開いてください')
    name = target if target is not None else manifest['source_state']['deformation_primary']
    if name not in manifest['deformation_targets']:
        raise ValueError('このジョブの変形対象に指定されたメッシュを選んでください')
    obj = scene.objects.get(name)
    key_name = manifest['shape_key']
    if (obj is None or obj.type != 'MESH' or obj.mode != 'OBJECT' or not len(obj.data.vertices)
            or not obj.data.shape_keys or not obj.data.shape_keys.key_blocks.get(key_name)):
        raise ValueError('対象メッシュまたは編集キーが見つからないか、オブジェクトモードではありません')
    return obj, key_name, (manifest.get('revision') or {}).get('source_key'), manifest.get('framing') or {}


def mesh_data(folder, target=None):
    """Use arrays for in-Blender calculations. Send summaries to the model."""
    obj, key, source, _ = _object(folder, target)
    return MeshData(obj, key, source)


def inspect_target(folder, target=None, *, bounds=None, weld=False, limit=8):
    """Summarize one target and the largest components in the selected Basis box."""
    import numpy as np

    obj, key, source, framing = _object(folder, target)
    mesh = MeshData(obj, key, source)
    ids = mesh.components(weld)
    selected = mesh.region(bounds)
    labels, counts = np.unique(ids[selected], return_counts=True)
    order = np.lexsort((labels, -counts))[:max(0, min(int(limit), 12))]
    rows = []
    for i in order:
        vertices = selected[ids[selected] == labels[i]]
        row = dict(id=int(labels[i]), vertices=len(vertices), bounds=_bounds(mesh.basis[vertices]))
        if mesh.source is not None:
            delta = np.linalg.norm(mesh.source[vertices] - mesh.basis[vertices], axis=1)
            row.update(source_moved=int(np.count_nonzero(delta > 1e-7)),
                       source_max_local_delta=round(float(delta.max(initial=0)), 3))
        rows.append(row)
    keys = obj.data.shape_keys.key_blocks
    return dict(object=obj.name, key=key, basis=obj.data.shape_keys.reference_key.name, source=mesh.source_name,
                vertices=len(mesh.basis), bounds=_bounds(mesh.basis),
                capture_world_forward=framing.get('forward_axis'),
                matrix_world=mesh.matrix_world.round(5).tolist(), keys=list(keys.keys())[:12],
                key_count=len(keys), modifiers=[(mod.name, mod.type) for mod in list(obj.modifiers)[:8]],
                vertex_groups=len(obj.vertex_groups), components=int(ids.max()) + 1,
                components_in_box=len(labels), largest_components=rows)


def check_deformation(folder, target=None, **options):
    return mesh_data(folder, target).check(**options)


def prompt_section(folder):
    if folder is None:
        return ''
    return f'''
## メッシュ解析・変形検査
最初のメッシュ確認は次の読み取り専用関数を使う。
from {__package__} import modeling_tools as ff
folder = {str(folder)!r}
print(ff.inspect_target(folder))
追加調査は必要な部位に絞る。bounds=[[xmin,ymin,zmin],[xmax,ymax,zmax]] はメッシュのローカル座標、target=は変形対象メッシュ名。weld=True は同一Basis座標を解析上だけ接続扱いにする。
各Python呼び出しで必要に応じて m=ff.mesh_data(folder) を使い、m.basis / m.current / m.source（旧版がなければNone）、m.edges / m.triangles、m.components(weld=True)、m.region(bounds=..., component=..., weld=True) をBlender内の計算に使う。配列・隣接関係・全頂点は出力せず、必要な集計や少数の例だけを返す。
造形の判断と指定キーへの反映は今回の担当。候補の数値検査は m.check(positions=候補配列) または反映後に ff.check_deformation(folder) を使う。面の反転候補などは目安。局所に懸念があれば bounds（最大5000三角形）を指定し intersections=True で新規の面交差候補を確認できる。
部位と保護範囲が把握できたら指定キーを編集する。調査や厳密な自己交差検査を繰り返して造形を先送りしない。未確認の見た目は独立品質チェックに引き継ぐ。
'''
