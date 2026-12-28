"""Fresh Astra session for visual defect review, on the existing expression key."""
from contextlib import contextmanager
import copy
import json
from pathlib import Path
import shutil
from uuid import uuid4

import bpy
from . import core, weights_core, tile_images, native_sculpt, native_loopcut, codex_sculpt, reference_view, shape_revisions, blender_skills

MAX_ROUNDS=3


def freeze(p,profile,folder):
    """Bind images at sculpt start so later project/image changes cannot change intent."""
    path=Path(folder)/'quality-inputs';path.mkdir(exist_ok=True)
    result=dict(neutral={},front=None,intent=dict(pose=profile['pose_id'],expression_memo=profile.get('expression_memo',''),angle_notes={a:v.get('memo','') for a,v in profile.get('views',{}).items()}))
    for angle in weights_core.ANGLES:
        try:
            source=Path(core.target_image_path(bpy.path.abspath(p.target_neutral_dir),angle));target=path/('neutral_'+angle+source.suffix)
            shutil.copyfile(source,target);result['neutral'][angle]=dict(image=str(target.resolve()),image_sha256=weights_core.sha(target))
        except (OSError,ValueError):pass
    front=profile.get('views',{}).get('front')
    if front and Path(front['image']).is_file():
        source=Path(front['image']);target=path/('expression_front'+source.suffix);shutil.copyfile(source,target)
        result['front']=dict(image=str(target.resolve()),image_sha256=weights_core.sha(target))
    return result


def bind_store(folder,store,pose):
    path=Path(folder);manifest=json.loads((path/'sculpt.json').read_text(encoding='utf-8'))
    sources=manifest.get('quality_sources',{})
    mirror=manifest['reference_profile'].get('modeling_symmetry')
    revision_source=manifest['reference_profile'].get('revision_mirror_source')
    source_pose=mirror['source_pose'] if mirror else revision_source or pose
    profile=store.profile(source_pose)
    sources['intent']=dict(pose=pose,source_pose=source_pose,mirrored=bool(mirror or revision_source),expression_memo=profile.get('memo',''),
                           angle_notes={a:row.get('memo','') for a,row in profile['views'].items()},revision_prompt=(manifest.get('revision') or {}).get('prompt',''))
    front=store.selected(pose,'front') or store.selected(source_pose,'front')
    if front and Path(front['image']).is_file():
        target=path/'quality-inputs'/('expression-intent-'+uuid4().hex[:8]+'.png')
        # A missing mirrored-side reference uses a deterministic mirror of source front for intent only.
        if (mirror or revision_source) and not store.selected(pose,'front'):
            # Decode/re-encode through Blender so ordinary capture PNG metadata is supported too.
            tile_images.write_png(target,tile_images.pixels(front['image'])[:,::-1,:])
        else:shutil.copyfile(front['image'],target)
        sources['front']=dict(image=str(target.resolve()),image_sha256=weights_core.sha(target))
    manifest['quality_sources']=sources;core.write_json(path/'sculpt.json',manifest)


@contextmanager
def isolated(context,manifest):
    saved=[]
    try:
        for name in set(manifest['source_state']['capture_targets']+manifest['deformation_targets']):
            obj=context.scene.objects.get(name);keys=obj.data.shape_keys if obj and obj.type=='MESH' else None
            if keys:
                for key in keys.key_blocks:
                    if key!=keys.reference_key:saved.append((key,key.value,key.mute));key.value=0;key.mute=True
        for name in manifest['deformation_targets']:
            key=context.scene.objects[name].data.shape_keys.key_blocks[manifest['shape_key']];key.mute=False;key.value=1
        context.view_layer.update();yield
    finally:
        for key,value,mute in saved:key.mute=mute;key.value=value
        context.view_layer.update()


def capture_angle(context,folder,manifest,angle,route):
    if route=='loopcut':return reference_view.capture_reference(str(folder),angle,value=1.)['image_path']
    return reference_view.capture_blender(str(folder),angle,value=1.)['image_path']


@contextmanager
def averaged_normal_preview(context, manifest):
    """Recompute averaged shading normals for capture without moving vertices."""
    face_flags = {}
    modifiers = []
    try:
        for name in set(manifest['source_state']['capture_targets']) & set(manifest['deformation_targets']):
            obj = context.scene.objects[name]
            mesh = obj.data
            if mesh not in face_flags:
                flags = [False] * len(mesh.polygons)
                mesh.polygons.foreach_get('use_smooth', flags)
                face_flags[mesh] = flags
                mesh.polygons.foreach_set('use_smooth', [True] * len(flags))
                mesh.update()
            modifier = obj.modifiers.new(name='FacialForge normal comparison', type='WEIGHTED_NORMAL')
            modifiers.append((obj, modifier))
            modifier.mode = 'FACE_AREA_WITH_ANGLE'
            modifier.keep_sharp = False
        context.view_layer.update()
        yield
    finally:
        failures = []
        for obj, modifier in reversed(modifiers):
            try:
                obj.modifiers.remove(modifier)
            except (RuntimeError, ReferenceError, ValueError) as exc:
                failures.append(exc)
        for mesh, flags in face_flags.items():
            try:
                mesh.polygons.foreach_set('use_smooth', flags)
                mesh.update()
            except (RuntimeError, ReferenceError, ValueError) as exc:
                failures.append(exc)
        context.view_layer.update()
        if failures:
            raise RuntimeError('確認撮影で元のシェーディングを復元できませんでした') from failures[0]


def images(context,folder,manifest,route):
    path=Path(folder);sources=manifest['quality_sources']
    assets=path/'images'/uuid4().hex;assets.mkdir(parents=True)
    if set(sources.get('neutral',{}))!=set(weights_core.ANGLES) or not sources.get('front'):
        raise ValueError('確認担当へ渡すNeutralの5方向または表情意図の正面画像が不足しています')
    for row in [*sources['neutral'].values(),sources['front']]:
        if weights_core.sha(row['image'])!=row['image_sha256']:raise ValueError('確認用の固定画像が変更されています')
    before=native_sculpt.source_guard(context,manifest['ignored_new_keys']);paths={}
    averaged_paths = {}
    with isolated(context,manifest):
        for angle in weights_core.ANGLES:
            source=capture_angle(context,path,manifest,angle,route);target=assets/('capture_'+angle+'.png');shutil.copyfile(source,target);paths[angle]=str(target)
        if manifest.get('review_averaged_normals'):
            with averaged_normal_preview(context, manifest):
                for angle in weights_core.ANGLES:
                    averaged_paths[angle] = capture_angle(context, path, manifest, angle, route)
    if not native_sculpt.same_guard(before,native_sculpt.source_guard(context,manifest['ignored_new_keys'])):raise ValueError('確認撮影で元の状態が変化しました。確認担当は開始していません')
    captures=tile_images.pack(paths,assets/'completed-five.png',size=600)
    neutral=tile_images.pack({a:r['image'] for a,r in sources['neutral'].items()},assets/'neutral-five.png',size=600)
    front=assets/'expression-intent.png';shutil.copyfile(sources['front']['image'],front)
    manifest['attachment_views']={name:dict(image=str(Path(image).resolve()),image_sha256=weights_core.sha(image),enabled=True) for name,image in [('completed-five',captures),('neutral-five',neutral),('expression-intent',str(front))]}
    if averaged_paths:
        averaged = tile_images.pack(averaged_paths, assets/'averaged-normals.png', size=600)
        manifest['attachment_views']['averaged-normals'] = dict(
            image=str(Path(averaged).resolve()), image_sha256=weights_core.sha(averaged), enabled=True)
        manifest['review_visible_steps'] = True
    capture_record=dict(angles={a:dict(image=image,sha256=weights_core.sha(image)) for a,image in paths.items()},geometry_hashes=native_sculpt.geometry(manifest,context.scene)[1],route=route)
    core.write_json(path/'quality-captures.json',capture_record)
    manifest['quality_capture_hashes']=capture_record['geometry_hashes']
    core.write_json(path/'sculpt.json',manifest)


def prepare(context,p,parent_folder):
    parent=Path(parent_folder);original=json.loads((parent/'sculpt.json').read_text(encoding='utf-8'))
    root=Path(original.get('production_job',str(parent.resolve())))
    round_=int(original.get('quality_round',0))+1
    if round_>MAX_ROUNDS:raise ValueError('自動確認の上限に達しました。未解決箇所を確認してください')
    model, effort = original.get('requested_model'), original.get('requested_effort')
    for filename in ('run-state.json', 'request.json'):
        if (parent/filename).is_file():
            settings = json.loads((parent/filename).read_text(encoding='utf-8'))
            if settings.get('model') and settings.get('effort'):
                model, effort = settings['model'], settings['effort']
                break
    if not model or not effort:
        raise ValueError('造形ジョブの実行モデル・推論強度の記録が見つかりません')
    path=root/'quality-reviews'/('round_'+str(round_)+'_'+uuid4().hex[:8]);path.mkdir(parents=True)
    manifest=copy.deepcopy(original)
    manifest.update(quality_review=True,quality_round=round_,production_job=str(root.resolve()),quality_parent=str(parent.resolve()),quality_read_only=round_==MAX_ROUNDS,
                    title=original['reference_profile']['pose_id']+' / 造形後の独立確認',requested_model=model,requested_effort=effort,quality_folder=str(path.resolve()))
    manifest.pop('attachment_views',None)
    manifest.pop('review_visible_steps',None)
    manifest.pop('skill_diagnostics',None)
    manifest['initial_key_hashes']=native_sculpt.geometry(manifest,context.scene)[1]
    manifest['quality_guard']=protected_state(context,manifest)
    manifest['quality_previous_findings']=''
    if original.get('execution_route') == 'codex_blender_mcp' and not original.get('symmetry_transfer'):
        # Re-evaluate the actual key after cleanup or a previous review's corrections.
        from .modeling_tools import MeshData
        revision = original.get('revision') or {}
        reports = manifest['quality_contacts'] = {}
        for name in original['deformation_targets']:
            try:
                mesh = MeshData(context.scene.objects[name], original['shape_key'], revision.get('source_key'))
                reports[name] = mesh.contacts(edit=revision.get('mode') == 'edit')
            except (ValueError, RuntimeError, OverflowError, MemoryError, KeyError) as exc:
                reports[name] = dict(unavailable=type(exc).__name__)
    if original.get('quality_review'):
        try:
            receipt=json.loads((parent/'quality-review.json').read_text(encoding='utf-8'))
            manifest['quality_previous_findings']=receipt.get('notes','')
            if receipt.get('visible_steps'):
                manifest['quality_previous_findings'] += '\n前回の通常表示で目立った段差を再確認する。\n' + '\n'.join(receipt['visible_steps'])
            if original.get('execution_route')=='codex_blender_mcp':
                manifest['previous_changes']=receipt.get('changes',{})
        except (OSError,ValueError):pass
    core.write_json(path/'sculpt.json',manifest)
    if not manifest['reference_profile'].get('modeling_symmetry'):
        manifest['skill_diagnostics']=blender_skills.inspect_deformation(path)
        core.write_json(path/'skill-diagnostics.json',manifest['skill_diagnostics']);core.write_json(path/'sculpt.json',manifest)
    p.native_sculpt_job=str(path)
    return path,manifest


def dispatch(context,p,folder,manifest,route):
    path=Path(folder)
    model, effort = manifest['requested_model'], manifest['requested_effort']
    if not manifest.get('attachment_views'):images(context,path,manifest,route)
    core.write_json(path/'request.json',dict(operation='independent_quality_review',pose_id=manifest['reference_profile']['pose_id'],model=model,effort=effort,production_job=manifest['production_job'],round=manifest['quality_round']))
    text=prompt(manifest);(path/'prompt.md').write_text(text,encoding='utf-8')
    if route=='codex':return codex_sculpt.dispatch(p,path,manifest)
    # No resume_session: this is a new Loopcut/Astra conversation, never the sculpt conversation.
    return native_loopcut.dispatch(context,p,path,manifest['source_state'],text,model,effort,sculpt=manifest,images=[r['image'] for r in manifest['attachment_views'].values()])


def inputs_valid(manifest):
    try:
        sources=manifest['quality_sources']
        return set(sources['neutral'])==set(weights_core.ANGLES) and all(weights_core.sha(row['image'])==row['image_sha256'] for row in [*sources['neutral'].values(),sources['front']])
    except (OSError,KeyError,TypeError):return False


def _review_tools(manifest, folder):
    if manifest.get('execution_route') != 'codex_blender_mcp':
        return ''
    if manifest.get('quality_round',1)>1:
        focus='再確認。5方向全体を見て前回の指摘と修正による新たな破綻を重点確認。解消済みの解析は反復しない。修正範囲（ローカル）: '+json.dumps(manifest.get('previous_changes',{}),ensure_ascii=False)
    else:
        focus='初回確認。まず5方向を見て、見える問題と具体的な疑いに調査を絞る。'
    write = ('最終確認は読み取り専用。' if manifest.get('quality_read_only') else
             '修正時は直接代入せず ff.write_review(folder, 全頂点の修正後座標, affected=変更許可頂点ID) で対象ごとに一度だけ反映。保護・読み戻し・基本検査を行う。修正後は再撮影に渡す。')
    return f'''{focus}
from {__package__} import modeling_tools as ff
folder={folder!r}
s=ff.scratch(folder)
m=ff.mesh_data(folder)
各呼出で同じsに解析配列や関数を保存・再利用。補助はtarget=メッシュ名。m.basis/current/edges/triangles/triangle_faces、m.components(weld=True)、ff.inspect_target(folder,weld=True,limit=3)を利用。座標更新時はmを再取得。
交差集計は提供済み。全体の再解析や数合わせは不要。局所修正案は m.check(positions=候補配列) で確認。明確な問題が解消したら微調整を続けない。頂点一覧や配列の出力は避け、集計と少数の例だけを返す。{write}
'''


def prompt(manifest):
    pose=manifest['reference_profile']['pose_id'];folder=manifest['quality_folder'] if 'quality_folder' in manifest else ''
    contacts = ''
    if manifest.get('execution_route') == 'codex_blender_mcp' and manifest.get('quality_contacts'):
        contacts = 'メッシュ内の新規交差候補（50%/100%、betweenは別部品間、groupsは部品ペア別ピーク。個別修正はaddedの増分を重点確認）。接触を含むので件数だけで修正・不合格にしない。5方向で実際の貫通を確認する。' + json.dumps(manifest['quality_contacts'],ensure_ascii=False) + '\n'
    repair_criteria = ('修正対象は局所的な凹凸・折れ・急な引きつれ、不自然な厚みや潰れ、'
                       '歯・唇・眼球・補助メッシュの意図しない貫通、無関係な部位の変形に限定する。')
    visible_steps_argument = ''
    if 'averaged-normals' in (manifest.get('attachment_views') or {}):
        confirmed_defects = ('明確な貫通、断面や輪郭で確認できる折れ・潰れ、保持領域の変形は'
                             + ('未解決なら記録する。' if manifest.get('quality_read_only') else '局所修正する。'))
        repair_criteria = (
            '画像4 averaged-normals は、頂点位置を保ったまま面の法線を一時的に面積と角度で重み付けして平均化した5方向。'
            '並びは画像1と同じ。通常表示に復元済み。陰影の確認に使い、完成形は画像1で判定する。\n'
            + confirmed_defects +
            '陰影だけが気になる箇所は画像1と4の同じ方向で比較する。'
            '通常表示でも軽微な陰影は記録に留める。'
            '通常表示で目立つ段差・帯状の凹凸は、平均化で薄れても未解決なら要確認（needs_review）にする。'
            '形状破綻の根拠に乏しい場合は座標を変更せず、部位と見える方向を報告する。'
            '陰影が残ることだけで形状破綻と判定しない。\n'
            '再確認では前回の修正と新たな破綻を確認する。軽微な陰影のための再修正は行わない。'
        )
        if manifest.get('review_visible_steps'):
            repair_criteria += ('\n通常表示に残る目立つ段差は、平均化の結果にかかわらずvisible_stepsへ'
                                '「部位・方向・程度」を文字列で記録する。該当なしは空リスト。')
            visible_steps_argument = ',visible_steps=[]'
    return f'''Facial Forge — 独立した造形後確認担当。別担当が作成した表情 {pose} を点検する。
造形担当の会話は引き継がない。作業シーン: {manifest['source_scene']}。編集できるのは {manifest['deformation_targets']} の既存キー {manifest['shape_key']} の座標だけ。
画像1 completed-five: 造形後の5方向。画像2 neutral-five: キャラクター自身のNeutral。どちらも上段左からfront / left_45 / right_45、下段左からleft_90 / right_90 / 空欄。
画像3 expression-intent: 正面の表情リファレンス。これは表情の意図を理解する補足資料であり、輪郭や位置を合わせ直すための正解画像ではない。
生成リファレンスの他アングルは開かない。ウエイトや画像差分で再フィットせず、追加指示も表情意図・保持条件の理解に使い、造形要求を再実行しない。
5方向すべてを実際に観察し、必要なら画像の領域を拡大して確認する。画像を見ずに確認済みと記録しない。
画像が欠けている・顔が写っていない・不鮮明で判断できない場合はnot_assessedとし、推測で修正しない。
現在の開口量・口角位置・表情の強さ・キャラクター性を維持する。Neutralを形状の目標にせず、意図的な表情変形を戻さない。
誇張・元からある非対称を欠陥と決めつけず、意図と破綻の区別がつかない箇所は修正せず報告する。
{repair_criteria}
撮影対象外の補助メッシュも変形対象にあれば幾何情報で確認する。表情全体を再造形したり、リファレンスへの再フィットをしない。
問題がなければ無変更で終了する。{'今回は最終再確認。座標を変更せず未解決箇所だけ報告する。' if manifest.get('quality_read_only') else '必要箇所だけ同じキーで最小限修正する。別の修正版キーは作らない。'}
Basis、元メッシュ、他のシェイプ、骨・ウェイト・モディファイア・材質・変換は保持。キー値は終了時0、他の値は元に戻す。
Loopcutでは標準run_python、CODEXでは専用の検証済みBlenderMCPツールだけを使う。レンダー・追加の画像生成・API・インストール・ファイル上書きは禁止。
修正した場合はToolが5方向を再撮影して再確認担当へ渡す。古い画像だけで修正後の見た目を合格にしない。最大{MAX_ROUNDS}回で未解決はneeds_reviewとして止める。
最後に次の関数で確認結果を必ず記録する。5方向を実際に確認し問題が解消した場合だけstatus='passed'へ変更する。未確認はnot_assessed、判断不能や未解決はneeds_review。
from FacialForge import quality_review
quality_review.record_review({folder!r},status='not_assessed',observed_angles=[],notes='観察結果・維持した表情・修正箇所・未解決箇所を簡潔に記入'{visible_steps_argument})
ユーザーによる本ジョブは自動承認済み。逐次承認は求めない。
表情の意図・ユーザーの指示（左右反転の場合はsource_pose側の指示を左右反転して解釈し、Neutral維持領域も取り違えない）:
{json.dumps(manifest['quality_sources'].get('intent',{}),ensure_ascii=False)}
共通の追加指示:
{manifest.get('additional_instructions','')}
前回確認の指摘:
{manifest.get('quality_previous_findings','')}
{_review_tools(manifest,folder)}{contacts}{blender_skills.expression_section(manifest,'review')}
{'Basisと比べた読み取り専用の幾何診断（自動不合格や自動修復の指示ではない）:'+json.dumps(manifest['skill_diagnostics'],ensure_ascii=False) if manifest.get('skill_diagnostics') else ''}
'''


def record_review(folder,status,observed_angles,notes, *, visible_steps=None):
    path=Path(folder);manifest=json.loads((path/'sculpt.json').read_text(encoding='utf-8'))
    if not manifest.get('quality_review') or bpy.context.scene.name!=manifest['source_scene']:raise ValueError('独立確認の対象が違います')
    if status not in ('passed','needs_review','not_assessed') or not isinstance(notes,str) or not notes.strip():raise ValueError('確認結果と根拠を記入してください')
    if not isinstance(observed_angles,list) or any(a not in weights_core.ANGLES for a in observed_angles):raise ValueError('確認したアングルが不正です')
    if manifest.get('review_visible_steps') and status != 'not_assessed' and visible_steps is None:
        raise ValueError('通常表示で目立つ段差をvisible_stepsに記録してください。該当なしは空リストです')
    if visible_steps is not None and (not isinstance(visible_steps, list) or
                                     any(not isinstance(step, str) or not step.strip() for step in visible_steps)):
        raise ValueError('visible_stepsは部位と方向を記した文字列のリストです')
    hashes=native_sculpt.geometry(manifest,bpy.context.scene)[1]
    changed=hashes!=manifest['quality_capture_hashes']
    if status=='passed' and set(observed_angles)!=set(weights_core.ANGLES):status='not_assessed'
    if status=='passed' and visible_steps:status='needs_review'
    if changed and manifest.get('quality_read_only'):status='needs_review'
    elif changed:status='recapture_required'
    report=dict(status=status,observed_angles=observed_angles,notes=notes,geometry_hashes=hashes,changed=changed)
    if visible_steps is not None:
        report['visible_steps'] = visible_steps
    job=codex_sculpt._job
    if changed and job and path.resolve()==job['folder'].resolve() and job.get('review_changes'):
        report['changes']=job['review_changes']
    core.write_json(path/'quality-review.json',report);return report


def passed(folder,manifest):
    try:
        report=json.loads((Path(folder)/'quality-review.json').read_text(encoding='utf-8'))
        return report['status']=='passed' and bool(report.get('notes','').strip()) and set(report['observed_angles'])==set(weights_core.ANGLES) and report['geometry_hashes']==native_sculpt.geometry(manifest,bpy.data.scenes[manifest['source_scene']])[1] and report['geometry_hashes']==manifest['quality_capture_hashes']
    except (OSError,ValueError,KeyError):return False


def protected_state(context,manifest):
    from . import joint_skinning, normal_finish
    state=joint_skinning.snapshot(context.scene)
    for name in manifest['deformation_targets']:
        # Only coordinates of this key may change. Other key settings and every other key are protected.
        state['meshes'][name]['shapes'][manifest['shape_key']].pop('hash',None)
        mesh_state = state['meshes'][name]
        mesh_state['modifiers'] = normal_finish.ignore_modifier(
            context.scene.objects[name], (manifest['shape_key'],), mesh_state['modifiers'])
    state['materials']={o.name:[slot.material.name if slot.material else None for slot in o.material_slots] for o in context.scene.objects if o.type=='MESH'}
    state['candidate_settings']={}
    for name in manifest['deformation_targets']:
        key=context.scene.objects[name].data.shape_keys.key_blocks[manifest['shape_key']]
        state['candidate_settings'][name]=dict(slider_min=key.slider_min,slider_max=key.slider_max,interpolation=key.interpolation)
    return state


def protected_ok(context,manifest):
    try:return context.scene.name==manifest['source_scene'] and protected_state(context,manifest)==manifest['quality_guard']
    except (KeyError,AttributeError,ValueError):return False
