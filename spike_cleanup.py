"""Conservative fixed-topology repair of isolated Shape Key defects."""
import json
import math
from pathlib import Path
from statistics import median
from mathutils import Vector
from . import core, shape_revisions

EDGE_FACTOR=2.5
SPREAD_FACTOR=6.0
RESIDUAL_FACTOR=0.5
MAX_PASSES=3
SEVERE_STRETCH = 4.0
SHARP_ANGLE = math.radians(90)
FOLD_INCREASE = math.radians(45)
BEND_TOLERANCE = math.radians(10)


def _stretch(a, b, coordinates, basis):
    length = (basis[a] - basis[b]).length
    return (coordinates[a] - coordinates[b]).length / length if length > 1e-10 else 0.0


def _normal(triangle, coordinates):
    a, b, c = (coordinates[index] for index in triangle)
    return (b - a).cross(c - a)


def _bend(pair, coordinates):
    a, b = (_normal(triangle, coordinates) for triangle in pair)
    return a.angle(b, 0.0)


def _repair_stretched_folds(rest, points, neighbors, protected, triangles, readonly):
    """Locate sharp local defects and test a one-vertex correction in memory."""
    incident = []
    for i, adjacent in enumerate(neighbors):
        if i in protected or len(adjacent) < 3:
            continue
        if sum(_stretch(i, j, points, rest) >= SEVERE_STRETCH for j in adjacent) >= 2:
            incident.append(i)
    if not incident:
        return [], [], []

    # Reuse the local-patch approach from QuadLoom's shape diagnostics. Measure
    # the deformation against Basis while retaining the original vertex IDs.
    edge_triangles = {}
    vertex_triangles = {i: [] for i in incident}
    for triangle in triangles:
        a, b, c = triangle
        for i in triangle:
            if i in vertex_triangles:
                vertex_triangles[i].append(triangle)
        for u, v in ((a, b), (b, c), (a, c)):
            edge_triangles.setdefault(tuple(sorted((u, v))), []).append(triangle)

    findings, corrected, rejected = [], [], []
    for i in incident:
        adjacent = sorted(neighbors[i])
        stretched = [j for j in adjacent if _stretch(i, j, points, rest) >= SEVERE_STRETCH]
        if len(stretched) < 2:
            continue
        patch = vertex_triangles[i]
        patch_edges = {tuple(sorted((a, b))) for tri in patch for a, b in
                       ((tri[0], tri[1]), (tri[1], tri[2]), (tri[0], tri[2]))}
        pairs = {edge: edge_triangles[edge] for edge in sorted(patch_edges)
                 if len(edge_triangles[edge]) == 2}
        bends = {edge: _bend(pair, points) for edge, pair in pairs.items()}
        folds = [edge for edge, angle in bends.items()
                 if angle >= SHARP_ANGLE and angle - _bend(pairs[edge], rest) >= FOLD_INCREASE]
        if not folds:
            continue
        findings.append(dict(vertex=i, stretched_edges=[[i, j] for j in stretched],
                             max_stretch=round(max(_stretch(i, j, points, rest) for j in stretched), 3),
                             fold_edges=[list(edge) for edge in folds]))
        if readonly:
            continue

        deltas = [points[j] - rest[j] for j in adjacent]
        center = Vector(tuple(median(d[axis] for d in deltas) for axis in range(3)))
        scale = median((rest[j] - rest[i]).length for j in adjacent)
        spread = median((d - center).length for d in deltas)
        threshold = max(0.65 * max(EDGE_FACTOR * scale, SPREAD_FACTOR * spread), 1e-12)
        displacement = points[i] - rest[i]
        if ((displacement - center).length <= threshold
                or any((displacement - d).length <= threshold for d in deltas)):
            rejected.append(i)
            continue
        original = points[i]
        old_normals = [_normal(tri, points) for tri in patch]
        points[i] = rest[i] + center
        valid = True
        for tri, old in zip(patch, old_normals):
            reference, new = _normal(tri, rest), _normal(tri, points)
            if new.length <= max(reference.length * 1e-5, 1e-18) or (
                    old.dot(reference) > 0 and new.dot(reference) <= 0):
                valid = False
                break
        new_bends = {edge: _bend(pair, points) for edge, pair in pairs.items()}
        if (valid and all(_stretch(i, j, points, rest) < 3.0 for j in adjacent)
                and all(new_bends[edge] < SHARP_ANGLE for edge in folds)
                and all(new_bends[edge] < SHARP_ANGLE or angle >= SHARP_ANGLE
                        for edge, angle in bends.items())
                and all(new_bends[edge] <= max(angle, _bend(pairs[edge], rest)) + BEND_TOLERANCE
                        for edge, angle in bends.items())):
            corrected.append(i)
        else:
            points[i] = original
            rejected.append(i)
    return findings, corrected, rejected


def repair(obj, key, *, readonly=False):
    mesh=obj.data;keys=mesh.shape_keys;base=keys.reference_key
    report=dict(corrected_vertices=0,detected_vertices=0,protected_vertices=0,passes=0,
                before_sha256=shape_revisions.coordinate_hash(key))
    if not keys.use_relative or key==base or key.relative_key!=base or key.vertex_group:
        return dict(report,status='skipped',reason='Requires an unrestricted Basis-relative candidate')
    if len(key.data)!=len(base.data):
        raise ValueError('頂点数が一致しません: '+obj.name)
    world=obj.matrix_world
    if abs(world.to_3x3().determinant())<1e-15:
        return dict(report,status='skipped',reason='Singular object transform')
    rest=[world@p.co for p in base.data];points=[world@p.co for p in key.data]
    if any(not math.isfinite(v) for p in (*rest,*points) for v in p):
        raise ValueError('非有限の頂点座標があります: '+obj.name)
    neighbors=[set() for _ in points];edge_faces={}
    for face in mesh.polygons:
        for a,b in face.edge_keys:
            edge=tuple(sorted((a,b)));edge_faces[edge]=edge_faces.get(edge,0)+1
    protected=set()
    for edge in mesh.edges:
        a,b=edge.vertices;neighbors[a].add(b);neighbors[b].add(a)
        if edge_faces.get(tuple(sorted((a,b))),0)!=2:protected.update((a,b))
    report['protected_vertices']=len(protected)
    mesh.calc_loop_triangles();triangles=[tuple(t.vertices) for t in mesh.loop_triangles]
    # Do not touch an unaffected region: repairs are measured in displacement space,
    # preserving Neutral's existing creases, rigid movement and coherent expression.
    corrected=set();detected=set();rejected=set()
    for pass_ in range(MAX_PASSES):
        delta=[p-r for p,r in zip(points,rest)];proposals={}
        for i,adjacent in enumerate(neighbors):
            if i in protected or len(adjacent)<3:continue
            ids=sorted(adjacent)
            scale=median((rest[i]-rest[j]).length for j in ids)
            if scale<=1e-12:continue
            center=Vector(tuple(median(delta[j][axis] for j in ids) for axis in range(3)))
            spread=median((delta[j]-center).length for j in ids)
            residual=delta[i]-center
            threshold=max(EDGE_FACTOR*scale,SPREAD_FACTOR*spread,1e-12)
            # A majority of neighbors must agree that this vertex is an outlier.
            if residual.length<=threshold or sum((delta[i]-delta[j]).length>threshold for j in ids)<math.ceil(.75*len(ids)):continue
            detected.add(i)
            proposals[i]=rest[i]+center+residual.normalized()*(RESIDUAL_FACTOR*scale)
        if readonly or not proposals:break
        # Validate simultaneous proposals. Reject edits that introduce new inverted
        # or degenerate triangles; removing a pre-existing inversion is permitted.
        for _ in range(len(proposals)+1):
            invalid=set()
            for a,b,c in triangles:
                affected=set((a,b,c))&proposals.keys()
                if not affected:continue
                old=(points[b]-points[a]).cross(points[c]-points[a])
                pa,pb,pc=(proposals.get(j,points[j]) for j in (a,b,c))
                new=(pb-pa).cross(pc-pa)
                ref=(rest[b]-rest[a]).cross(rest[c]-rest[a])
                if new.length<=max(ref.length*1e-5,1e-18) or (old.dot(ref)>0 and new.dot(ref)<=0):invalid.update(affected)
            if not invalid:break
            rejected.update(invalid)
            for i in invalid:proposals.pop(i,None)
        if not proposals:break
        for i,p in proposals.items():points[i]=p
        corrected.update(proposals);report['passes']=pass_+1
    findings, fold_corrected, fold_rejected = _repair_stretched_folds(rest, points, neighbors, protected, triangles, readonly)
    corrected.update(fold_corrected)
    detected.update(issue['vertex'] for issue in findings)
    rejected.update(fold_rejected)
    report['stretched_folds'] = dict(findings=findings, corrected_vertices=fold_corrected,
                                     rejected_vertices=fold_rejected)
    if corrected:
        inverse=world.inverted()
        for i in sorted(corrected):key.data[i].co=inverse@points[i]
        mesh.update()
    report.update(status='readonly' if readonly else 'completed',corrected_vertices=len(corrected),
                  detected_vertices=len(detected),rejected_vertices=len(rejected),vertex_ids=sorted(corrected),
                  before_basis_sha256=shape_revisions.coordinate_hash(base),after_sha256=shape_revisions.coordinate_hash(key))
    return report


def run(context, manifest, folder):
    folder = Path(folder)
    scene=context.scene
    if scene.name!=manifest['source_scene']:raise ValueError('補正対象のシーンが一致しません')
    objects={}
    # Roll back all edited keys if any object fails.
    originals=[]
    receipt_written = False
    try:
        for name in manifest['deformation_targets']:
            obj=scene.objects.get(name)
            if obj is None or obj.type!='MESH' or not obj.data.shape_keys:raise ValueError('補正対象がありません: '+name)
            key=obj.data.shape_keys.key_blocks.get(manifest['shape_key'])
            if key is None:raise ValueError('補正対象キーがありません: '+name)
            if not obj.is_editable or not obj.data.is_editable or obj.data.users>1:raise ValueError('独立した編集可能なメッシュではありません: '+name)
            originals.append((key,[p.co.copy() for p in key.data]))
            objects[name]=repair(obj,key,readonly=manifest.get('quality_read_only',False))
        scene.view_layers[0].update()
        report=dict(schema_version=1,shape_key=manifest['shape_key'],scene=scene.name,objects=objects,
            corrected_vertices=sum(r['corrected_vertices'] for r in objects.values()),
            algorithm='Basis-relative displacement spikes and local stretched folds; fixed topology',
            settings=dict(edge_factor=EDGE_FACTOR,spread_factor=SPREAD_FACTOR,residual_factor=RESIDUAL_FACTOR,max_passes=MAX_PASSES,
                          severe_stretch=SEVERE_STRETCH, sharp_angle_deg=90, fold_increase_deg=45))
        if report['corrected_vertices'] and manifest.get('quality_review'):
            from . import quality_review
            # A receipt for the old coordinates cannot pass the revised key.
            receipt = folder / 'quality-review.json'
            previous_bytes = receipt.read_bytes() if receipt.is_file() else None
            previous = json.loads(previous_bytes) if previous_bytes is not None else {}
            quality_review.record_review(folder,'not_assessed',[],
                'Pythonで局所的な形状欠陥を補正。補正後の5方向を再撮影して確認すること。'
                + (' 前回の所見: ' + previous['notes'] if previous.get('notes') else ''),
                visible_steps=previous.get('visible_steps'))
            receipt_written = True
        core.write_json(folder/'spike-cleanup.json',report)
    except Exception:
        for key,coords in originals:
            for point,co in zip(key.data,coords):point.co=co
        scene.view_layers[0].update()
        if receipt_written:
            if previous_bytes is None:
                receipt.unlink()
            else:
                restored = receipt.with_suffix('.rollback.tmp')
                restored.write_bytes(previous_bytes)
                restored.replace(receipt)
        raise
    return report
