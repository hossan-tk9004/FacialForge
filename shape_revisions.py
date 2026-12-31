"""Per-expression shape provenance, revision snapshots and explicit promotion."""
import hashlib
import json
from array import array
from contextlib import contextmanager
from pathlib import Path

from . import core

REGISTRY='_facial_forge_shape_registry'


def records(scene):
    raw=scene.get(REGISTRY,'[]')
    value=json.loads(raw)
    if not isinstance(value,list):raise ValueError('シェイプ履歴の形式が不正です')
    return value


def save(scene,rows):scene[REGISTRY]=json.dumps(rows,ensure_ascii=False)


@contextmanager
def shape_edit(scene, objects):
    """Keep in-memory copies of the affected meshes until an edit commits."""
    import bpy

    registry = scene.get(REGISTRY)
    backups = []
    paths = {}
    try:
        for obj in objects:
            original = obj.data
            backup = original.copy()
            backups.append((obj, original, backup, obj.active_shape_key_index))
            for keys in (original.shape_keys, backup.shape_keys):
                for owner, attribute in animated_paths(keys):
                    if owner.id_data != original.shape_keys:
                        paths[(owner.as_pointer(), attribute)] = owner, attribute, getattr(owner, attribute)
        try:
            yield
        except Exception:
            for owner, attribute, path in paths.values():
                setattr(owner, attribute, path)
            for obj, original, backup, active in backups:
                mesh_name, key_name = original.name, original.shape_keys.name
                for owner, _ in animated_paths(original.shape_keys):
                    if isinstance(owner, bpy.types.DriverTarget) and owner.id_data != original.shape_keys:
                        owner.id = backup.shape_keys
                obj.data = backup
                bpy.data.meshes.remove(original)
                backup.name = mesh_name
                backup.shape_keys.name = key_name
                obj.active_shape_key_index = active
            if registry is not None:
                scene[REGISTRY] = registry
            elif REGISTRY in scene:
                del scene[REGISTRY]
            scene.view_layers[0].update()
            raise
    finally:
        for obj, _, backup, _ in backups:
            if obj.data != backup:
                bpy.data.meshes.remove(backup)


def register(scene,manifest,folder):
    rows=records(scene)
    job=str(Path(folder).resolve())
    if any(row.get('job')==job for row in rows):return
    revision=manifest.get('revision') or {}
    rows.append(dict(pose=manifest['reference_profile']['pose_id'],key=manifest['shape_key'],
        objects=manifest['deformation_targets'],job=job,mode='mirror' if manifest.get('reference_profile',{}).get('modeling_symmetry') else revision.get('mode','new'),status='working'))
    save(scene,rows)


def import_jobs(scene,jobs):
    for job in jobs:
        if job.get('operation')!='sculpt':continue
        path=Path(job['id'])
        try:
            manifest=json.loads((path/'sculpt.json').read_text(encoding='utf-8'))
            if manifest['source_scene']!=scene.name:continue
            if manifest.get('quality_review'):continue
            pose=manifest['reference_profile']['pose_id']
            if job.get('pose')!=pose:continue
            if not any(scene.objects.get(n) and scene.objects[n].data.shape_keys and manifest['shape_key'] in scene.objects[n].data.shape_keys.key_blocks for n in manifest['deformation_targets']):continue
            register(scene,manifest,path)
            complete(scene,path,job.get('phase')=='completed')
        except (OSError,ValueError,KeyError,AttributeError):continue
    # Upgrade completed first versions saved by older releases, without replacing any keys.
    rows=records(scene)
    for row in rows:
        if row.get('status')=='ready' and initial_production(scene,row):row['status']='applied'
    save(scene,rows)


def initial_production(scene,row):
    """Only a finished first version already occupying the canonical name qualifies."""
    if row.get('mode') not in ('new','difference') or row.get('key')!=row.get('pose'):return False
    targets=row.get('objects') or []
    if not targets:return False
    for name in targets:
        obj=scene.objects.get(name)
        keys=obj.data.shape_keys if obj and obj.type=='MESH' else None
        key=keys.key_blocks.get(row['key']) if keys else None
        if key is None or key==keys.reference_key or not keys.use_relative or key.relative_key!=keys.reference_key:return False
    return True


def complete(scene,folder,ready):
    job=str(Path(folder).resolve());rows=records(scene)
    for row in rows:
        if row['job']==job and row['status'] not in ('applied','superseded'):
            row['status']=('applied' if initial_production(scene,row) else 'ready') if ready else 'needs_review'
    save(scene,rows)


def owned_by(row,root):
    if root is None:
        return True
    job=Path(row.get('job') or '.')
    return '..' not in job.parts and job.is_relative_to(root)


def foreign_keys(rows,root):
    return {(name,row['key']) for row in rows if not owned_by(row,root) for name in row['objects']}


def inventory(scene,pose,targets,root=None):
    result=[]
    registry=records(scene)
    protected=foreign_keys(registry,root)
    rows=[r for r in registry if r['pose']==pose and owned_by(r,root)]
    names=list(dict.fromkeys([pose]+[r['key'] for r in rows]))
    for name in names:
        owners=[r for r in rows if r['key']==name]
        present=[]
        for target in targets:
            if (target,name) in protected:continue
            obj=scene.objects.get(target)
            if obj and obj.type=='MESH' and obj.data.shape_keys and name in obj.data.shape_keys.key_blocks:
                if name==pose or any(target in r['objects'] for r in owners):present.append(target)
        if not present:continue
        latest=owners[-1] if owners else {}
        # Listing and manual adoption depend on existing keys, never coordinate hashes,
        # saved job results or an AI quality verdict. Quality remains the user's choice.
        missing=[n for n in targets if n not in present]
        mismatch=bool(latest and set(latest.get('objects',[]))!=set(targets))
        candidate=bool(latest and (name!=pose or latest.get('status') not in ('applied','original')))
        manual_review=candidate and latest.get('status') not in ('ready','applied')
        result.append(dict(key=name,objects=present,missing=missing,target_mismatch=mismatch,
            mode=latest.get('mode','original'),status=latest.get('status','original'),job=latest.get('job',''),
            manual_review_required=manual_review,
            manual_review_reason='品質はBlenderで確認してから適応してください（適応前にバックアップします）' if manual_review else '',
            can_apply=candidate and bool(targets) and not missing and not mismatch))
    return result


def selection(scene,pose,targets,preferred='',root=None):
    return select_option(inventory(scene,pose,targets,root),pose,preferred)


def select_option(options,pose,preferred):
    if any(row['key']==preferred for row in options):return preferred
    if any(row['key']==pose for row in options):return pose
    return options[-1]['key'] if options else ''


def refresh(scene,pose,targets,preferred='',root=None):
    """Read actual RNA every time, retaining provenance for keys restored by Undo."""
    options=inventory(scene,pose,targets,root)
    history=history_plan(scene,pose,root)
    return dict(options=options,selection=select_option(options,pose,preferred),history=history,
                history_count=sum(len(keys) for keys in history.values()))


MOUTH_SOURCES=('jawOpen','jawOpen_mouthClose')


def coordinate_hash(key):
    coords=array('f',[0.0])*(len(key.data)*3)
    key.data.foreach_get('co',coords)
    return hashlib.sha256(coords.tobytes()).hexdigest()


def modeling_order(poses):
    poses=list(poses)
    if 'mouthClose' not in poses:return poses
    missing=[name for name in MOUTH_SOURCES if name not in poses]
    if missing:raise ValueError('mouthCloseの生成順序に必要な表情がありません: '+', '.join(missing))
    return list(MOUTH_SOURCES)+['mouthClose']+[name for name in poses if name not in (*MOUTH_SOURCES,'mouthClose')]


def mouth_close_status(scene,targets):
    """Only canonical production keys are eligible; no AI or evaluated viewport needed."""
    targets=list(dict.fromkeys(targets));rows=records(scene);sources=[];errors=[];fingerprints={}
    if not targets:errors.append('変形対象メッシュを指定してください')
    for pose in MOUTH_SOURCES:
        issues=[];details={}
        owners=[r for r in rows if r['pose']==pose and r['key']==pose and r.get('status')!='superseded']
        if owners and owners[-1].get('status')!='applied':issues.append('候補を本番に適応してください')
        for name in targets:
            obj=scene.objects.get(name)
            keys=obj.data.shape_keys if obj and obj.type=='MESH' else None
            key=keys.key_blocks.get(pose) if keys else None
            if key is None:
                issues.append(name+' に本番キーがありません');continue
            if owners and name not in owners[-1].get('objects',[]):issues.append(name+' は適応時の対象に含まれていません')
            if not keys.use_relative or key==keys.reference_key or key.relative_key!=keys.reference_key:
                issues.append(name+' はBasis基準の相対キーではありません');continue
            if key.vertex_group:issues.append(name+' のキーに頂点グループ制限があります');continue
            if len(key.data)!=len(obj.data.vertices):issues.append(name+' の頂点数が一致しません');continue
            details[name]=dict(key=pose,vertices=len(key.data),coordinates_sha256=coordinate_hash(key))
            base=coordinate_hash(keys.reference_key)
            edges=array('i',[0])*(len(obj.data.edges)*2);obj.data.edges.foreach_get('vertices',edges)
            topology=hashlib.sha256(edges.tobytes()).hexdigest()
            fingerprints.setdefault(name,dict(basis=base,topology=topology))[pose]=details[name]['coordinates_sha256']
        sources.append(dict(pose=pose,key=pose,ready=not issues,issues=issues,objects=details))
        errors.extend(pose+': '+issue for issue in issues)
    signature=hashlib.sha256(json.dumps(fingerprints,sort_keys=True).encode()).hexdigest()
    latest=next((r for r in reversed(rows) if r['pose']=='mouthClose' and r.get('mode')=='difference' and r.get('status')!='superseded'),None)
    stale=False
    if latest:
        stale=latest.get('source_signature')!=signature or set(latest['objects'])!=set(targets)
        for name in targets:
            obj=scene.objects.get(name);keys=obj.data.shape_keys if obj and obj.type=='MESH' else None
            key=keys.key_blocks.get(latest['key']) if keys else None
            if not key or coordinate_hash(key)!=latest.get('result_hashes',{}).get(name):stale=True
    return dict(ready=not errors,sources=sources,errors=errors,signature=signature,
                calculated=bool(latest),stale=stale,key=latest['key'] if latest else '',
                message=' / '.join(errors) if errors else '再計算が必要です' if stale else '差分計算済み' if latest else '計算元の本番シェイプが揃っています')


def derive_mouth_close(context,targets,output):
    """Create a reviewable delta candidate. Existing production and history are retained."""
    import math
    from . import normal_finish
    targets=list(dict.fromkeys(targets))
    scene=context.scene;status=mouth_close_status(scene,targets)
    if not status['ready']:raise ValueError(status['message'])
    plans=[]
    for name in targets:
        obj=scene.objects[name]
        if obj.mode!='OBJECT' or not obj.is_editable or not obj.data.is_editable or obj.data.users>1:
            raise ValueError('独立した編集可能なメッシュをオブジェクトモードで指定してください: '+name)
        keys=obj.data.shape_keys;base=keys.reference_key
        jaw=keys.key_blocks['jawOpen'];combined=keys.key_blocks['jawOpen_mouthClose']
        coords=array('f',(b.co[i]+c.co[i]-j.co[i] for b,c,j in zip(base.data,combined.data,jaw.data) for i in range(3)))
        if not all(math.isfinite(value) for value in coords):raise ValueError('非有限の頂点座標があります: '+name)
        plans.append((obj,coords,obj.active_shape_key_index))
    folder=Path(output)
    name='mouthClose'
    if any(obj.data.shape_keys.key_blocks.get(name) for obj,_,_ in plans):name+='__FF_'+folder.name
    created=[]
    try:
        for obj,coords,active in plans:
            key=obj.shape_key_add(name=name,from_mix=False);created.append((obj,key,active))
            if key.name!=name:raise ValueError('差分キー名を確保できません: '+obj.name)
            key.relative_key=obj.data.shape_keys.reference_key;key.value=0
            key.data.foreach_set('co',coords)
            obj.active_shape_key_index=active
        hashes={obj.name:coordinate_hash(key) for obj,key,_ in created}
        finish = normal_finish.run(context, dict(deformation_targets=targets, shape_key=name))
        record=dict(pose='mouthClose',key=name,objects=list(targets),job=str(folder.resolve()),mode='difference',status='ready',
                    source_signature=status['signature'],result_hashes=hashes,formula='Basis + jawOpen_mouthClose - jawOpen',
                    normal_finish=finish)
        if initial_production(scene,record):record['status']='applied'
        rows=records(scene)
        rows.append(record)
        save(scene,rows)
    except Exception:
        for obj,key,active in reversed(created):
            normal_finish.remove(obj, key)
            obj.shape_key_remove(key)
            obj.active_shape_key_index=active
        raise
    return record


def describe(obj,key):
    coords=array('f',[0.0])*(len(key.data)*3);key.data.foreach_get('co',coords)
    base=obj.data.shape_keys.reference_key
    maximum=0.0;moved=0
    for point,ref in zip(key.data,base.data):
        distance=(point.co-ref.co).length
        maximum=max(maximum,distance)
        moved+=distance>1e-8
    return dict(key=key.name,vertices=len(key.data),coordinates_sha256=hashlib.sha256(coords.tobytes()).hexdigest(),
                relative_to=key.relative_key.name,vertex_group=key.vertex_group,moved_vertices=moved,max_displacement=maximum)


def request(context,p,pose,mode,source,prompt):
    if mode not in ('edit','rebuild'):raise ValueError('未知の修正モードです')
    targets=[r.name for r in p.deform_objects if r.include]
    options=inventory(context.scene,pose,targets,p.output_root or None)
    selected=next((r for r in options if r['key']==source),None)
    if not selected or p.deform_primary not in selected['objects']:
        raise ValueError('主変形メッシュに存在する修正元シェイプを選択してください')
    info={}
    for name in targets:
        obj=context.scene.objects.get(name)
        if obj is None or obj.type!='MESH':raise ValueError('修正対象が不足: '+name)
        keys=obj.data.shape_keys
        info[name]=[]
        for option in options:
            if name not in option['objects']:continue
            key=keys.key_blocks[option['key']]
            if key==keys.reference_key:raise ValueError('Basisは修正元に指定できません: '+name)
            if key.relative_key!=keys.reference_key:
                raise ValueError('Basis以外に相対指定された修正元・履歴キーは未対応です: '+name+' / '+key.name)
            info[name].append(describe(obj,key))
    return dict(mode=mode,source_key=source,prompt=str(prompt)[:100000],shapes=info,
                reference_note='元キーと他の修正版は作業シーンとバックアップに保持。必要に応じてdata[i].coを直接読み取って比較する。')


def initialize(obj,key,revision):
    if not obj.data.shape_keys:return
    original=obj.data.shape_keys.key_blocks.get(revision['source_key'])
    if original is None:return  # Auxiliary meshes without that expression start at Basis.
    key.vertex_group=original.vertex_group
    key.slider_min=original.slider_min;key.slider_max=original.slider_max
    key.interpolation=original.interpolation
    if revision['mode']=='edit':
        coords=array('f',[0.0])*(len(original.data)*3)
        original.data.foreach_get('co',coords);key.data.foreach_set('co',coords)


def prompt_section(manifest):
    revision=manifest.get('revision')
    if not revision:return ''
    method=('指定キーは修正元の座標を複製済み。Neutralへ初期化せず、この形状から必要な部分だけ修正し、良い部分を保持する。修正元・他の版は読み取り専用。'
            if revision['mode']=='edit' else
            '指定キーはNeutral/Basisから作成済み。修正元の座標を新しいキーへコピーせず作り直す。修正前・他の修正版の良い部分と問題点を読み取り、参照として活用する。')
    return ('## 個別修正のモードと既存シェイプ\n'+method+'\n修正元: '+revision['source_key']+
            '\n再開時は現在の指定キーを維持し、このモードの初期化を再実行しない。表示確認時は同じ表情の旧版と指定キーを重ねず、既存キーの強度は確認後に元へ戻す。\n歯・眼球・補助メッシュを含む指定変形対象について、重み・角度メモ・表情メモ・全体追加指示を引き継ぐ。'+
            '\n既存シェイプ情報（座標はシーン／バックアップのキーから読む）:\n'+json.dumps(revision['shapes'],ensure_ascii=False)+
            '\n## ユーザーの個別修正指示（原文）\n'+revision['prompt']+'\n')


def action_curves(action):
    if not action:return []
    if hasattr(action,'fcurves'):return list(action.fcurves)
    return [curve for layer in action.layers for strip in layer.strips for bag in getattr(strip,'channelbags',[]) for curve in bag.fcurves]


def animated_paths(keys, *, excluding_finish_for=None):
    """Paths owned by this Key, plus driver-variable references from other IDs."""
    import bpy
    generated = set()
    if excluding_finish_for is not None:
        from . import normal_finish
        for key in keys.key_blocks:
            modifier = normal_finish.generated_modifier(excluding_finish_for, key)
            if modifier:
                generated.update(curve.as_pointer() for curve in normal_finish.modifier_drivers(excluding_finish_for, modifier))
    paths=[];animation=keys.animation_data
    if animation:
        curves=list(animation.drivers)+action_curves(animation.action)
        for track in animation.nla_tracks:
            for strip in track.strips:curves+=action_curves(strip.action)
        paths.extend((curve,'data_path') for curve in curves)
    for prop in bpy.data.bl_rna.properties:
        if prop.type!='COLLECTION':continue
        for block in getattr(bpy.data,prop.identifier):
            animation=getattr(block,'animation_data',None)
            if not animation:continue
            for curve in animation.drivers:
                if curve.as_pointer() in generated:continue
                for variable in curve.driver.variables:
                    for target in variable.targets:
                        if target.id==keys:paths.append((target,'data_path'))
    unique={}
    for owner,attr in paths:unique[(owner.as_pointer(),attr)]=(owner,attr)
    return list(unique.values())


def apply(context,pose,chosen,targets,output,root=None):
    from . import normal_finish
    scene=context.scene
    option=next((row for row in inventory(scene,pose,targets,root) if row['key']==chosen),None)
    if not option or not option['can_apply']:raise ValueError('現在の対象メッシュに存在する修正版を選択してください。適応済みの本番キーは適応対象ではありません')
    rows=records(scene);plans=[]
    protected=foreign_keys(rows,root)
    for name in targets:
        obj=scene.objects.get(name)
        if obj is None or obj.type!='MESH' or obj.mode!='OBJECT':raise ValueError('対象をオブジェクトモードにしてください: '+name)
        if not obj.is_editable or not obj.data.is_editable:raise ValueError('編集できないリンク対象です: '+name)
        if obj.data.users>1:raise ValueError('他のオブジェクトとメッシュを共有しています: '+name)
        keys=obj.data.shape_keys;candidate=keys.key_blocks[chosen]
        owned={r['key'] for r in rows if r['pose']==pose and name in r['objects']}
        owned.add(pose)
        if (name,pose) in protected and pose in keys.key_blocks:
            raise ValueError('別キャラの本番キーがあります: '+name+' / '+pose)
        old=[key for key in keys.key_blocks if key.name in owned and (name,key.name) not in protected
             and key!=candidate and key!=keys.reference_key]
        for key in keys.key_blocks:
            if key not in old and key.relative_key in old:
                raise ValueError('旧キーを相対基準に使う別キーがあるため適応できません: '+name+' / '+key.name)
        original=keys.key_blocks.get(pose)
        if candidate==keys.reference_key or original==keys.reference_key:raise ValueError('Basisは本番シェイプへの適応対象にできません')
        paths=[(owner,attr,getattr(owner,attr)) for owner,attr in animated_paths(keys, excluding_finish_for=obj)]
        canonical_prefix=original.path_from_id() if original else None
        for key in old:
            if key==original:continue
            prefix=key.path_from_id()
            if any(path==prefix or path.startswith(prefix+'.') for _,_,path in paths):
                raise ValueError('旧修正版にアニメーション参照があります: '+name+' / '+key.name)
        retained=[(owner,attr,path) for owner,attr,path in paths if canonical_prefix and (path==canonical_prefix or path.startswith(canonical_prefix+'.'))]
        plans.append((obj,candidate,original,old,retained))
    removed_finishes = [(obj, modifier) for obj, _, _, old, _ in plans for key in old
                        if (modifier := normal_finish.generated_modifier(obj, key))]
    with shape_edit(scene, (plan[0] for plan in plans)):
        removed={}
        for obj,candidate,original,old,paths in plans:
            value=original.value if original and original!=candidate else 0.0
            if original and original!=candidate:original.name='FF_Old_'+pose+'_'+Path(output).name[-8:]
            candidate.name=pose
            if candidate.name!=pose:raise RuntimeError('本番キー名を確保できませんでした: '+obj.name)
            # Restore canonical animation paths before deleting the old key so Blender retains them.
            for owner,attr,path in paths:setattr(owner,attr,path)
            removed[obj.name]=[key.name for key in old]
            for key in old:obj.shape_key_remove(key)
            candidate.value=value
            obj.active_shape_key_index=obj.data.shape_keys.key_blocks.find(pose)
        for row in rows:
            if row['pose']!=pose or not owned_by(row,root):continue
            if row['key']==chosen:row.update(key=pose,status='applied')
            else:row['status']='superseded'
        save(scene,rows);scene.view_layers[0].update()
        record=dict(status='applied',pose=pose,key=pose,previous_candidate=chosen,removed=removed,
                    manual_review_required=option.get('manual_review_required',False),manual_review_reason=option.get('manual_review_reason',''))
        core.write_json(Path(output)/'apply.json',record)
    for obj, modifier in removed_finishes:
        normal_finish.remove_modifier(obj, modifier)
    scene.view_layers[0].update()
    return record


def history_plan(scene,pose,root=None):
    """All registered historical keys in the working scene, independent of current mesh selection."""
    planned={}
    rows=records(scene)
    protected=foreign_keys(rows,root)
    for row in rows:
        if row['pose']!=pose or row['key']==pose or not owned_by(row,root):continue
        for name in row['objects']:
            if (name,row['key']) in protected:continue
            obj=scene.objects.get(name)
            if obj is None or obj.type!='MESH' or not obj.data.shape_keys:continue
            key=obj.data.shape_keys.key_blocks.get(row['key'])
            if key is None or key==obj.data.shape_keys.reference_key:continue
            planned.setdefault(name,[])
            if key.name not in planned[name]:planned[name].append(key.name)
    return {name:sorted(keys) for name,keys in sorted(planned.items())}


def clear_history(context,pose,output,token,expected,root=None):
    """Deterministic operation called by Loopcut run_python or the verified BlenderMCP."""
    from . import normal_finish
    scene=context.scene
    planned=history_plan(scene,pose,root)
    if planned!=expected:raise ValueError('履歴シェイプが実行前に変わりました。一覧を確認して再実行してください')
    plans=[]
    for name,names in planned.items():
        obj=scene.objects[name]
        if obj.mode!='OBJECT' or not obj.is_editable or not obj.data.is_editable:
            raise ValueError('オブジェクトモードの編集可能なメッシュが必要です: '+name)
        if obj.data.users>1:raise ValueError('他のオブジェクトとメッシュを共有しています: '+name)
        keys=obj.data.shape_keys
        old=[keys.key_blocks[key] for key in names]
        if any(key==keys.reference_key or key.name==pose for key in old):raise ValueError('本番キーまたはBasisは削除できません')
        for key in keys.key_blocks:
            if key not in old and key.relative_key in old:
                raise ValueError('履歴を相対基準に使う別のキーがあるため削除できません: '+name+' / '+key.name)
        paths=[getattr(owner,attr) for owner,attr in animated_paths(keys, excluding_finish_for=obj)]
        for key in old:
            prefix=key.path_from_id()
            if any(path==prefix or path.startswith(prefix+'.') for path in paths):
                raise ValueError('履歴キーにアニメーション／ドライバーの参照があります: '+name+' / '+key.name)
        plans.append((obj,old))
    record=dict(status='cleared' if planned else 'noop',pose=pose,token=token,removed=planned,
                removed_count=sum(len(names) for names in planned.values()),scene=scene.name)
    removed_finishes = [(obj, modifier) for obj, old in plans for key in old
                        if (modifier := normal_finish.generated_modifier(obj, key))]
    with shape_edit(scene, (obj for obj, _ in plans)):
        for obj,old in plans:
            for key in old:obj.shape_key_remove(key)
        if plans:
            rows=records(scene)
            for row in rows:
                if (row['pose']==pose and owned_by(row,root)
                        and any(row['key'] in planned.get(name,()) for name in row['objects'])):
                    row['status']='superseded'
            save(scene,rows)
            scene.view_layers[0].update()
        core.write_json(Path(output)/'clear.json',record)
    for obj, modifier in removed_finishes:
        normal_finish.remove_modifier(obj, modifier)
    if removed_finishes:
        scene.view_layers[0].update()
    return record
