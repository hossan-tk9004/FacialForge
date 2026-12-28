"""Live Shape Keys with independent scene backup; no render comparison pipeline."""
import hashlib
import json
import math
from pathlib import Path
import struct

import bpy
from . import anatomy_contract, capture, core, model_handoff, native_loopcut, sculpt_ui, weights_core, shape_revisions, model_symmetry, blender_skills, normal_finish
from .job_retention import BACKUP_OWNER

REVIEW_ITEMS = ('jaw_motion', 'teeth_follow', 'lip_thickness', 'cheek_continuity',
                'penetration', 'neutral_regions', 'auxiliary_meshes', 'intermediate_strengths')


def source_guard(context, ignored=None):
    ignored = ignored or {}
    records = capture.source_record(context, sorted((o for o in context.scene.objects if o.type == 'MESH'), key=lambda o:o.name))
    for row in records['objects']:
        obj = context.scene.objects[row['name']]
        skip = set(ignored.get(obj.name, []))
        row.pop('data', None)  # A linked mesh may legitimately be made single-user.
        row['modifiers'] = normal_finish.ignore_modifier(obj, skip, row['modifiers'])
        row['shape_keys'] = {k:v for k,v in row['shape_keys'].items() if k not in skip}
        if row['reference_key'] in skip:
            row['reference_key'] = None
        keys = {}
        if obj.data.shape_keys:
            for key in obj.data.shape_keys.key_blocks:
                if key.name in skip:
                    continue
                h = hashlib.sha256()
                for point in key.data:
                    h.update(struct.pack('<3f', *point.co))
                keys[key.name] = {'sha256':h.hexdigest(), 'value':key.value, 'mute':key.mute,
                                 'relative_key':key.relative_key.name, 'vertex_group':key.vertex_group,
                                 'slider_min':key.slider_min, 'slider_max':key.slider_max,
                                 'interpolation':key.interpolation}
        row['key_details'] = keys
        row['edges_sha256'] = hashlib.sha256(b''.join(struct.pack('<2I', *e.vertices) for e in obj.data.edges)).hexdigest()
    return records


def same_guard(left,right):
    # Saving a paused .blend under a new filename is allowed; mesh/scene state must still match.
    return all(left.get(k)==right.get(k) for k in ('scene','frame','objects'))


def restore_key_display(scene, manifest):
    """Undo temporary inspection values/mutes, without touching any coordinates."""
    for row in manifest['source_guard']['objects']:
        obj=scene.objects.get(row['name'])
        keys=obj.data.shape_keys if obj and obj.type=='MESH' else None
        if not keys:continue
        for name,detail in row.get('key_details',{}).items():
            key=keys.key_blocks.get(name)
            if key is not None:
                key.value=detail['value'];key.mute=detail['mute']
    scene.view_layers[0].update()


def preflight(context, p):
    try:
        from loopcut import state
        native_busy=state.session()['busy']
    except ImportError:
        native_busy=False
    if native_loopcut.active() or native_busy or p.running:
        raise ValueError('LoopcutとFacial Forgeの処理完了を待ってください')
    if not getattr(p,'sculpt_mirror','') and not Path(bpy.path.abspath(p.codex_binary or core.locate_codex())).is_file():
        raise ValueError('Codex実行ファイルを指定してください')
    mirror=json.loads(getattr(p,'sculpt_mirror','') or 'null')
    revision_profile=json.loads(getattr(p,'sculpt_revision_profile','') or 'null')
    if mirror or revision_profile:
        if mirror:
            model_symmetry.validate(context.scene,mirror)
            profile=model_symmetry.profile(mirror)
        else:
            profile=revision_profile
            chosen=profile['shape_revision']['source_key']
            if not any(row['key']==chosen and p.deform_primary in row['objects'] for row in shape_revisions.inventory(context.scene,profile['pose_id'],model_handoff.names(p.deform_objects))):
                raise ValueError('修正元シェイプが見つかりません。一覧を再取得してください')
        current,warnings=model_handoff.check(context,p)
        if p.deform_primary not in current['deformation_targets'] or p.deform_primary in current['missing_objects']:
            raise ValueError('主変形メッシュを正しく指定してください')
        if current['objects_not_in_object_mode']:raise ValueError('対象をオブジェクトモードにしてください')
        reference_capture=json.loads(Path(bpy.path.abspath(p.capture_last_report)).read_text(encoding='utf-8'))
    else:
        profile, current, warnings, reference_capture = sculpt_ui.preflight(context, p)
    if current['missing_objects']:
        warnings.append('不足対象は今回変形できません: ' + ', '.join(current['missing_objects']))
    framing = reference_capture['framing']
    if framing.get('framing_mode') == 'selected_meshes_union':
        if p.deform_primary not in framing['bounds_objects']:
            raise ValueError('主変形メッシュを参照画像の撮影対象から指定してください')
    elif p.deform_primary != framing.get('primary'):
        raise ValueError('主変形メッシュと参照画像の撮影基準を確認してください')
    for name in current['deformation_targets']:
        obj = context.scene.objects.get(name)
        if obj and obj.data.shape_keys and not obj.data.shape_keys.use_relative:
            raise ValueError('絶対シェイプキーの対象は今回未対応です: ' + name)
    return profile, current, list(dict.fromkeys(warnings)), reference_capture


def warning_token(current, warnings):
    return hashlib.sha256(json.dumps([current, warnings], sort_keys=True).encode()).hexdigest()


def duplicate_scene(context, source, name):
    """Blender FULL_COPY remaps parenting/rig references; tags identify copied objects."""
    tag = '_ff_backup_' + hashlib.sha256(name.encode()).hexdigest()[:16]
    originals = list(source.objects)
    if any(tag in obj for obj in originals):
        raise RuntimeError('バックアップ用識別子が衝突しました')
    copied = None
    try:
        for obj in originals:
            obj[tag] = obj.name
        context.window.scene = source
        bpy.ops.scene.new(type='FULL_COPY')
        copied = context.window.scene
        copied.name = name
        mapping = {obj[tag]:obj.name for obj in copied.objects if tag in obj}
        if set(mapping) != {o.name for o in originals}:
            raise RuntimeError('バックアップの対象対応が不完全です')
        for original in originals:
            clone = copied.objects[mapping[original.name]]
            if original.type in ('MESH', 'ARMATURE') and clone.data is original.data:
                raise RuntimeError('バックアップが元データを共有しています: ' + original.name)
        return copied, mapping
    finally:
        for obj in originals + (list(copied.objects) if copied else []):
            if tag in obj:
                del obj[tag]
        context.window.scene = source


def prepare(context, p, acknowledged='', revision=None):
    profile, current, warnings, reference_capture = preflight(context, p)
    if warnings and acknowledged != warning_token(current, warnings):
        raise ValueError('Neutral・対象の差分を確認してください: ' + ' / '.join(warnings))
    pose = profile['pose_id']
    if pose=='mouthClose':raise ValueError('mouthCloseはFacial Forgeの差分計算から作成してください。AI造形は実行しません')
    if revision:
        revision=shape_revisions.request(context,p,pose,revision['mode'],revision['source_key'],revision['prompt'])
    source = context.scene
    if profile.get('modeling_symmetry'):
        from . import symmetry_transfer
        symmetry_transfer.correspondence(source,profile['modeling_symmetry'],bpy.path.abspath(p.output_root),reference_capture['framing'],p.deform_primary)
    guard = source_guard(context)
    folder = model_handoff.output_folder(p, 'native-sculpt')
    backup, backup_mapping = duplicate_scene(context, source, 'FF_Backup_'+pose+'_' + folder.name[-8:])
    backup[BACKUP_OWNER] = str(folder.resolve())
    backup[BACKUP_OWNER] = str(folder.resolve())
    with context.temp_override(scene=backup, view_layer=backup.view_layers[0]):
        backup_guard = source_guard(context)
    bpy.ops.wm.save_as_mainfile(filepath=str(folder/'input.blend'), copy=True, check_existing=False)
    if source_guard(context) != guard:
        raise RuntimeError('バックアップ作成中に元シーンが変化しました')
    deform = [n for n in current['deformation_targets'] if source.objects.get(n)]
    key_name = pose
    if revision or any(source.objects[n].data.shape_keys and key_name in source.objects[n].data.shape_keys.key_blocks for n in deform):
        key_name = pose+'_FF_' + folder.name[-8:]
    mapping = {n:n for n in sorted(set(current['capture_targets'] + deform)) if source.objects.get(n)}
    ignored = {}
    manifest = {'schema_version':3, 'operation':'live_expression_sculpt', 'pose_id':pose, 'source_scene':source.name,
                'working_scene':source.name, 'backup_scene':backup.name, 'backup_mapping':backup_mapping,
                'backup_guard':backup_guard, 'source_guard':guard, 'source_state':current,
                'mapping':mapping, 'deformation_targets':deform, 'shape_key':key_name,
                'revision':revision, 'ignored_new_keys':ignored, 'reference_profile':profile, 'framing':reference_capture['framing'],
                'warnings_acknowledged':warnings, 'additional_instructions':model_handoff.additional_instructions(p),
                'anatomy':anatomy_contract.contract(pose=pose, image_free=bool(profile.get('shape_revision'))),
                'mcp_used':False,
                'render_comparisons':False, 'execution_auto_approval':True,
                'geometry_mode':'Original scene and topology; independent FULL_COPY backup. Existing rig/modifiers/keys retained.'}
    from . import quality_review
    manifest['blender_skills']=blender_skills.snapshot(
        getattr(p,'use_blender_skill',True) and not profile.get('modeling_symmetry'),
        expression=True, pose=None if profile.get('shape_revision') else pose)
    manifest['quality_sources']=quality_review.freeze(p,profile,folder) if not profile.get('modeling_symmetry') else {}
    core.write_json(folder/'blender-skills.json',manifest['blender_skills'])
    # Write recovery information before adding any keys.
    core.write_json(folder/'sculpt.json', manifest)
    p.native_sculpt_job = str(folder)
    source['facial_forge_last_job'] = str(folder)
    for name in deform:
        obj = source.objects[name]
        if obj.data.users > 1:
            previous_keys = obj.data.shape_keys
            obj.data = obj.data.copy()
            normal_finish.rebind_copied_mesh(obj, previous_keys)
        ignored[name] = [key_name]
        if obj.data.shape_keys is None:
            obj.shape_key_add(name='Basis', from_mix=False)
            ignored[name].append('Basis')
        key = obj.shape_key_add(name=key_name, from_mix=False)
        key.value = 0
        if revision:shape_revisions.initialize(obj,key,revision)
    source.view_layers[0].update()
    if profile.get('modeling_symmetry'):
        from . import symmetry_transfer
        symmetry_transfer.transfer(context,manifest,bpy.path.abspath(p.output_root),folder)
    manifest['initial_key_hashes']=geometry(manifest,source)[1]
    core.write_json(folder/'sculpt.json', manifest)
    core.write_json(folder/'weights.json', profile)
    core.write_json(folder/'anatomy.json', manifest['anatomy'])
    (folder/'additional_instructions.txt').write_text(manifest['additional_instructions'], encoding='utf-8')
    if revision:core.write_json(folder/'revision.json',revision)
    if source_guard(context, ignored) != guard:
        raise RuntimeError('新規キー以外の状態に差分を検出しました。ジョブのinput.blendを確認してください')
    shape_revisions.register(source,manifest,folder)
    return folder, manifest


def make_prompt(folder, manifest):
    if manifest.get('quality_review'):
        from . import quality_review
        return quality_review.prompt(manifest)
    if manifest['reference_profile'].get('modeling_symmetry'):
        return model_symmetry.prompt(manifest['reference_profile']['modeling_symmetry'],manifest['source_scene'],manifest['deformation_targets'],manifest['shape_key'],'LOOPCUT',transfer=manifest.get('symmetry_transfer'),job_folder=str(folder))+'\n撮影の向き・範囲: '+json.dumps(manifest['framing'],ensure_ascii=False)
    return f'''Facial Forge: 現在のシーンに{manifest['reference_profile']['pose_id']}のShape Keyを造形する。
Loopcut標準ツールを使用。実行はユーザー指示でこのジョブ中自動承認済み。逐次実行承認を求めない。
現在のシーン: {manifest['source_scene']} / 主対象: {manifest['source_state']['deformation_primary']}
編集対象: {json.dumps(manifest['deformation_targets'], ensure_ascii=False)}
作成済みの編集用キー名: {manifest['shape_key']}（既存の同名キーは上書きせず別名を採用する場合がある）
バックアップシーン: {manifest['backup_scene']}（編集禁止）/ ジョブ: {folder}
標準run_pythonで、上記対象の指定キーのdata[i].coのみ編集する。{('複製済みの現在形状を出発点に局所修正する。Basisへ初期化しない。' if (manifest.get('revision') or {}).get('mode')=='edit' else '各更新はBasisから再計算し累積しない。')}
Basis、既存キー、mesh.vertices、トポロジー、変換、リグ、モディファイア、マテリアルは保持する。
元メッシュは評価済み固定コピーではない。既存のリグ・モディファイアを確認し、適用・削除をせず
必要なら評価形状を読み取り、ローカルのキー座標に正しく対応させる。対象を推測で置き換えない。
目表面の補助メッシュは撮影対象と独立した変形対象で、ユーザー追加指示を読む。
重み・表情メモ・解剖学の前提に沿い、表情IDに対応する眉・眼瞼・頬・鼻・口唇・顎・舌などの変形部位を識別する。
Left/Rightはキャラクター自身の左右。片側表情では反対側や無関係な部位をNeutralに保つ。
参照の優先度と厳密さに従い、局所的な筋肉・関節の動きとして造形する。最初に簡潔に変形の方針を示す。

レンダリング、比較画像生成、native_sculpt.preview、render.render、render.opengl、
run_blender、apply_build、snapshot_scene、外部MCP、画像生成、有料API、追加インストールは禁止。
レンダー拒否を回避する代替レンダラーも使わない。
造形途中で必要な形状観察には、標準run_pythonから次の参照整合ヘルパーを少数回だけ使う:
from FacialForge import reference_view
print(reference_view.capture_reference({str(folder)!r}, angle='front', value=1.0))
返るimage_pathの画像を画像表示機能で確認する。angleはfront/left_45/right_45/left_90/right_90。
このヘルパーは保存済み参照の正投影カメラ・中心・範囲・表示モード・撮影対象に合わせ、
Loopcut標準capture_viewport(user)を呼び、そのカメラ枠だけを取り出す。確認後に元の設定へ戻す。
標準のfront/three_quarterの自動フレーミングや現在の任意の画角で参照へフィットさせない。
旧参照がWorkbenchの材質色ならテクスチャを勝手にONにしない。保存された表示条件を優先する。
この確認は比較画像の一括生成ではない。ヘルパーや表示が使えない場合も、
幾何情報で可能な造形は続け、視覚的に未確認の範囲を明記する。
この担当は造形までを担当する。完了後の5方向撮影・局所破綻の確認修正は別の新しいAstraへToolが引き継ぐ。
この担当で造形後の視覚的合否を認定しない。中間強度や5方向の画像検査をこの担当の完了条件にしない。
終了時は今回追加したキーの値を0に戻す。既存キーの値は保持する。
完了の返答は変更点・重みの解釈・残った不確実性を簡潔に述べる。未確認項目はnot_assessedとする。
長い角度別レビューやrecord_reviewの保存は不要。返答・エラーのTXT/JSON出力と.blendコピー保存はToolが行う。
作業中の意図しないBasis変更・対象不足・ユーザー指示の衝突を発見したときのみ、理由を示して判断を待つ。
開始時の点検で記録した警告: {json.dumps(manifest['warnings_acknowledged'], ensure_ascii=False)}

{weights_core.prompt_section(manifest['reference_profile'])}
{anatomy_contract.job_prompt(manifest)}
{shape_revisions.prompt_section(manifest)}
## ユーザーの造形追加指示（原文）
{manifest['additional_instructions']}
{blender_skills.expression_section(manifest,'modelling')}
'''


def start(context, p, acknowledged='', revision=None):
    folder, manifest = prepare(context, p, acknowledged, revision)
    if manifest.get('symmetry_transfer'):return finish_transfer(context,p,folder,manifest)
    prompt = make_prompt(folder, manifest)
    model, effort = core.choose_model(p.model_mode, 'MODEL_EDIT', p.manual_model, p.manual_effort)
    images = []
    for angle, view in manifest['reference_profile']['views'].items():
        if view['enabled']:
            dest = folder/('reference_' + angle + '.png')
            dest.write_bytes(Path(view['image']).read_bytes())
            images.append(str(dest))
    core.write_json(folder/'request.json', {'operation':'live_expression_sculpt', 'pose_id':manifest['reference_profile']['pose_id'], 'model':model, 'effort':effort,
                     'attached_images':images, 'execution_auto_approval':True, 'render_comparisons':False})
    (folder/'prompt.md').write_text(prompt, encoding='utf-8')
    return native_loopcut.dispatch(context, p, folder, manifest['source_state'], prompt, model, effort,
                                   sculpt=manifest, images=images)


def finish_transfer(context,p,folder,manifest):
    """Finalize fixed mirroring with local cleanup; never invoke an AI reviewer."""
    preserved=same_guard(source_guard(context,manifest['ignored_new_keys']),manifest['source_guard'])
    backup=bpy.data.scenes[manifest['backup_scene']]
    with context.temp_override(scene=backup,view_layer=backup.view_layers[0]):backup_ok=same_guard(source_guard(context),manifest['backup_guard'])
    checks=dict(original_neutral_and_existing_keys_unchanged=preserved,backup_unchanged=backup_ok)
    cleanup,finish=finish_candidate(context,manifest,folder,all(checks.values()))
    rows,hashes=geometry(manifest,context.scene)
    checks['any_target_deformed']=any(row['moved_vertices']>0 for row in rows.values())
    summary=manifest['symmetry_transfer']['summary']
    checks.update(all_vertices_matched=summary['unmatched']==0,all_matches_confident=summary['low_confidence']==0)
    core.write_json(folder/'result.json',dict(status='shape_keys_ready_for_manual_review' if all(checks.values()) else 'needs_review',checks=checks,geometry=rows,python_transfer=True,visual_review_pending=False,ai_used=False,summary=summary,spike_cleanup=cleanup,normal_finish=finish))
    core.write_json(folder/'run-state.json',dict(phase='completed' if all(checks.values()) else 'interrupted',geometry_hashes=hashes,model='gpt-6-astra',effort='high'))
    p.native_report=str(folder/'result.json');p.native_status='Python左右転写完了（非AI）。プレビューで確認して適応してください'
    return folder


def load_job(folder):
    path = Path(folder).resolve(strict=True)
    manifest = json.loads((path/'sculpt.json').read_text(encoding='utf-8'))
    if manifest.get('schema_version') != 3:
        raise ValueError('旧版の作業コピージョブです。新しい造形テストを実行してください')
    scene = bpy.data.scenes.get(manifest['source_scene'])
    if scene is None:
        raise ValueError('造形対象シーンが見つかりません')
    return path, manifest, scene


def restore_scene(manifest):
    # Compatibility: there is no temporary work scene to switch away from in v0.11.
    return None


def geometry(manifest, scene):
    primary = scene.objects.get(manifest['source_state']['deformation_primary'])
    if primary is None or not len(primary.data.vertices):
        raise ValueError('主変形メッシュが見つからないか空です')
    points = [primary.matrix_world @ v.co for v in primary.data.vertices]
    diagonal = math.sqrt(sum((max(p[i] for p in points)-min(p[i] for p in points))**2 for i in range(3)))
    rows, hashes = {}, {}
    for name in manifest['deformation_targets']:
        obj = scene.objects.get(name)
        if obj is None or obj.data.shape_keys is None or manifest['shape_key'] not in obj.data.shape_keys.key_blocks:
            raise ValueError('対象または追加キーが不足: ' + name)
        keys = obj.data.shape_keys
        h, count, maximum = hashlib.sha256(), 0, 0.0
        for point, base in zip(keys.key_blocks[manifest['shape_key']].data, keys.reference_key.data):
            if not all(math.isfinite(c) for c in point.co):
                raise ValueError('有限でない座標: ' + name)
            h.update(struct.pack('<3f', *point.co))
            distance = (obj.matrix_world.to_3x3() @ (point.co-base.co)).length
            maximum = max(maximum, distance)
            count += distance > 1e-7
        if maximum > diagonal*.75:
            raise ValueError('顔の対角長の75%を超える過大変位: ' + name)
        rows[name] = {'moved_vertices':count, 'max_world_displacement':maximum}
        hashes[name] = h.hexdigest()
    return rows, hashes


def validate_resume(context,manifest,record):
    scene = bpy.data.scenes.get(manifest['source_scene'])
    backup = bpy.data.scenes.get(manifest['backup_scene'])
    if scene is None or backup is None:
        raise ValueError('対象またはバックアップシーンがありません。中断時のpaused.blendを開いてください')
    if record.get('geometry_error') or not record.get('geometry_hashes'):
        raise ValueError('有効な中断時の形状記録がないため自動再開できません')
    if geometry(manifest,scene)[1] != record['geometry_hashes']:
        raise ValueError('中断後に追加キーの形状が変更されています。ログと対象を確認してください')
    if manifest.get('quality_review'):
        from . import quality_review
        if not quality_review.protected_ok(context,manifest):raise ValueError('独立確認の中断後に骨・ウェイト・キー設定などが変更されています。再開前に確認してください')
    values = {}
    try:
        for name in manifest['deformation_targets']:
            key = scene.objects[name].data.shape_keys.key_blocks[manifest['shape_key']]
            values[name] = key.value
            key.value = 0
        scene.view_layers[0].update()
        with context.temp_override(scene=scene,view_layer=scene.view_layers[0]):
            if not same_guard(source_guard(context,manifest['ignored_new_keys']),manifest['source_guard']):
                raise ValueError('中断後にNeutral・既存キー・対象構成が変更されています')
        with context.temp_override(scene=backup,view_layer=backup.view_layers[0]):
            if not same_guard(source_guard(context),manifest['backup_guard']):
                raise ValueError('バックアップが変更されています')
    finally:
        for name,value in values.items():
            scene.objects[name].data.shape_keys.key_blocks[manifest['shape_key']].value = value
        scene.view_layers[0].update()


def preview(*args, **kwargs):
    raise RuntimeError('比較レンダリングは廃止しました。必要ならLoopcut標準capture_viewportを使用してください')


def record_review(folder, report):
    path, manifest, scene = load_job(folder)
    core.write_json(path/'sculpt-review.json', {'report':report, 'geometry_hashes':geometry(manifest, scene)[1],
                                              'user_approved':False})
    return {'saved':str(path/'sculpt-review.json')}


def finish_cleanup(context,manifest,folder,allowed):
    """Run once at a safe completion boundary, never during quota interruption."""
    from . import spike_cleanup
    if not allowed:return dict(status='skipped',reason='Incomplete turn or failed protection checks',corrected_vertices=0)
    if manifest.get('quality_review'):
        from . import quality_review
        if not quality_review.protected_ok(context,manifest):
            return dict(status='skipped',reason='Quality protected state changed',corrected_vertices=0)
    return spike_cleanup.run(context,manifest,folder)


def finish_candidate(context, manifest, folder, allowed):
    """Complete geometry cleanup and the local shading finish before saving."""
    cleanup = finish_cleanup(context, manifest, folder, allowed)
    if cleanup.get('status') == 'skipped':
        return cleanup, dict(status='skipped', reason=cleanup['reason'])
    if manifest.get('quality_read_only'):
        return cleanup, dict(status='skipped', reason='Read-only quality review')
    return cleanup, normal_finish.run(context, manifest)


def finish(context, p, job):
    manifest, session, folder = job['sculpt'], job['session'], job['folder']
    scene = bpy.data.scenes[manifest['source_scene']]
    restore_key_display(scene,manifest)
    for name in manifest['deformation_targets']:
        obj = scene.objects.get(name)
        if obj and obj.data.shape_keys and manifest['shape_key'] in obj.data.shape_keys.key_blocks:
            obj.data.shape_keys.key_blocks[manifest['shape_key']].value = 0
    scene.view_layers[0].update()
    with context.temp_override(scene=scene, view_layer=scene.view_layers[0]):
        unchanged = same_guard(source_guard(context, manifest['ignored_new_keys']),manifest['source_guard'])
    backup = bpy.data.scenes.get(manifest['backup_scene'])
    backup_unchanged = False
    if backup:
        with context.temp_override(scene=backup, view_layer=backup.view_layers[0]):
            backup_unchanged = same_guard(source_guard(context),manifest['backup_guard'])
    evidence = native_loopcut.log_evidence(session)
    checks = {'original_neutral_and_existing_keys_unchanged':unchanged, 'backup_unchanged':backup_unchanged,
              'native_turn_completed':session.get('turn_outcome') == 'completed',
              'native_run_python_used':'run_python' in evidence['tool_calls'],
              'native_model_and_effort':bool(evidence['turn_settings']) and
                  any(s['model'] == job['model'] for s in evidence['thread_settings']) and
                  all(s['model'] == job['model'] and s['effort'] == job['effort'] and s['accepted'] for s in evidence['turn_settings'])}
    with context.temp_override(scene=scene,view_layer=scene.view_layers[0]):
        cleanup,finish=finish_candidate(context,manifest,folder,all(checks.values()))
    rows,hashes=geometry(manifest,scene)
    checks['any_target_deformed']=any(row['moved_vertices']>0 for row in rows.values())
    if manifest.get('quality_review'):
        from . import quality_review
        checks['quality_protected_state']=quality_review.protected_ok(context,manifest)
        checks['independent_visual_review']=quality_review.passed(folder,manifest)
    if all(checks.values()):
        bpy.ops.wm.save_as_mainfile(filepath=str(folder/'candidate.blend'), copy=True, check_existing=False)
    else:
        bpy.ops.wm.save_as_mainfile(filepath=str(folder/'paused.blend'), copy=True, check_existing=False)
    if context.window.scene == scene:
        primary = scene.objects.get(manifest['source_state']['deformation_primary'])
        if primary:
            scene.view_layers[0].objects.active = primary
            primary.select_set(True)
            primary.active_shape_key_index = primary.data.shape_keys.key_blocks.find(manifest['shape_key'])
    return {'status':'shape_keys_ready_for_manual_review' if all(checks.values()) else 'needs_review',
            'checks':checks, 'geometry':rows, 'geometry_hashes':hashes, 'shape_key':manifest['shape_key'], 'spike_cleanup':cleanup, 'normal_finish':finish,
            'scene':scene.name, 'backup_scene':manifest['backup_scene'], 'images':[],
            'render_comparisons':False, 'execution_auto_approval':True,
            'evidence':evidence, 'usage':session.get('usage'), 'session_id':session['id'],
            'candidate_file':str(folder/'candidate.blend') if all(checks.values()) else None,
            'paused_file':str(folder/'paused.blend') if not all(checks.values()) else None,
            'source_file_overwritten':False, 'user_approved':False, 'anatomy_assessment':'manual review pending',
            'errors':[i.get('text') for i in session.get('items', []) if i.get('kind')=='error']}


class FF_OT_native_sculpt(bpy.types.Operator):
    bl_idname = 'image_probe.native_sculpt'
    bl_label = '現在のシーンに表情キーを造形（自動実行）'
    warning_ack: bpy.props.BoolProperty(name='Neutral・対象の差分を確認して続行する', default=False)
    warning_id: bpy.props.StringProperty(options={'HIDDEN'})
    warnings_text: bpy.props.StringProperty(options={'HIDDEN'})

    def invoke(self, context, event):
        try:
            _, current, warnings, _ = preflight(context, context.window_manager.loopcut_image_probe)
            if warnings:
                self.warning_id = warning_token(current, warnings)
                self.warnings_text = '\n'.join(warnings)
                self.warning_ack = False
                return context.window_manager.invoke_props_dialog(self, width=650)
            return self.execute(context)
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}

    def draw(self, context):
        for warning in self.warnings_text.splitlines():
            self.layout.label(text=warning)
        self.layout.prop(self, 'warning_ack')

    def execute(self, context):
        try:
            start(context, context.window_manager.loopcut_image_probe, self.warning_id if self.warning_ack else '')
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


class FF_OT_native_candidate(bpy.types.Operator):
    bl_idname = 'image_probe.native_candidate'
    bl_label = '造形対象のシーンを表示'
    source: bpy.props.BoolProperty(default=False)
    backup: bpy.props.BoolProperty(default=False)

    def execute(self, context):
        try:
            if native_loopcut.active():
                raise ValueError('実行完了を待ってください')
            p = context.window_manager.loopcut_image_probe
            folder = bpy.path.abspath(p.native_sculpt_job)
            _, manifest, scene = load_job(folder)
            if self.backup:
                scene = bpy.data.scenes[manifest['backup_scene']]
            context.window.scene = scene
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


CLASSES = (FF_OT_native_sculpt, FF_OT_native_candidate)


def attach_properties(cls):
    cls.__annotations__['use_blender_skill']=bpy.props.BoolProperty(default=True,options={'HIDDEN'})
    cls.__annotations__['rig_job']=bpy.props.StringProperty(options={'HIDDEN'})
    cls.__annotations__['sculpt_mirror']=bpy.props.StringProperty(options={'HIDDEN'})
    cls.__annotations__['sculpt_revision_profile']=bpy.props.StringProperty(options={'HIDDEN'})
    cls.__annotations__['native_sculpt_job'] = bpy.props.StringProperty(name='造形ジョブ', subtype='DIR_PATH')
