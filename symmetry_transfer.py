"""Deterministic Basis-space mirror correspondence and delta transfer. Main thread only."""
import gzip
import hashlib
import json
import math
from pathlib import Path

import bpy
from mathutils import Vector
from mathutils.kdtree import KDTree
from mathutils.bvhtree import BVHTree
from . import core, capture, model_symmetry, shape_revisions
from . import job_retention

SCHEMA=1


def sha(value):return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def reflected(point,normal,center=None):
    return point-2*normal.dot(point-(center or Vector((0,0,0))))*normal


def basis_geometry(obj):
    base=obj.data.shape_keys.reference_key.data if obj.data.shape_keys else obj.data.vertices
    points=[obj.matrix_world@v.co for v in base]
    # Mesh loop triangles can depend on a non-Basis mesh.vertices state: triangulate a private Basis mesh.
    mesh=bpy.data.meshes.new('FF_Symmetry_Basis_Read')
    try:
        mesh.from_pydata([tuple(v.co) for v in base],[],[tuple(p.vertices) for p in obj.data.polygons]);mesh.calc_loop_triangles()
        triangles=[tuple(t.vertices) for t in mesh.loop_triangles]
    finally:bpy.data.meshes.remove(mesh)
    if not points or not all(math.isfinite(c) for v in points for c in v):raise ValueError('空または非有限のNeutral: '+obj.name)
    return points,triangles


def counterpart(name,names):
    candidates=set()
    for a,b in [('Left','Right'),('left','right'),('_L_','_R_'),('.L','.R'),('_L','_R')]:
        for x,y in ((a,b),(b,a)):
            if x in name:
                other=name.replace(x,y)
                if other in names:candidates.add(other)
    return next(iter(candidates)) if len(candidates)==1 else None


def settings(scene,info,root,framing,primary):
    folder=Path(root)/'symmetry-maps';folder.mkdir(parents=True,exist_ok=True)
    path=folder/'settings.json'
    if not path.exists():core.write_json(path,dict(schema_version=SCHEMA,plane=dict(mode='AUTO'),object_pairs={},exact_ratio=1e-5,surface_ratio=.025,normal_dot_min=0.0))
    config=json.loads(path.read_text(encoding='utf-8'))
    if config.get('schema_version')!=SCHEMA:raise ValueError('左右対応設定の形式が未対応です')
    anchor=scene.objects.get(primary)
    if not anchor or anchor.type!='MESH':raise ValueError('左右対応の基準メッシュがありません')
    points,_=basis_geometry(anchor)
    center=Vector(tuple((max(p[i] for p in points)+min(p[i] for p in points))/2 for i in range(3)))
    span=Vector(tuple(max(p[i] for p in points)-min(p[i] for p in points) for i in range(3))).length
    if span<=1e-9:raise ValueError('基準メッシュの大きさを確認してください')
    normal=Vector((0,0,1)).cross(Vector(capture.FORWARDS[framing['forward_axis']])).normalized()
    plane=config['plane']
    if plane.get('mode')=='MANUAL':center=Vector(plane['center']);normal=Vector(plane['normal'])
    elif plane.get('mode')!='AUTO':raise ValueError('左右反転面はAUTOまたはMANUALを指定してください')
    if len(center)!=3 or len(normal)!=3 or not all(math.isfinite(v) for v in (*center,*normal)) or normal.length<1e-9:raise ValueError('左右反転面の設定が不正です')
    normal.normalize()
    for key in ('exact_ratio','surface_ratio'):
        if not isinstance(config[key],(int,float)) or not math.isfinite(config[key]) or not 0<config[key]<=.25:raise ValueError('左右対応の許容距離が不正です: '+key)
    if config['exact_ratio']>config['surface_ratio']:raise ValueError('頂点対応の許容距離は面対応以下にしてください')
    if not isinstance(config['normal_dot_min'],(int,float)) or not -1<=config['normal_dot_min']<=1:raise ValueError('法線の条件が不正です')
    pairs=config['object_pairs']
    if not isinstance(pairs,dict):raise ValueError('object_pairsにはメッシュ名の対応辞書を指定してください')
    for target,source in pairs.items():
        if target not in info['objects'] or source not in info['objects']:raise ValueError('対応メッシュは変形対象内で指定してください: '+str(target))
        if target!=source and pairs.get(source,target)!=target:raise ValueError('左右メッシュの対応が相互に一致しません')
    expanded=dict(pairs)
    for target,source in pairs.items():expanded.setdefault(source,target)
    if len(set(expanded.values()))!=len(expanded):raise ValueError('同じメッシュを複数の反転先へ対応付けられません')
    return folder,config,center,normal,span


def components(points,triangles):
    parents=list(range(len(points)))
    def find(i):
        while parents[i]!=i:parents[i]=parents[parents[i]];i=parents[i]
        return i
    for tri in triangles:
        for i in tri[1:]:parents[find(i)]=find(tri[0])
    groups={}
    for i in range(len(points)):groups.setdefault(find(i),[]).append(i)
    indices={v:k for k,vs in groups.items() for v in vs};faces={k:[] for k in groups}
    normals=[Vector((0,0,0)) for p in points]
    for tri in triangles:
        faces[indices[tri[0]]].append(tri)
        n=(points[tri[1]]-points[tri[0]]).cross(points[tri[2]]-points[tri[0]])
        for v in tri:normals[v]+=n
    for n in normals:
        if n.length:n.normalize()
    result={}
    for k,vs in groups.items():
        tree=KDTree(len(vs))
        for i in vs:tree.insert(points[i],i)
        tree.balance()
        local={v:i for i,v in enumerate(vs)}
        result[k]=dict(vertices=vs,center=Vector(tuple((max(points[i][a] for i in vs)+min(points[i][a] for i in vs))/2 for a in range(3))),tree=tree,triangles=faces[k],
                       bvh=BVHTree.FromPolygons([points[i] for i in vs],[tuple(local[i] for i in tri) for tri in faces[k]],all_triangles=True) if faces[k] else None)
    return result,indices,normals


def barycentric(p,a,b,c):
    u,v,w=b-a,c-a,p-a;uu=u.dot(u);vv=v.dot(v);uv=u.dot(v);den=uu*vv-uv*uv
    if abs(den)<1e-24:return None
    y=(vv*w.dot(u)-uv*w.dot(v))/den;z=(uu*w.dot(v)-uv*w.dot(u))/den
    weights=[max(0.,min(1.,x)) for x in (1-y-z,y,z)];total=sum(weights)
    return [x/total for x in weights] if total else None


def correspondence(scene,info,root,framing,primary):
    scene.view_layers[0].update()
    folder,config,center,normal,span=settings(scene,info,root,framing,primary)
    data={};fingerprints={}
    for name in info['objects']:
        obj=scene.objects[name]
        if abs(obj.matrix_world.determinant())<1e-12:raise ValueError('変換行列を反転できません: '+name)
        points,tris=basis_geometry(obj)
        data[name]=(points,tris)
        fingerprints[name]=dict(basis=info['shapes'][name]['basis_sha256'],triangles=sha(tris),matrix=[list(row) for row in obj.matrix_world])
    signature=sha(dict(schema=SCHEMA,objects=fingerprints,settings=config,center=list(center),normal=list(normal)))
    path=folder/(signature+'.json.gz')
    if path.exists():
        try:
            with gzip.open(path,'rt',encoding='utf-8') as f:cached=json.load(f)
            if cached['signature']==signature and cached['schema_version']==SCHEMA and set(cached['objects'])==set(info['objects']):return path,cached,True
        except (OSError,ValueError,KeyError,EOFError):pass
    exact=span*config['exact_ratio'];limit=span*config['surface_ratio']
    parts={name:components(*geometry) for name,geometry in data.items()}
    result=dict(schema_version=SCHEMA,signature=signature,plane=dict(center=list(center),normal=list(normal)),objects={},summary=dict(vertex=0,triangle=0,unmatched=0,low_confidence=0))
    pairs=dict(config['object_pairs'])
    for a,b in list(pairs.items()):pairs.setdefault(b,a)
    for name,(points,tris) in data.items():
        signed=[normal.dot(p-center) for p in points]
        partner=pairs.get(name)
        if partner is None:
            partner=name if min(signed)<=exact and max(signed)>=-exact else counterpart(name,info['objects'])
        rows=[];source_parts,_,source_normals=parts[partner] if partner else ({},{},[])
        opposite_winding=bool(partner and scene.objects[name].matrix_world.determinant()*scene.objects[partner].matrix_world.determinant()<0)
        target_parts,part_index,target_normals=parts[name]
        centers=KDTree(len(source_parts)) if source_parts else None
        if centers:
            for idx,part in source_parts.items():centers.insert(part['center'],idx)
            centers.balance()
        selected_parts={}
        for k,part in target_parts.items():
            if partner==name and min(normal.dot(points[i]-center) for i in part['vertices'])<=exact and max(normal.dot(points[i]-center) for i in part['vertices'])>=-exact:
                selected_parts[k]=k;continue
            ranked=sorted((distance,idx) for _,idx,distance in centers.find_n(reflected(part['center'],normal,center),min(2,len(source_parts)))) if centers else []
            if ranked and ranked[0][0]<=limit and (len(ranked)==1 or ranked[1][0]-ranked[0][0]>exact):selected_parts[k]=ranked[0][1]
        for index,p in enumerate(points):
            component=source_parts.get(selected_parts.get(part_index[index]));entry=None
            q=reflected(p,normal,center);desired=reflected(target_normals[index],normal)
            def normal_ok(n):
                dot=desired.dot(n)
                # Negative-scale mirrored objects can retain the opposite triangle winding.
                if opposite_winding:dot=abs(dot)
                return not desired.length or not n.length or dot>=config['normal_dot_min']
            if component:
                candidates=sorted(component['tree'].find_range(q,exact),key=lambda x:(x[2],x[1]))
                candidates=[v for v in candidates if normal_ok(source_normals[v[1]])]
                if candidates:
                    point,vertex,distance=candidates[0];entry=dict(method='vertex',indices=[vertex],weights=[1.],distance=distance,confidence=1. if len(candidates)==1 else .5)
                elif component['bvh']:
                    point,n,tri_index,distance=component['bvh'].find_nearest(q,limit)
                    if point is not None and normal_ok(n):
                        ids=component['triangles'][tri_index];weights=barycentric(point,*(data[partner][0][i] for i in ids))
                        if weights:entry=dict(method='triangle',indices=list(ids),weights=weights,distance=distance,confidence=max(0.,1-distance/limit))
            if entry:
                source_point=sum((data[partner][0][i]*w for i,w in zip(entry['indices'],entry['weights'])),Vector())
                entry['neutral_offset']=list(p-reflected(source_point,normal,center))
                result['summary'][entry['method']]+=1
                if entry['confidence']<.75:result['summary']['low_confidence']+=1
            else:result['summary']['unmatched']+=1
            rows.append(entry)
        result['objects'][name]=dict(source_object=partner,rows=rows)
    with gzip.open(path,'wt',encoding='utf-8') as f:json.dump(result,f,separators=(',',':'))
    return path,result,False


def transfer(context,manifest,root,folder):
    info=manifest['reference_profile']['modeling_symmetry'];scene=context.scene
    model_symmetry.validate(scene,info)
    path,mapping,reused=correspondence(scene,info,root,manifest['framing'],manifest['source_state']['deformation_primary'])
    n=Vector(mapping['plane']['normal']);plans={};maximum=0.
    source_delta={}
    for name in info['objects']:
        obj=scene.objects[name];keys=obj.data.shape_keys;source=keys.key_blocks[info['source_key']]
        source_delta[name]=[obj.matrix_world.to_3x3()@(p.co-b.co) for p,b in zip(source.data,keys.reference_key.data)]
    for name,match in mapping['objects'].items():
        obj=scene.objects[name];inverse=obj.matrix_world.to_3x3().inverted();base=obj.data.shape_keys.reference_key.data;coords=[]
        for i,row in enumerate(match['rows']):
            delta=Vector()
            if row:delta=reflected(sum((source_delta[match['source_object']][j]*w for j,w in zip(row['indices'],row['weights'])),Vector()),n)
            maximum=max(maximum,delta.length);point=base[i].co+inverse@delta
            if not all(math.isfinite(v) for v in point):raise ValueError('左右転写で非有限の座標: '+name)
            coords.append(point)
        plans[name]=coords
    for name,coords in plans.items():
        key=scene.objects[name].data.shape_keys.key_blocks[manifest['shape_key']]
        for point,co in zip(key.data,coords):point.co=co
        key.value=0
    context.view_layer.update()
    report=dict(schema_version=SCHEMA,method='neutral_delta_vertex_then_triangle',mapping_path=str(path.resolve()),mapping_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),cache_reused=reused,
                summary=mapping['summary'],plane=mapping['plane'],source_key=info['source_key'],target_key=manifest['shape_key'],max_world_displacement=maximum,
                initial_hashes={name:shape_revisions.coordinate_hash(scene.objects[name].data.shape_keys.key_blocks[manifest['shape_key']]) for name in plans})
    core.write_json(Path(folder)/'symmetry-transfer.json',report)
    manifest['symmetry_transfer']=report
    manifest['symmetry_job_folder']=str(Path(folder).resolve())
    return report


def record_review(folder,status,notes,unresolved_vertices=0):
    if status not in ('passed','needs_review','not_assessed') or type(unresolved_vertices) is not int or unresolved_vertices<0:raise ValueError('左右転写の検査結果が不正です')
    path=Path(folder)
    if not (path/'symmetry-transfer.json').is_file():raise ValueError('Python転写記録がありません')
    report=dict(status=status,notes=str(notes)[:20000],unresolved_vertices=unresolved_vertices)
    manifest=json.loads((path/'sculpt.json').read_text(encoding='utf-8'))
    if bpy.context.scene.name!=manifest['source_scene']:raise ValueError('左右転写の確認対象シーンが違います')
    scene=bpy.data.scenes[manifest['source_scene']]
    report['hashes']={name:shape_revisions.coordinate_hash(scene.objects[name].data.shape_keys.key_blocks[manifest['shape_key']]) for name in manifest['deformation_targets']}
    core.write_json(path/'symmetry-review.json',report)
    if manifest.get('operation') == job_retention.EXTERNAL_SYMMETRY:
        from . import native_sculpt
        preserved=native_sculpt.same_guard(native_sculpt.source_guard(bpy.context,manifest['ignored_new_keys']),manifest['source_guard'])
        with bpy.context.temp_override(scene=bpy.data.scenes[manifest['backup_scene']],view_layer=bpy.data.scenes[manifest['backup_scene']].view_layers[0]):
            backup_ok=native_sculpt.same_guard(native_sculpt.source_guard(bpy.context),manifest['backup_guard'])
        reviewed = review_passed(path)
        passed = reviewed and preserved and backup_ok
        shape_revisions.complete(scene,path,passed)
        result = dict(status='shape_keys_ready_for_manual_review' if passed else 'needs_review',
                      checks=dict(source_preserved=preserved, backup_preserved=backup_ok, python_transfer_reviewed=reviewed))
        write_external_result(path, result, passed, report['hashes'])
    return report


def review_passed(folder):
    try:
        review=json.loads((Path(folder)/'symmetry-review.json').read_text(encoding='utf-8'))
        manifest=json.loads((Path(folder)/'sculpt.json').read_text(encoding='utf-8'));scene=bpy.data.scenes[manifest['source_scene']]
        hashes={name:shape_revisions.coordinate_hash(scene.objects[name].data.shape_keys.key_blocks[manifest['shape_key']]) for name in manifest['deformation_targets']}
        return review.get('status')=='passed' and review.get('unresolved_vertices')==0 and bool(review.get('notes','').strip()) and review.get('hashes')==hashes
    except (OSError,ValueError,KeyError,AttributeError):return False


def prepare_external(context,info,expected_scene,source_key=None,expected_root=None,expected_blend=None):
    """Prompt-export route: same deterministic engine, one backup and one candidate."""
    from . import native_sculpt, normal_finish
    if context.scene.name!=expected_scene:raise ValueError('左右転写の対象シーンが違います')
    if info.get('resolve_after_source_completed'):
        if not source_key or '今回完成' in source_key:raise ValueError('今回完成した実際の反転元キーを指定してください')
        info=model_symmetry.contract(context.scene,info['source_pose'],info['target_pose'],info['objects'],source_key,expected_root)
        if info['source_key']!=source_key:raise ValueError('指定した反転元キーがありません')
    else:model_symmetry.validate(context.scene,info)
    p=context.window_manager.loopcut_image_probe
    root=Path(bpy.path.abspath(p.output_root)).resolve()
    if expected_root and (root!=Path(expected_root) or bpy.data.filepath!=expected_blend):
        raise ValueError('左右転写の対象キャラまたは .blend が変わりました')
    framing=json.loads(Path(bpy.path.abspath(p.capture_last_report)).read_text(encoding='utf-8'))['framing']
    folder=root/'symmetry-external'/__import__('uuid').uuid4().hex;folder.mkdir(parents=True)
    correspondence(context.scene,info,root,framing,p.deform_primary)
    for name in info['objects']:
        obj=context.scene.objects[name]
        if obj.mode!='OBJECT' or not obj.is_editable or not obj.data.is_editable:raise ValueError('編集可能なオブジェクトモードの対象が必要です: '+name)
    guard=native_sculpt.source_guard(context)
    backup,mapping=native_sculpt.duplicate_scene(context,context.scene,'FF_Backup_Mirror_'+folder.name[-8:])
    backup[job_retention.BACKUP_OWNER] = str(folder)
    with context.temp_override(scene=backup,view_layer=backup.view_layers[0]):backup_guard=native_sculpt.source_guard(context)
    bpy.ops.wm.save_as_mainfile(filepath=str(folder/'input.blend'),copy=True,check_existing=False)
    key_name=info['target_pose']
    if any(context.scene.objects[n].data.shape_keys and key_name in context.scene.objects[n].data.shape_keys.key_blocks for n in info['objects']):key_name+='_FF_'+folder.name[-8:]
    for name in info['objects']:
        obj=context.scene.objects[name]
        if obj.mode!='OBJECT' or not obj.is_editable or not obj.data.is_editable:raise ValueError('編集可能なオブジェクトモードの対象が必要です: '+name)
        if obj.data.users>1:
            previous_keys = obj.data.shape_keys
            obj.data = obj.data.copy()
            normal_finish.rebind_copied_mesh(obj, previous_keys)
        obj.shape_key_add(name=key_name,from_mix=False).value=0
    manifest=dict(operation=job_retention.EXTERNAL_SYMMETRY,source_scene=context.scene.name,reference_profile=model_symmetry.profile(info),shape_key=key_name,
                  framing=framing,source_state=dict(deformation_primary=p.deform_primary),deformation_targets=info['objects'],backup_scene=backup.name,
                  source_guard=guard,backup_guard=backup_guard,ignored_new_keys={name:[key_name] for name in info['objects']})
    transfer(context,manifest,root,folder);core.write_json(folder/'sculpt.json',manifest);shape_revisions.register(context.scene,manifest,folder)
    return dict(folder=str(folder),shape_key=key_name,summary=manifest['symmetry_transfer']['summary'],backup_scene=backup.name)


def write_external_result(path, result, ready, hashes):
    if ready:
        result['retention'] = dict(status='pending_save', hashes=hashes)
    job_retention.write_result(path/'result.json', result)


def finish_external(folder):
    from . import native_sculpt
    path=Path(folder);manifest=json.loads((path/'sculpt.json').read_text(encoding='utf-8'))
    if bpy.context.scene.name!=manifest['source_scene']:raise ValueError('固定反転の対象シーンが違います')
    model_symmetry.validate(bpy.context.scene,manifest['reference_profile']['modeling_symmetry'])
    preserved=native_sculpt.same_guard(native_sculpt.source_guard(bpy.context,manifest['ignored_new_keys']),manifest['source_guard'])
    backup=bpy.data.scenes[manifest['backup_scene']]
    with bpy.context.temp_override(scene=backup,view_layer=backup.view_layers[0]):backup_ok=native_sculpt.same_guard(native_sculpt.source_guard(bpy.context),manifest['backup_guard'])
    cleanup,finish=native_sculpt.finish_candidate(bpy.context,manifest,path,preserved and backup_ok)
    rows,hashes=native_sculpt.geometry(manifest,bpy.context.scene);summary=manifest['symmetry_transfer']['summary']
    ready=preserved and backup_ok and not summary['unmatched'] and not summary['low_confidence']
    shape_revisions.complete(bpy.context.scene,path,ready)
    result=dict(status='shape_keys_ready_for_manual_review' if ready else 'needs_review',checks=dict(source_preserved=preserved,backup_preserved=backup_ok),summary=summary,ai_used=False,spike_cleanup=cleanup,normal_finish=finish,geometry=rows,geometry_hashes=hashes)
    write_external_result(path, result, ready, hashes)
    return result
