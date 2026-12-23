"""Mesh analysis and guarded candidate writes, for BlenderMCP sculpting."""
from functools import lru_cache
from heapq import nsmallest


@lru_cache(maxsize=4)
def _neutral_contact_data(basis_bytes, triangle_bytes, polygon_bytes):
    """Cache immutable topology and Neutral overlaps across reviews of a key."""
    import numpy as np
    from mathutils.bvhtree import BVHTree

    basis = np.frombuffer(basis_bytes, dtype=np.float64).reshape(-1, 3)
    triangles = np.frombuffer(triangle_bytes, dtype=np.int32).reshape(-1, 3)
    polygons = np.frombuffer(polygon_bytes, dtype=np.int32).tolist()
    _, coincident = np.unique(basis, axis=0, return_inverse=True)
    seam_ids = [set(row) for row in coincident.reshape(-1)[triangles].tolist()]
    indices = triangles.tolist()

    def overlaps(points):
        tree = BVHTree.FromPolygons(points.tolist(), indices, all_triangles=True)
        return {tuple(sorted((polygons[a], polygons[b]))) for a, b in tree.overlap(tree)
                if a < b and polygons[a] != polygons[b] and seam_ids[a].isdisjoint(seam_ids[b])}

    return overlaps, frozenset(overlaps(basis))


def _selection(vertices, vertex_count):
    import numpy as np

    selected = np.asarray(vertices)
    if selected.dtype.kind == 'b' and selected.shape == (vertex_count,):
        return np.flatnonzero(selected)
    if selected.shape == (0,):
        return np.empty(0, dtype=np.int32)
    if (selected.ndim != 1 or selected.dtype.kind not in 'iu'
            or selected.min() < 0 or selected.max() >= vertex_count):
        raise ValueError('Expected valid vertex indices or a mask for every vertex')
    return selected.astype(np.intp)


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

    def surface_flow(self):
        """Build once per snapshot. The result can also be held in job scratch."""
        from .surface_flow import SurfaceFlow
        if not hasattr(self, '_flow'):
            self._flow = SurfaceFlow(self)
        return self._flow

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
        if len(tri_ids) > 5000:
            raise ValueError('Use a smaller bounds box for intersection checks (maximum 5000 triangles)')
        if not len(tri_ids):
            return dict(new_polygon_pairs=0, example_pairs=[])
        overlaps = self._overlap_query(before, tri_ids)
        pairs = overlaps(after) - overlaps(before)
        return dict(new_polygon_pairs=len(pairs), example_pairs=sorted(pairs)[:8])

    def _overlap_query(self, before, tri_ids=slice(None)):
        import numpy as np
        from mathutils.bvhtree import BVHTree

        _, coincident = np.unique(before, axis=0, return_inverse=True)
        triangles = self.triangles[tri_ids]
        seam_ids = [set(row) for row in coincident.reshape(-1)[triangles].tolist()]
        polygons = self.triangle_faces[tri_ids].tolist()

        def overlaps(points):
            tree = BVHTree.FromPolygons(points.tolist(), triangles.tolist(), all_triangles=True)
            return {tuple(sorted((polygons[a], polygons[b]))) for a, b in tree.overlap(tree)
                    if a < b and polygons[a] != polygons[b] and seam_ids[a].isdisjoint(seam_ids[b])}

        return overlaps

    def contacts(self, positions=None, *, edit=False, locate=False):
        """Summarize new polygon contacts in this mesh for independent review."""
        from collections import Counter
        import numpy as np

        end = self.current if positions is None else np.asarray(positions, dtype=float)
        if end.shape != self.basis.shape or not np.isfinite(end).all() or not np.isfinite(self.basis).all():
            raise ValueError('Expected finite coordinates for every vertex')
        if not len(self.triangles):
            return dict(half=0, full=0, groups=[])
        overlaps, neutral = _neutral_contact_data(
            self.basis.tobytes(), self.triangles.tobytes(), self.triangle_faces.tobytes())
        components = self.components(weld=True)
        face_components = np.zeros(int(self.triangle_faces.max()) + 1, dtype=np.int32)
        face_components[self.triangle_faces] = components[self.triangles[:, 0]]
        summary = {}
        groups = Counter()
        for label, weight in [('half', .5), ('full', 1.)]:
            points = (self.basis + end) * .5 if weight == .5 else end
            pairs = overlaps(points) - neutral
            summary[label] = len(pairs)
            if edit and self.source is not None:
                prior = (self.basis + self.source) * .5 if weight == .5 else self.source
                pairs -= overlaps(prior)
                summary['added_' + label] = len(pairs)
            counts = Counter(tuple(sorted((int(face_components[u]), int(face_components[v]))))
                             for u, v in pairs)
            summary['between_' + label] = sum(n for (a, b), n in counts.items() if a != b)
            if locate:
                summary['examples_' + label] = nsmallest(
                    2, pairs, key=lambda pair: (face_components[pair[0]] == face_components[pair[1]], pair))
            groups |= counts
        summary['groups'] = sorted(groups.items(), key=lambda row: (-row[1], row[0]))[:3]
        return summary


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
    return obj, key_name, (manifest.get('revision') or {}).get('source_key'), manifest


def mesh_data(folder, target=None):
    """Use arrays for in-Blender calculations. Send summaries to the model."""
    obj, key, source, _ = _object(folder, target)
    return MeshData(obj, key, source)


def inspect_target(folder, target=None, *, bounds=None, weld=False, limit=8):
    """Summarize one target and the largest components in the selected Basis box."""
    import numpy as np

    obj, key, source, manifest = _object(folder, target)
    framing = manifest.get('framing') or {}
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


def _active_target(folder, target):
    import bpy
    from pathlib import Path
    from . import codex_sculpt

    job = codex_sculpt._job
    if not job or Path(folder).resolve() != job['folder'].resolve():
        raise ValueError('No matching active BlenderMCP job')
    obj, key, source, manifest = _object(folder, target)
    active = job['manifest']
    nonce = manifest.get('codex_nonce')
    if (not nonce or nonce != active.get('codex_nonce')
            or nonce != bpy.context.scene.get(codex_sculpt.MARKER)
            or active.get('execution_route') != 'codex_blender_mcp'
            or active.get('operation') != 'live_expression_sculpt'
            or active.get('symmetry_transfer')
            or obj.name not in active['deformation_targets']
            or any(manifest.get(field) != active.get(field) for field in (
                'execution_route', 'operation', 'symmetry_transfer', 'source_scene', 'shape_key', 'quality_review'))):
        raise ValueError('Expected the active BlenderMCP sculpt scene')
    return job, obj, key, source, manifest


def scratch(folder, target=None):
    """Temporary per-mesh calculations owned by the current sculpt run."""
    job, obj, key, _, _ = _active_target(folder, target)
    return job.setdefault('scratch', {}).setdefault((obj.name, obj.data.session_uid, key), {})


def write_candidate(folder, positions, *, affected, protected=(), target=None):
    """Validate and write only this job's candidate, restoring it on write failure."""
    return _write(folder, positions, affected, protected, target, review=False)


def write_review(folder, positions, *, affected, protected=(), target=None):
    """Apply one scoped correction per mesh against the reviewed capture."""
    return _write(folder, positions, affected, protected, target, review=True)


def _write(folder, positions, affected, protected, target, review):
    import bpy
    import numpy as np
    from . import native_sculpt

    job, obj, name, source, manifest = _active_target(folder, target)
    active = job['manifest']
    keys = obj.data.shape_keys
    key = keys.key_blocks[name]
    if (bool(active.get('quality_review')) != review
            or active.get('quality_read_only') or manifest.get('quality_read_only')
            or key == keys.reference_key or key.relative_key != keys.reference_key
            or name not in active.get('ignored_new_keys', {}).get(obj.name, [])):
        raise ValueError('Only the prepared sculpt candidate can be written')
    if review:
        from . import quality_review
        if not quality_review.protected_ok(bpy.context, active):
            raise ValueError('Read-only review or changed protected state')
        hashes = native_sculpt.geometry(active, bpy.context.scene)[1]
        if hashes[obj.name] != active['quality_capture_hashes'][obj.name]:
            raise ValueError('Key already changed since capture. Verify and request recapture.')
    mesh = MeshData(obj, name, source)
    guard = native_sculpt.source_guard(bpy.context, active['ignored_new_keys'])
    if not native_sculpt.same_guard(guard, active['source_guard']):
        raise ValueError('The scene or protected shape keys changed since sculpt preparation')
    candidate = np.asarray(positions, dtype=float)
    if candidate.shape != mesh.current.shape or not np.isfinite(candidate).all():
        raise ValueError('Expected finite coordinates for every vertex')
    if np.abs(candidate).max() > np.finfo(np.float32).max:
        raise ValueError('Candidate coordinates exceed Blender precision')
    candidate = np.ascontiguousarray(candidate, dtype=np.float32)
    before = np.ascontiguousarray(mesh.current, dtype=np.float32)
    allowed = np.zeros(len(before), dtype=bool)
    allowed[_selection(affected, len(before))] = True
    allowed[_selection(protected, len(before))] = False
    changed = np.any(candidate != before, axis=1)
    if np.any(changed & ~allowed):
        raise ValueError(f'Candidate changes {int(np.count_nonzero(changed & ~allowed))} protected vertices')
    checks = mesh.check(candidate)
    metrics = {k: checks[k] for k in ('moved_vertices', 'max_world_displacement', 'edge_stretch_over_3',
                                      'collapsed_faces', 'reversed_face_candidates')}
    if changed.any():
        try:
            key.data.foreach_set('co', candidate.ravel())
            keys.update_tag()
            bpy.context.view_layer.update()
            if not np.array_equal(_coordinates(key), candidate):
                raise RuntimeError('Candidate readback did not match')
            native_sculpt.geometry(active,bpy.context.scene)
        except Exception:
            key.data.foreach_set('co', before.ravel())
            keys.update_tag()
            bpy.context.view_layer.update()
            raise
    if review and changed.any():
        job.setdefault('review_changes', {})[obj.name] = dict(
            vertices=int(changed.sum()), local_bounds=_bounds(mesh.current[changed]))
    return dict(key=name, written_vertices=int(np.count_nonzero(changed)), **metrics)


def texture_rgb(folder, image_name, loops, *, target=None):
    """Sample active UV corners, retaining only a small per-job image. Never scale the original."""
    import bpy
    import numpy as np
    state = scratch(folder, target)
    obj, _, _, _ = _object(folder, target)
    mesh = obj.data
    image = bpy.data.images.get(image_name)
    uv = mesh.uv_layers.active
    if (not image or image.source != 'FILE' or image.is_dirty or not uv or not min(image.size)
            or not any(node.type == 'TEX_IMAGE' and node.image == image
                       for slot in obj.material_slots if slot.material
                       and slot.material.node_tree for node in slot.material.node_tree.nodes)):
        raise ValueError('Unsupported texture or UVs. Use mesh geometry instead.')
    ids = _selection(loops, len(mesh.loops))
    token = ('texture_rgb', image.session_uid)
    if token not in state:
        copy = image.copy()
        try:
            w, h = image.size
            scale = min(1., 1024 / max(w, h))
            if scale < 1:
                copy.scale(max(1, round(w*scale)), max(1, round(h*scale)))
            w, h = copy.size
            if min(w, h) < 1 or max(w, h) > 1024:
                raise ValueError('Texture preview unavailable')
            pixels = np.empty(w*h*4, dtype=np.float32)
            copy.pixels.foreach_get(pixels)
            state[token] = pixels.reshape(h, w, 4)
        finally:
            bpy.data.images.remove(copy)
    pixels = state[token]
    coords = np.empty(len(mesh.loops)*2, dtype=np.float32)
    uv.data.foreach_get('uv', coords)
    xy = coords.reshape(-1, 2)[ids] % 1.
    x, y = (xy * pixels.shape[1::-1]).astype(int).T
    return pixels[y, x, :3]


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
指定キーへの書き込みは直接代入せず print(ff.write_candidate(folder, 候補配列, affected=編集許可範囲, protected=保護範囲)) を使う。範囲は頂点ID配列またはブールマスク。補助メッシュではtarget=対象名を指定する。保護範囲の検査と書き込み後の読み戻しを行う。
各呼出で s=ff.scratch(folder)（補助はtarget=指定）を取得。解析した領域・マスク・候補配列をこの辞書に残し、同じ計算コードを再送せず差分だけ調整する。Blenderオブジェクトは入れない。中断・終了で破棄されるため再開時は現在のキーから必要分だけ再計算する。
唇・まぶた・顎などの変形前に、対象部位を絞り s['flow']=m.surface_flow() を保存し、chains=s['flow'].loops(部位の頂点IDまたはマスク,minimum=5,limit=12) で長い順に四角面のエッジ列を取得。各列は順序付き頂点ID配列。m.basis[列]の位置から上下や内外を確認し、動かす範囲と保護範囲の特定に利用。三角面・分岐・境界で途切れ、部位名や閉曲線は保証されない。列がない箇所は従来の座標・接続解析を使う。
可動側の列の一部をseedsとし、唇から頬や下顎から首などの軟部の移行部には候補=s['flow'].deform(base,target,seeds,region,radius,protected) を使う。baseは現在の候補、targetは目的の回転・移動を与えた全頂点座標（ともにローカル）。region内のエッジ距離でseedsからワールド単位radiusまで滑らかに減衰。protectedは通過・変更不可。重みだけなら .weights(seeds,region,radius,protected)。歯等の剛体は別扱い。同一座標でも上下唇・上下まぶたは別々に動かす。同じ皮膚の継ぎ目と確認できた頂点だけ変位を揃える。
部位と保護範囲を特定したら m.check(positions=候補配列) で移動範囲・面反転・潰れ・過伸長を確認し、問題がなければ同じ呼出で直ちに書き込む。交差の網羅検査・中間強度の試算を先行しない。
write_candidateの返値が基本検査と読み戻しの結果。正常なら再検査・微調整を繰り返さず、全対象の反映後に終了する。具体的な破綻や指示漏れだけ局所修正し、必要時のみ ff.check_deformation(folder) を使う。未確認箇所は部位と懸念を明記し独立5方向品質チェックに引き継ぐ。
'''
