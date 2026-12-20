"""Modelling symmetry policy and image-free source-shape instructions."""
import json
from . import shape_revisions


def pair(poses,pose):
    left=pose if pose.endswith('Left') else pose[:-5]+'Left' if pose.endswith('Right') else ''
    right=left[:-4]+'Right' if left else ''
    return (left,right) if left in poses and right in poses else None


def flags(data):
    """New flags belong to the receiving expression; migrate old directed pairs lazily."""
    config=data['config']
    if 'sculptMirrorPoses' in config:return dict(config['sculptMirrorPoses'])
    result={}
    for left in data['poses']:
        names=pair(data['poses'],left)
        if not left.endswith('Left') or not names:continue
        if config.get('sculptSymmetryPairs',{}).get(left,config.get('sculptSymmetry',False)):
            result[names[0] if config.get('sculptSymmetryDirection')=='RIGHT_TO_LEFT' else names[1]]=True
    return result


def source_for(data,pose):
    names=pair(data['poses'],pose)
    if not names or not flags(data).get(pose,False):return None
    return names[1] if pose==names[0] else names[0]


def target_for(data,pose):
    # Explicit receiving-side settings never launch work on another expression as a side effect.
    if 'sculptMirrorPoses' in data['config']:return None
    names=pair(data['poses'],pose)
    if not names:return None
    other=names[1] if pose==names[0] else names[0]
    return other if source_for(data,other)==pose else None


def order(data,poses,*,include_unselected=True,defer_cycles=False):
    selected=set(poses)
    result=[];visiting=set()
    def visit(pose):
        if pose in result:return
        if pose in visiting:
            if defer_cycles:return
            raise ValueError('両側にミラー指定があるため一括造形できません。片側ずつ「反対側の表情から造形する」を実行してください: '+pose)
        visiting.add(pose)
        source=source_for(data,pose)
        if source and (include_unselected or source in selected):visit(source)
        visiting.remove(pose)
        result.append(pose)
    for pose in poses:visit(pose)
    return result


def contract(scene,source,target,targets,preferred='',root=None):
    options=shape_revisions.inventory(scene,source,targets,root)
    chosen=shape_revisions.select_option(options,source,preferred)
    row=next((r for r in options if r['key']==chosen),None)
    if not targets or not row or row['missing'] or row['target_mismatch'] or row['status'] not in ('original','ready','applied'):
        raise ValueError(source+' の完了済みシェイプを全変形対象に用意してください')
    shapes={}
    for name in targets:
        obj=scene.objects[name];keys=obj.data.shape_keys;key=keys.key_blocks[chosen]
        if not keys.use_relative or key==keys.reference_key or key.relative_key!=keys.reference_key or key.vertex_group:
            raise ValueError('反転元はBasis基準で頂点グループ制限のない相対キーにしてください: '+name)
        shapes[name]=dict(key=chosen,vertices=len(key.data),coordinates_sha256=shape_revisions.coordinate_hash(key),basis_sha256=shape_revisions.coordinate_hash(keys.reference_key))
    return dict(source_pose=source,target_pose=target,source_key=chosen,objects=list(targets),shapes=shapes)


def validate(scene,info):
    fresh=contract(scene,info['source_pose'],info['target_pose'],info['objects'],info['source_key'])
    if fresh!=info:raise ValueError('左右反転の元シェイプまたはBasisが変更されました。設定を確認してください')


def profile(info):
    return dict(schema_version=1,pose_id=info['target_pose'],review_state='source_shape',views={},modeling_symmetry=info)


def prompt(info,scene,targets,key=None,route='LOOPCUT',transfer=None,job_folder=None,output_root=None,blend_file=None):
    import json
    call=("job=symmetry_transfer.prepare_external(bpy.context, "+repr(info)+", expected_scene="+repr(scene)+
          (", source_key='今回完成した実際のキー名'" if info.get('resolve_after_source_completed') else '')+
          (", expected_root="+repr(output_root)+", expected_blend="+repr(blend_file) if output_root else '')+")")
    return ("# Facial Forge — 固定Python反転（生成AIによる造形・修正なし）\n実行先: "+route+
        "\n反転元キー: "+info['source_key']+"\n対象: "+json.dumps(targets,ensure_ascii=False)+
        "\n頂点対応と三角形補間はFacial Forgeだけで実行する。AIで反転・平滑化・補正せず、未対応は報告する。\n"+
        ("Python転写は完了済み。再転写・追加のAI修正は不要。\n" if transfer else
         "以下は固定処理の呼び出し例。接続先を確認し、指定シーンだけで実行する。\nimport bpy\nfrom FacialForge import symmetry_transfer\n"+
         call+"\nprint(symmetry_transfer.finish_external(job['folder']))\n"))
