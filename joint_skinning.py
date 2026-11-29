"""Reference-guided joint/skinning jobs; independent backups and measured rotation tests."""
import hashlib
import json
import math
from pathlib import Path
import struct
from uuid import uuid4

import bpy
from mathutils import Euler
from . import core,weights_core,shape_revisions,anatomy_contract,codex_sculpt,blender_skills

OPERATION='joint_skinning'
ROOT_BONE='face_root_jnt'
FACIAL_BONES=(ROOT_BONE,'L_eye_jnt','R_eye_jnt','C_jaw_jnt')
KINDS={'eyes':dict(title='目のジョイントを作成する',bones=['L_eye_jnt','R_eye_jnt'],
    poses=['eyeLook'+direction+side for side in ('Left','Right') for direction in ('Up','Down','In','Out')]),
    'jaw':dict(title='顎のジョイントを作成する',bones=['C_jaw_jnt'],poses=['jawOpen'])}


def is_job(manifest):return manifest.get('operation')==OPERATION


def required_tests(kind):
    return {bone+':'+step for bone in KINDS[kind]['bones'] for step in (('up','down','in','out') if kind=='eyes' else ('open_025','open_050','open_075','open_100'))}


def availability(store,kind):
    spec=KINDS[kind];missing=[]
    for pose in spec['poses']:
        if not store.data['approvals'].get(pose):missing.append(pose)
        elif any(not (store.selected(pose,a) or {}).get('image') or not Path(store.selected(pose,a)['image']).is_file() for a in weights_core.ANGLES):missing.append(pose)
    targets=store.data['config'].get('meshTargets',[])
    return dict(ready=bool(targets) and not missing,missing=missing,poses=spec['poses'],bones=spec['bones'],
        message='変形対象メッシュを指定してください' if not targets else '承認済みの実画像が不足: '+', '.join(missing) if missing else f'承認済み参照 {len(spec["poses"])}表情 / {len(spec["poses"])*5}画像')


def matrix(value):return [[round(float(v),9) for v in row] for row in value]


def snapshot(scene):
    meshes={};rigs={}
    for obj in scene.objects:
        if obj.type=='MESH':
            groups={g.index:g.name for g in obj.vertex_groups};weights={name:hashlib.sha256() for name in groups.values()}
            for vertex in obj.data.vertices:
                for item in vertex.groups:weights[groups[item.group]].update(struct.pack('<If',vertex.index,item.weight))
            base=hashlib.sha256()
            for vertex in obj.data.vertices:base.update(struct.pack('<3f',*vertex.co))
            topology=hashlib.sha256(json.dumps([tuple(p.vertices) for p in obj.data.polygons]).encode()).hexdigest()
            keys=obj.data.shape_keys
            meshes[obj.name]=dict(geometry=base.hexdigest(),topology=topology,matrix=matrix(obj.matrix_world),parent=obj.parent.name if obj.parent else None,
                shapes={k.name:dict(hash=shape_revisions.coordinate_hash(k),value=k.value,relative=k.relative_key.name,group=k.vertex_group,mute=k.mute) for k in keys.key_blocks} if keys else {},
                groups={name:h.hexdigest() for name,h in weights.items()},
                modifiers=[dict(name=m.name,type=m.type,target=m.object.name if m.type=='ARMATURE' and m.object else None,viewport=m.show_viewport,render=m.show_render) for m in obj.modifiers])
        if obj.type=='ARMATURE':
            rigs[obj.name]=dict(matrix=matrix(obj.matrix_world),bones={bone.name:dict(head=list(bone.head_local),tail=list(bone.tail_local),
                matrix=matrix(bone.matrix_local),parent=bone.parent.name if bone.parent else None,deform=bone.use_deform) for bone in obj.data.bones},
                poses={bone.name:matrix(bone.matrix_basis) for bone in obj.pose.bones})
    return dict(scene=scene.name,meshes=meshes,rigs=rigs)


def digest(value):return hashlib.sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()


def result_hash(state, manifest):
    """Identify the completed joints and their skinning on the intended meshes."""
    bones = [ROOT_BONE, *manifest['bones']]
    rigs = {name: dict(matrix=rig['matrix'], bones={bone: rig['bones'][bone]
                                                  for bone in bones if bone in rig['bones']})
            for name, rig in state['rigs'].items() if any(bone in rig['bones'] for bone in bones)}
    meshes = {}
    for name in manifest['deformation_targets']:
        mesh = state['meshes'][name]
        meshes[name] = dict(topology=mesh['topology'], geometry=mesh['geometry'], matrix=mesh['matrix'],
                            groups={bone: mesh['groups'].get(bone) for bone in manifest['bones']},
                            modifiers=[m for m in mesh['modifiers'] if m['type'] == 'ARMATURE'])
    return digest(dict(rigs=rigs, meshes=meshes))


def inventory(scene,bones):
    return {bone:[obj.name for obj in scene.objects if obj.type=='ARMATURE' and bone in obj.data.bones] for bone in bones}


def collect(context,store,kind):
    if kind not in KINDS:raise ValueError('未知のジョイント処理です')
    available=availability(store,kind)
    if not available['ready']:raise ValueError(available['message'])
    targets=store.data['config']['meshTargets']
    for name in targets:
        obj=context.scene.objects.get(name)
        if not obj or obj.type!='MESH' or obj.mode!='OBJECT' or not obj.is_editable or not obj.data.is_editable:raise ValueError('編集可能なメッシュをオブジェクトモードで指定してください: '+name)
        if obj.data.users>1:raise ValueError('共有メッシュは先にシングルユーザーにしてください: '+name)
    for obj in context.scene.objects:
        if obj.type=='ARMATURE' and obj.mode!='OBJECT':raise ValueError('Armatureをオブジェクトモードにしてください: '+obj.name)
    existing=inventory(context.scene,[ROOT_BONE,*KINDS[kind]['bones']])
    if any(len(rigs)>1 for rigs in existing.values()):raise ValueError('同名ジョイントが複数のArmatureに存在します。対象を一意にしてください')
    profiles=[];views={}
    for pose in KINDS[kind]['poses']:
        profile=store.weights(pose);profiles.append(profile)
        for angle,view in profile['views'].items():views[pose+'__'+angle]={**view,'enabled':True}
    return dict(operation=OPERATION,kind=kind,title=KINDS[kind]['title'],bones=KINDS[kind]['bones'],root_bone=ROOT_BONE,skinning_contract_version=2,
        blender_skills=blender_skills.snapshot(store.data['config'].get('useBlenderSkill',True)),
        source_scene=context.scene.name,deformation_targets=list(targets),reference_profiles=profiles,
        reference_profile=dict(pose_id='rig_'+kind,views=views),existing_bones=existing,
        additional_instructions=store.data['config'].get('overallMemo',''),
        anatomy=anatomy_contract.contract(manual_review=True))


def prompt(manifest,route=None,resuming=False):
    kind=manifest['kind'];folder=Path(manifest['job_folder']);scope=manifest['deformation_targets']
    eye='''眼球の中心と回転軸を幾何から特定し、L_eye_jnt / R_eye_jntを配置する。左右はキャラクター自身の左右。
眼球を上下・内外へ回転し、眼球は剛体に近い動き、眼瞼・顔・歯への不要な影響、眼球表面の補助メッシュの追従を確認する。
左右別メッシュなら各眼に対応するグループを使い、見えている名前だけで左右を決めない。'''
    jaw='''顎関節の左右の下顎頭付近の軸を考慮し、C_jaw_jntの位置・向きと回転軸を配置する。
jawOpenを下顎の回転・必要な並進として再現し、単純な顔の縦伸ばしにしない。単一骨の回転で広い開口を近似しきれない点は明記する。
下顎・下の歯・口唇・頬・顎を必要な範囲で追従させ、上の歯・頭蓋・目・眉を不要に動かさない。上下歯が一体なら領域を分ける。
既存jawOpen等のShape Keyを重ねてジョイントの動作を偽装せず、骨とスキニングで再現できるか評価する。'''
    return f'''# Facial Forge — {manifest['title']}
実行先: {route or manifest.get('execution_route','LOOPCUT')} / 作業シーン: {manifest['source_scene']}
指定モデル: {manifest.get('requested_model','gpt-6-astra')} / 推論 {manifest.get('requested_effort','high')}。外部実行時もこの指定を確認する。
対象メッシュ: {json.dumps(scope,ensure_ascii=False)}
指定ジョイント名: {json.dumps(manifest['bones'])}
共通ジョイントルート: face_root_jnt（Armature内のボーン。空オブジェクトではない）
ジョブフォルダ: {folder}
{'再開。現在の骨・スキニング・検査記録を保持し未完了の手順のみ進める。バックアップを作り直さない。' if resuming else 'まず現在の骨とスキニングを検査し、正常なら再配置・再スキニングをせず、そのウエイトを保持して終了する。'}
既存骨: {json.dumps(manifest['existing_bones'],ensure_ascii=False)}
既存の指定名の骨があれば必ず再利用し、.001などの重複骨や別Armatureを無用に追加しない。
既存Armature Modifier・親子関係・制約・ドライバー・グループを調べる。正常なスキニングを全面的に作り直さない。
既存の正常判定には以下のface_root_jnt階層とウエイト配分も含む。動くだけでこの要件を満たさない場合は必要部分を修正する。
問題がある、または骨がない場合だけ、必要な骨と限定したウェイト・Armature Modifierを修正する。
骨は対象メッシュの既存Armatureを優先し、適切なものがない場合のみ新規Armatureを作る。対象外の骨・メッシュは変更しない。
## 必須の階層とスキニング手順
1. face_root_jntがあれば必ず同じ骨・Armatureを再利用し、なければ最初に作成する。スキンを保持する変形ボーン(use_deform=True)にする。
   既存face_root_jntの位置・向き・既存の親は保持する。顔ルートを移動して他部位の動きを変えない。
2. 新規にスキニングする対象メッシュは、全頂点をface_root_jntへ100％割り当てて開始する。Armature Modifierで同じArmatureへ接続する。
   この対象メッシュとは上記の変形対象リスト内のメッシュ。撮影対象リストやシーン全体を勝手に処理しない。
3. L_eye_jnt / R_eye_jnt / C_jaw_jntのうち今回指定された骨を、同じArmature内でface_root_jntの直接の子として作成または再利用する。
   オフセットした関節位置を維持するためuse_connect=False。すでに骨があるなら複製せず、必要な親子関係だけ整える。
4. face_root_jntに割り振ったウエイトから、動かす領域だけを対象骨へ配分する。動かさない頂点の残りはface_root_jntへ残す。
   各頂点の変形ボーンのウエイト合計を1にし、rootの100％と可動骨のウエイトを二重に残さない。無関係な非変形用頂点グループは保持する。
5. 骨を回転して全参照画像と見比べ、形状・解剖・追従に問題のある領域のウエイトを調整する。4〜5を改善が得られるまで反復し、最終検査を記録する。
既存の正常なスキニングがある場合や再開時は、手順2の全頂点100％初期化を繰り返さない。
とくに目と顎を順に実行する際、すでに正しく配分された別の顔ジョイントのウエイトを消さず、残るrootの配分と今回の対象部位だけを調整する。
この階層・正規化と参照との一致がすでに正常なら、骨・ウエイトを一切変更せず終了する。
{eye if kind=='eyes' else jaw}
全参照画像と下記ウエイト・メモを読み、低ウエイトの角度は要点を優先する。存在しない参照を見たと主張しない。
{'添付はアングル別の8表情一覧5枚。各画像の上段はLeft、下段はRight、左からUp / Down / In / Out。各セルは元画像を維持した縮小表示。Loopcutでは必要に応じlook_at_referenceの領域指定で拡大して確認する。' if kind=='eyes' else '添付はjawOpenの5方向。'}
骨の幾何学的位置、軸、影響頂点、ウェイト正規化、意図しない貫通・他部位への影響を調べる。
検査時のShape Key強度・骨ポーズは終了後に元へ戻す。Basis・既存Shape Keys・トポロジー・変換・材質を編集しない。
元ファイルの上書き・比較レンダリング・画像生成・追加インストール・有料APIは禁止。ユーザー操作で本ジョブは自動承認済み。逐次承認は求めない。
Loopcutでは標準run_python、CODEXでは検証済みBlenderMCP専用ツールだけを使う。
保存済みの独立バックアップがあるので追加バックアップを作らない。外部出力のみでjob_folder内にrig.jsonがなければ、
最初に FacialForge.joint_skinning.prepare_export(bpy.context, {str(folder)!r}) を呼びバックアップを作成する。

## 実測テスト（必須）
from FacialForge import joint_skinning
# 対象骨のローカル軸を調べ、適切な非ゼロの回転を指定する。戻り値は頂点移動量で、解剖・スキニングの正否そのものではない。
print(joint_skinning.test_rotation(bpy.context, {str(folder)!r}, bone_name={manifest['bones'][0]!r}, rotation=[0.1,0,0], label={('up' if kind=='eyes' else 'open_025')!r}))
必要なテストID: {json.dumps(sorted(required_tests(kind)))}
各テストで回転方向と参照ポーズの対応を確認し、評価後の頂点の動きを測る。ヘルパーはテスト後に元ポーズ・Shape Key値へ戻す。
初期検査が正常なら変更なし。初期検査に問題があった場合のみ必要な修正後に全テストを行う。
最後に以下を実行して比較・検査結果を記録する。合格を捏造せず、未確認はnot_assessedにする。
joint_skinning.record_review({str(folder)!r}, checks={{test_id:'not_assessed' for test_id in {sorted(required_tests(kind))!r}}}, changed=False, existing_valid=True, notes='検査根拠・修正範囲・未確認項目を記入')
# 修正した場合はchanged=True, existing_valid=Falseとする。実際の検査結果に合わせてchecksを設定する。
巨大な全頂点配列や全ウェイト配列は返答へ展開せず、部位・範囲・要点を簡潔に報告する。

{anatomy_contract.prompt_section(manual_review=True)}
{chr(10).join(weights_core.prompt_section(profile) for profile in manifest['reference_profiles'])}
## 共通の追加指示
{manifest['additional_instructions']}
{blender_skills.section(manifest,'rigging')}
'''


def prepare_export(context,folder):
    from . import native_sculpt
    from .job_retention import BACKUP_OWNER
    path=Path(folder);manifest=json.loads((path/'request.json').read_text(encoding='utf-8'))
    if (path/'rig.json').exists():return json.loads((path/'rig.json').read_text(encoding='utf-8'))
    if context.scene.name!=manifest['source_scene']:raise ValueError('対象シーンが違います')
    manifest['before']=snapshot(context.scene)
    backup,mapping=native_sculpt.duplicate_scene(context,context.scene,'FF_Backup_Rig_'+manifest['kind']+'_'+path.name[-8:])
    backup[BACKUP_OWNER]=str(path.resolve())
    manifest.update(backup_scene=backup.name,backup_mapping=mapping,backup_snapshot=snapshot(backup))
    core.write_json(path/'rig.json',manifest)
    bpy.ops.wm.save_as_mainfile(filepath=str(path/'before-rig.blend'),copy=True,check_existing=False)
    return manifest


def export(context,store,kind):
    manifest=collect(context,store,kind);folder=store.root/'joint-skinning'/uuid4().hex;folder.mkdir(parents=True)
    mode=store.data['config']['executionMode']
    config=store.data['config'];model,effort=core.choose_model(config['modelMode'],'MODEL_EDIT',config['manualModel'],config['manualEffort'])
    manifest.update(requested_model=model,requested_effort=effort)
    manifest.update(job_folder=str(folder.resolve()),execution_route='codex_blender_mcp' if mode=='codex' else 'loopcut')
    manifest['attachment_views']=attachment_views(manifest,folder)
    core.write_json(folder/'request.json',manifest)
    (folder/'prompt.md').write_text(prompt(manifest),encoding='utf-8')
    return folder,manifest


def attachment_views(manifest,folder):
    """Five angle sheets keep all 40 eye references within Loopcut's six-image cap."""
    if manifest['kind']=='jaw':return manifest['reference_profile']['views']
    import numpy as np
    from . import tile_images
    result={};size=512
    for angle in weights_core.ANGLES:
        canvas=np.empty((2*size,4*size,4),dtype=np.float32);canvas[:]=tile_images.BACKGROUND
        for index,pose in enumerate(KINDS['eyes']['poses']):
            view=manifest['reference_profile']['views'][pose+'__'+angle]
            data=tile_images.pixels(view['image'],fit=size);height,width=data.shape[:2]
            x=(index%4)*size+(size-width)//2;y=(1-index//4)*size+(size-height)//2
            canvas[y:y+height,x:x+width]=data
        image=tile_images.write_png(Path(folder)/('eyes_'+angle+'_Up_Down_In_Out__Left_Right.png'),canvas)
        result[angle]=dict(image=image,image_sha256=weights_core.sha(image),enabled=True)
    return result


def start(context,p,store,kind):
    from . import native_loopcut
    folder,manifest=export(context,store,kind)
    manifest=prepare_export(context,folder);p.rig_job=str(folder)
    if store.data['config']['executionMode']=='codex':
        manifest['codex_nonce']=uuid4().hex
        context.scene[codex_sculpt.MARKER]=manifest['codex_nonce'];core.write_json(folder/'rig.json',manifest)
        return codex_sculpt.dispatch(p,folder,manifest)
    model,effort=core.choose_model(p.model_mode,'MODEL_EDIT',p.manual_model,p.manual_effort)
    images=[view['image'] for view in manifest['attachment_views'].values()]
    return native_loopcut.dispatch(context,p,folder,manifest['before'],prompt(manifest),model,effort,sculpt=manifest,images=images)


def resume(context,p,folder,route):
    from . import native_loopcut
    path=Path(folder);manifest=json.loads((path/'rig.json').read_text(encoding='utf-8'))
    checkpoint=json.loads((path/'run-state.json').read_text(encoding='utf-8'))
    if context.scene.name!=manifest['source_scene'] or checkpoint.get('phase')=='completed':raise ValueError('再開可能なジョイント処理ではありません')
    if digest(snapshot(context.scene))!=checkpoint.get('state_hash'):raise ValueError('中断後に骨・ウェイト・メッシュが変更されました。再開前に状態を確認してください')
    expected='codex' if manifest['execution_route']=='codex_blender_mcp' else 'loopcut'
    if route!=expected:raise ValueError('ジョイント処理の実行先が開始時と違います')
    for angle,view in manifest['reference_profile']['views'].items():
        if weights_core.sha(view['image'])!=view['image_sha256']:raise ValueError('再開用の参照画像が変更されています: '+angle)
    for angle,view in manifest['attachment_views'].items():
        if weights_core.sha(view['image'])!=view['image_sha256']:raise ValueError('再開用の一覧画像が変更されています: '+angle)
    if route=='codex':
        if context.scene.get(codex_sculpt.MARKER)!=manifest['codex_nonce']:raise ValueError('Blender接続先の識別情報が変わりました')
        return codex_sculpt.dispatch(p,path,manifest,True)
    from loopcut import conversations,state
    session=state.session() if state.session()['id']==checkpoint.get('session_id') else conversations.load(checkpoint['session_id'])
    if not session.get('codex_thread') and checkpoint.get('codex_thread'):session['codex_thread']=checkpoint['codex_thread']
    text=prompt(manifest,resuming=True)
    images=[v['image'] for v in manifest['attachment_views'].values()] if not session.get('codex_thread') else []
    return native_loopcut.dispatch(context,p,path,manifest['before'],text,checkpoint['model'],checkpoint['effort'],sculpt=manifest,images=images,resume_session=session)


def evaluated(scene,targets):
    graph=bpy.context.evaluated_depsgraph_get();result={}
    for name in targets:
        obj=scene.objects[name].evaluated_get(graph);mesh=obj.to_mesh()
        try:result[name]=[obj.matrix_world@v.co for v in mesh.vertices]
        finally:obj.to_mesh_clear()
    return result


def test_rotation(context,folder,bone_name,rotation,label):
    path=Path(folder);manifest=json.loads((path/'rig.json').read_text(encoding='utf-8'))
    if context.scene.name!=manifest['source_scene'] or bone_name not in manifest['bones'] or bone_name+':'+label not in required_tests(manifest['kind']):raise ValueError('ジョイントの検査対象が不正です')
    if len(rotation)!=3 or not all(isinstance(v,(int,float)) and math.isfinite(v) for v in rotation) or not any(abs(v)>1e-6 for v in rotation):raise ValueError('非ゼロの回転をラジアン3成分で指定してください')
    rigs=inventory(context.scene,[bone_name])[bone_name]
    if len(rigs)!=1:raise ValueError('検査する骨が一意に存在しません: '+bone_name)
    bone=context.scene.objects[rigs[0]].pose.bones[bone_name];old=bone.matrix_basis.copy();values=[]
    try:
        for name in manifest['deformation_targets']:
            keys=context.scene.objects[name].data.shape_keys
            if keys:
                for key in keys.key_blocks:
                    if key!=keys.reference_key:values.append((key,key.value));key.value=0
        context.view_layer.update();before=evaluated(context.scene,manifest['deformation_targets'])
        bone.matrix_basis=old@Euler(rotation,'XYZ').to_matrix().to_4x4();context.view_layer.update()
        after=evaluated(context.scene,manifest['deformation_targets']);changes={}
        for name,points in before.items():
            distances=[(a-b).length for a,b in zip(after[name],points)]
            changes[name]=dict(moved_vertices=sum(d>1e-7 for d in distances),max_displacement=max(distances,default=0))
    finally:
        bone.matrix_basis=old
        for key,value in values:key.value=value
        context.view_layer.update()
    result=dict(bone=bone_name,label=label,rotation=list(rotation),changes=changes,pose_restored=True)
    evidence=json.loads((path/'rig-tests.json').read_text(encoding='utf-8')) if (path/'rig-tests.json').exists() else {}
    evidence[bone_name+':'+label]=result;core.write_json(path/'rig-tests.json',evidence)
    return result


def record_review(folder,checks,changed,existing_valid,notes):
    if type(changed) is not bool or type(existing_valid) is not bool:raise ValueError('changed / existing_validは真偽値です')
    manifest=json.loads((Path(folder)/'rig.json').read_text(encoding='utf-8'))
    if set(checks)!=required_tests(manifest['kind']) or any(value not in ('pass','needs_review','not_assessed') for value in checks.values()):raise ValueError('全検査IDと結果を記録してください')
    result=dict(checks=checks,changed=changed,existing_valid=existing_valid,notes=str(notes)[:20000])
    core.write_json(Path(folder)/'rig-review.json',result);return result


def skinning_contract(scene,manifest):
    """Verify the common bone hierarchy and normalized root/face-bone skin weights."""
    names=[ROOT_BONE,*manifest['bones']];found=inventory(scene,names)
    rigs={values[0] for values in found.values() if len(values)==1}
    hierarchy=all(len(values)==1 for values in found.values()) and len(rigs)==1
    details={}
    if not hierarchy:return dict(hierarchy=False,weights=False,meshes=details)
    rig=scene.objects[next(iter(rigs))];root=rig.data.bones[ROOT_BONE]
    hierarchy=root.use_deform and all(rig.data.bones[name].parent==root and not rig.data.bones[name].use_connect and rig.data.bones[name].use_deform for name in manifest['bones'])
    valid=True
    for name in manifest['deformation_targets']:
        obj=scene.objects.get(name)
        if not obj or obj.type!='MESH':valid=False;details[name]=dict(error='missing mesh');continue
        modifiers=[m for m in obj.modifiers if m.type=='ARMATURE' and m.show_viewport]
        connected=len(modifiers)==1 and modifiers[0].object==rig and modifiers[0].use_vertex_groups and not modifiers[0].use_bone_envelopes
        groups={group.index:group.name for group in obj.vertex_groups}
        deform={bone.name for bone in rig.data.bones if bone.use_deform}
        invalid=0
        for vertex in obj.data.vertices:
            weights={groups[item.group]:item.weight for item in vertex.groups if groups[item.group] in deform}
            facial=sum(value for bone,value in weights.items() if bone in FACIAL_BONES)
            other=sum(value for bone,value in weights.items() if bone not in FACIAL_BONES)
            if not math.isfinite(facial+other) or abs(facial-1)>1e-4 or other>1e-4:invalid+=1
        root_group=ROOT_BONE in obj.vertex_groups
        details[name]=dict(connected=bool(connected),root_group=root_group,invalid_vertices=invalid,vertices=len(obj.data.vertices))
        valid=valid and connected and root_group and invalid==0
    return dict(hierarchy=bool(hierarchy),weights=bool(valid),meshes=details)


def finish(context,manifest,folder,completed,error=None,quota=False):
    path=Path(folder);scene=bpy.data.scenes[manifest['source_scene']];after=snapshot(scene);before=manifest['before']
    preserved=set(before['meshes'])==set(after['meshes'])
    for name,old in before['meshes'].items():
        new=after['meshes'].get(name,{})
        protected=('geometry','topology','matrix','shapes') if name in manifest['deformation_targets'] else tuple(old)
        preserved=preserved and all(old[k]==new.get(k) for k in protected)
        if name in manifest['deformation_targets']:
            preserved=preserved and [m for m in old['modifiers'] if m['type']!='ARMATURE']==[m for m in new.get('modifiers',[]) if m['type']!='ARMATURE']
            for bone in set(FACIAL_BONES)-{ROOT_BONE,*manifest['bones']}:
                if bone in old['groups']:preserved=preserved and old['groups'][bone]==new.get('groups',{}).get(bone)
    for name,old in before['rigs'].items():
        new=after['rigs'].get(name,{})
        preserved=preserved and old['matrix']==new.get('matrix')
        for bone,details in old['bones'].items():
            if bone==ROOT_BONE:
                preserved=preserved and {k:v for k,v in details.items() if k!='deform'}=={k:v for k,v in new.get('bones',{}).get(bone,{}).items() if k!='deform'}
            elif bone not in manifest['bones']:preserved=preserved and details==new.get('bones',{}).get(bone)
            preserved=preserved and old['poses'][bone]==new.get('poses',{}).get(bone)
    identity=[[1.0 if i==j else 0.0 for j in range(4)] for i in range(4)]
    for name,new in after['rigs'].items():
        old=before['rigs'].get(name,dict(bones={},poses={}))
        for bone in set(new['bones'])-set(old['bones']):
            preserved=preserved and bone in [ROOT_BONE,*manifest['bones']] and new['poses'][bone]==identity
    backup=bpy.data.scenes.get(manifest['backup_scene'])
    checks=dict(source_preserved=bool(preserved),backup_preserved=bool(backup and snapshot(backup)==manifest['backup_snapshot']),
        joints_exist=all(len(v)==1 for v in inventory(scene,manifest['bones']).values()),turn_completed=bool(completed))
    skin=skinning_contract(scene,manifest)
    checks.update(face_root_hierarchy=skin['hierarchy'],normalized_root_skinning=skin['weights'])
    review=json.loads((path/'rig-review.json').read_text(encoding='utf-8')) if (path/'rig-review.json').exists() else {}
    evidence=json.loads((path/'rig-tests.json').read_text(encoding='utf-8')) if (path/'rig-tests.json').exists() else {}
    checks['rotation_tests']=all(key in evidence and any(r['moved_vertices']>0 for r in evidence[key]['changes'].values()) for key in required_tests(manifest['kind']))
    checks['skinning_assessment']=set(review.get('checks',{}))==required_tests(manifest['kind']) and all(v=='pass' for v in review.get('checks',{}).values())
    changed=before!=after
    checks['change_policy']=bool(review) and review.get('changed')==changed and (not review.get('existing_valid') or not changed)
    status='unchanged' if all(checks.values()) and not changed else 'completed' if all(checks.values()) else 'interrupted' if not completed else 'needs_review'
    result=dict(operation=OPERATION,kind=manifest['kind'],status=status,checks=checks,skinning=skin,review=review,changed=changed,
        error=error,quota_exhausted=quota,backup_scene=manifest['backup_scene'],backup_file=str(path/'before-rig.blend'),
        notes='回転の頂点実測とAIの参照比較による検査。ユーザーによる最終確認は未実施。')
    if status in ('completed', 'unchanged'):
        result['retention'] = dict(status='pending_save', result_hash=result_hash(after, manifest))
    core.write_json(path/'result.json',result)
    core.write_json(path/'run-state.json',dict(phase='completed' if status in ('completed','unchanged') else 'interrupted',state_hash=digest(after),execution_route=manifest['execution_route']))
    bpy.ops.wm.save_as_mainfile(filepath=str(path/('rig-result.blend' if status in ('completed','unchanged') else 'rig-paused.blend')),copy=True,check_existing=False)
    return result
