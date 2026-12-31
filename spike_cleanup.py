"""Conservative fixed-topology repair of isolated Shape Key displacement spikes."""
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
    if corrected:
        inverse=world.inverted()
        for i in sorted(corrected):key.data[i].co=inverse@points[i]
        mesh.update()
    report.update(status='readonly' if readonly else 'completed',corrected_vertices=len(corrected),
                  detected_vertices=len(detected),rejected_vertices=len(rejected),vertex_ids=sorted(corrected),
                  before_basis_sha256=shape_revisions.coordinate_hash(base),after_sha256=shape_revisions.coordinate_hash(key))
    return report


def run(context, manifest, folder):
    scene=context.scene
    if scene.name!=manifest['source_scene']:raise ValueError('補正対象のシーンが一致しません')
    objects={}
    # Roll back all edited keys if any object fails.
    originals=[]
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
    except Exception:
        for key,coords in originals:
            for point,co in zip(key.data,coords):point.co=co
        scene.view_layers[0].update()
        raise
    report=dict(schema_version=1,shape_key=manifest['shape_key'],scene=scene.name,objects=objects,
        corrected_vertices=sum(r['corrected_vertices'] for r in objects.values()),
        algorithm='isolated Basis-relative displacement outliers; connected edges only',
        settings=dict(edge_factor=EDGE_FACTOR,spread_factor=SPREAD_FACTOR,residual_factor=RESIDUAL_FACTOR,max_passes=MAX_PASSES))
    core.write_json(Path(folder)/'spike-cleanup.json',report)
    if report['corrected_vertices'] and manifest.get('quality_review'):
        from . import quality_review
        # The prior review receipt no longer describes the repaired coordinates.
        receipt = Path(folder) / 'quality-review.json'
        try:
            previous = json.loads(receipt.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            previous = {}
        if not isinstance(previous, dict):
            previous = {}
        notes = '固定Pythonの局所飛び頂点補正を実施。補正後の5方向を再撮影して確認すること。'
        prior_notes = previous.get('notes')
        if isinstance(prior_notes, str) and prior_notes.strip():
            notes += '\n前回の所見: ' + prior_notes
        visible_steps = previous.get('visible_steps')
        if not isinstance(visible_steps, list) or any(not isinstance(step, str) or not step.strip() for step in visible_steps):
            visible_steps = None
        quality_review.record_review(folder, 'not_assessed', [], notes, visible_steps=visible_steps)
    return report
