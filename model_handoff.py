"""Independent deformation targets and reviewable dry-run handoff."""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
import struct
from uuid import uuid4

import bpy
from . import capture, core, weights_core, weights_ui, anatomy_contract, project_memory


def names(rows):
    return sorted(row.name for row in rows if row.include)


def fingerprint(mesh):
    # Include loose edges, polygon winding, and actual reference-key coordinates.
    h = hashlib.sha256(capture.digest_mesh(mesh).encode())
    for edge in mesh.edges:
        h.update(struct.pack('<2I', *edge.vertices))
    if mesh.shape_keys:
        for point in mesh.shape_keys.reference_key.data:
            h.update(struct.pack('<3f', *point.co))
    return h.hexdigest()


def current_state(context, p):
    capture_names, deform_names = names(p.capture_objects), names(p.deform_objects)
    available, missing, unavailable = [], [], []
    for name in sorted(set(capture_names + deform_names)):
        obj = context.scene.objects.get(name)
        if obj is None or obj.type != 'MESH':
            missing.append(name)
        elif obj.mode != 'OBJECT':
            unavailable.append(name)
        else:
            available.append(obj)
    state = capture.source_record(context, available)
    state.update(capture_targets=capture_names, deformation_targets=deform_names,
                 deformation_primary=p.deform_primary, missing_objects=missing,
                 objects_not_in_object_mode=unavailable)
    for record in state['objects']:
        obj = context.scene.objects[record['name']]
        record['neutral_reference_sha256'] = fingerprint(obj.data)
    return state


def output_folder(p, category):
    root = Path(bpy.path.abspath(p.output_root)).resolve() if p.output_root else project_memory.selected_output_root()
    folder = root / category / (datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S_') + uuid4().hex[:8])
    folder.mkdir(parents=True)
    return folder


def check(context, p):
    current = current_state(context, p)
    warnings=[]
    if current['missing_objects']:warnings.append('対象オブジェクトが不足: '+', '.join(current['missing_objects']))
    if current['objects_not_in_object_mode']:warnings.append('オブジェクトモード以外の対象: '+', '.join(current['objects_not_in_object_mode']))
    if not current['deformation_targets']:
        warnings.append('変形対象が選択されていません')
    if p.deform_primary not in current['deformation_targets']:
        warnings.append('主変形メッシュが変形対象に指定されていません')
    p.deform_warning = bool(warnings)
    p.deform_status = '警告: ' + ' / '.join(warnings) if warnings else '対象メッシュを確認'
    return current, warnings


def additional_instructions(p):
    return p.deform_instructions.as_string() if p.deform_instructions else ''


def export_handoff(context, p):
    current, warnings = check(context, p)
    if not current['deformation_targets']:
        raise ValueError('変形対象を1つ以上選択してください')
    profile = weights_ui.bound_profile(p)
    folder = output_folder(p, 'model-handoff')
    model, effort = core.choose_model(p.model_mode, 'MODEL_EDIT', p.manual_model, p.manual_effort)
    payload = {'schema_version': 2, 'operation': 'preflight_only', 'allow_mesh_edit': False,
               'execution_target': p.handoff_target, 'requested_model': model, 'requested_effort': effort,
               'capture_targets': current['capture_targets'], 'deformation_targets': current['deformation_targets'],
               'deformation_primary': p.deform_primary,
               'additional_instructions': additional_instructions(p),
               'current_state': current, 'warnings': warnings,
               'capture_report': p.capture_last_report or None,
               'reference_approval': 'approved' if profile else 'not_verified',
               'reference_profile': profile,
               'verification_scope': 'Mesh/reference-key geometry, topology, evaluated viewport shape, transforms, key values and modifier labels/visibility. Full dependency monitoring is not implemented.',
               'mcp_used': False, 'ai_generation': False, 'anatomy': anatomy_contract.contract()}
    core.write_json(folder / 'handoff.json', payload)
    core.write_json(folder / 'anatomy.json', anatomy_contract.contract())
    # A sidecar text file preserves arbitrary user input without Markdown escaping.
    (folder / 'additional_instructions.txt').write_text(payload['additional_instructions'], encoding='utf-8')
    capture_list = '\n'.join('- ' + name for name in payload['capture_targets']) or '- なし'
    deform_list = '\n'.join('- ' + name for name in payload['deformation_targets'])
    warning_text = '\n'.join('- ' + w for w in warnings) or '- 出力時点では検出なし。実行先で必ず再検査すること。'
    text = f'''# Facial Forge：造形前の事前点検テスト

実行先: {p.handoff_target}。指定モデル: {model} / 推論 {effort}。
この文章だけでは実行モデルは切り替わらない。実行側で設定を確認すること。
今回は事前点検のみ。メッシュ変形、シェイプキー作成、Neutralのリセット、ファイルの上書き保存は禁止。

設定JSON: {folder / 'handoff.json'}
JSONのadditional_instructionsおよび同梱additional_instructions.txtはユーザーが記入した造形追加指示である。
追加指示は今回の編集禁止を解除しない。内容に不明点や矛盾があれば報告すること。

## 撮影対象

{capture_list}

## 変形対象（撮影対象とは独立）

{deform_list}

主変形メッシュ: {p.deform_primary}
撮影に含まれない変形対象も省略しない。対象の対応関係や追従方法はユーザーの追加指示を読むこと。
撮影対象に含まれるという理由だけで変形対象に追加しない。

## 実行直前の検査

1. 現在のファイル・シーンと指定オブジェクト名、メッシュ種別を確認する。名前の近い別オブジェクトへ置換しない。
2. 設定JSONの対象メッシュが現在のシーンに存在し、編集可能であることを確認する。
3. 対象不足・選択の不一致を検出した場合は、差分と影響を示し、続行するかユーザーに確認して回答を待つ。
4. 今回は編集せず、検査結果、対象の役割、追加指示の解釈と不明点を報告する。参照画像の承認や重み設定の完了を仮定しない。
5. BlenderMCPは使わない。Loopcut指定ではLoopcut内のシーン操作手段を使う。Codex指定で現在のLoopcutにアクセスできない場合は報告して停止する。

## 出力時点の警告

{warning_text}

## ユーザーの造形追加指示（原文）

'''
    text = anatomy_contract.prompt_section() + '\n' + text
    if profile:
        # Keep the additional instructions verbatim as the final section.
        text = weights_core.prompt_section(profile) + '\n' + text
    (folder / 'prompt.md').write_text(text + payload['additional_instructions'], encoding='utf-8')
    p.handoff_prompt = str(folder / 'prompt.md')
    return folder, payload


def export_modeling_prompt(context, p, pose, profile, target):
    """Export a modelling request without preparing keys, backups or an AI session."""
    if pose=='mouthClose':raise ValueError('mouthCloseはFacial Forgeの差分計算で作成するため、造形プロンプトは出力しません')
    if target not in ('LOOPCUT', 'CODEX') or profile['pose_id'] != pose:
        raise ValueError('実行先または参照表情が不正です')
    current, warnings = check(context, p)
    if not current['deformation_targets']:
        raise ValueError('変形対象を1つ以上選択してください')
    folder = output_folder(p, 'model-handoff')
    model, effort = core.choose_model(p.model_mode, 'MODEL_EDIT', p.manual_model, p.manual_effort)
    payload = dict(schema_version=3, operation='modeling_prompt_export', execution_target=target,
                   pose_id=pose, requested_model=model, requested_effort=effort,
                   current_state=current, warnings=warnings, reference_profile=profile,
                   additional_instructions=additional_instructions(p),
                   anatomy=anatomy_contract.contract(pose=pose, image_free=bool(profile.get('shape_revision'))),
                   ai_executed=False, mesh_edited=False)
    core.write_json(folder/'handoff.json', payload)
    (folder/'additional_instructions.txt').write_text(payload['additional_instructions'], encoding='utf-8')
    route = ('Loopcut標準Astra経路。Loopcut標準run_python等で現在のシーンを操作する。外部BlenderMCPは使わない。'
             if target == 'LOOPCUT' else
             'CODEXからBlenderMCP経路。CodexでBlenderMCPの接続先を確認し、以下のファイル・シーン・対象メッシュに一致するBlenderだけを操作する。Loopcut専用APIやFacialForgeのインポートは要求しない。接続先が一致しない場合は停止してユーザーに確認する。')
    text = f"""# Facial Forge：{pose}のShape Key制作指示

実行先: {route}
指定モデル: {model} / 推論 {effort}。この文章はモデルを切り替えない。実行側で設定を確認すること。
設定JSON: {folder/'handoff.json'}
対象ファイル: {current['blend_file'] or '未保存（シーン名と対象を照合すること）'}
対象シーン: {current['scene']}
主変形メッシュ: {p.deform_primary}
撮影対象: {json.dumps(current['capture_targets'], ensure_ascii=False)}
変形対象: {json.dumps(current['deformation_targets'], ensure_ascii=False)}
撮影対象と変形対象は独立。補助メッシュの追従は追加指示に従う。

## 実行前の確認と造形
1. 設定JSON・参照画像を読み、ファイル、シーン、対象の存在・種別を現在の状態と照合する。名前の近い別オブジェクトに置き換えない。
2. 対象不足、指示の衝突があれば差分と影響を説明し、続行するかユーザーの回答を待つ。
3. 変形前に独立したシーンバックアップを作成して対応するオブジェクト名を記録し、元に戻せるようにする。
4. 作業シーンの指定対象に{pose}の相対Shape Keyを追加する。既存同名キーは上書きせず別名にする。Basis・既存キー・トポロジー・変換・リグ・モディファイア・マテリアルを保持する。
5. 参照画像の優先度・形状の厳密さ・角度別メモ・表情全体メモを解釈し、解剖学の前提とキャラの形状を踏まえて指定キーを造形する。
6. 比較レンダーや画像生成は不要。ユーザーがBlender上でキーを操作して確認する。終了時は追加キーの値を0にし、既存キーの値を保持する。
7. 変更点、重みの解釈、未確認事項、バックアップとキー名を簡潔に報告する。元ファイルを無断で上書き保存しない。

出力時点の警告（実行先で再検査）:
{json.dumps(warnings, ensure_ascii=False)}

{weights_core.prompt_section(profile)}
{anatomy_contract.job_prompt(payload)}

## ユーザーの造形追加指示（原文）
{payload['additional_instructions']}
"""
    (folder/'prompt.md').write_text(text, encoding='utf-8')
    if profile.get('modeling_symmetry'):
        from . import model_symmetry
        model_symmetry.validate(context.scene,profile['modeling_symmetry'])
        text=model_symmetry.prompt(profile['modeling_symmetry'],current['scene'],current['deformation_targets'],route=target)
        text+='\n設定JSON: '+str(folder/'handoff.json')+'\n対象ファイル: '+str(current['blend_file'])+'\n指定モデル: '+model+' / '+effort
        (folder/'prompt.md').write_text(text,encoding='utf-8')
    from . import blender_skills
    payload['blender_skills']=blender_skills.snapshot(
        getattr(p,'use_blender_skill',True) and not profile.get('modeling_symmetry'),
        expression=True, pose=None if profile.get('shape_revision') else pose)
    core.write_json(folder/'handoff.json',payload)
    with (folder/'prompt.md').open('a',encoding='utf-8') as stream:stream.write(blender_skills.expression_section(payload,'modelling'))
    p.handoff_prompt = str(folder/'prompt.md')
    return folder, payload


class FF_OT_deform_refresh(bpy.types.Operator):
    bl_idname = 'image_probe.deform_refresh'
    bl_label = '変形対象一覧を読み込み／再読み込み'

    def execute(self, context):
        p = context.window_manager.FacialForge
        previous = {r.name: r.include for r in p.deform_objects}
        p.deform_objects.clear()
        existing = set()
        for obj in sorted(context.scene.objects, key=lambda x: x.name):
            if obj.type == 'MESH':
                row = p.deform_objects.add()
                row.name = obj.name
                row.include = previous.get(obj.name, obj.select_get())
                existing.add(obj.name)
        for name, included in previous.items():
            if included and name not in existing:
                row = p.deform_objects.add()
                row.name, row.include = name, True
        if not p.deform_primary and context.active_object and context.active_object.type == 'MESH':
            p.deform_primary = context.active_object.name
        check(context, p)
        return {'FINISHED'}


class FF_OT_deform_check(bpy.types.Operator):
    bl_idname = 'image_probe.deform_check'
    bl_label = '対象メッシュを確認'

    def execute(self, context):
        p = context.window_manager.FacialForge
        _, warnings = check(context, p)
        self.report({'WARNING'} if warnings else {'INFO'}, p.deform_status)
        return {'FINISHED'}


class FF_OT_deform_text(bpy.types.Operator):
    bl_idname = 'image_probe.deform_text'
    bl_label = '造形の追加指示を別ウィンドウで編集'

    def execute(self, context):
        p = context.window_manager.FacialForge
        if p.deform_instructions is None:
            p.deform_instructions = bpy.data.texts.new('FacialForge_造形追加指示')
        if not bpy.app.background:
            before = {w.as_pointer() for w in context.window_manager.windows}
            bpy.ops.wm.window_new()
            window = next(w for w in context.window_manager.windows if w.as_pointer() not in before)
            area = max(window.screen.areas, key=lambda a: a.width * a.height)
            area.type = 'TEXT_EDITOR'
            area.spaces.active.text = p.deform_instructions
        return {'FINISHED'}


class FF_OT_handoff(bpy.types.Operator):
    bl_idname = 'image_probe.handoff'
    bl_label = '造形の事前点検JSON・プロンプトを出力'
    copy_prompt: bpy.props.BoolProperty(default=False)

    def execute(self, context):
        p = context.window_manager.FacialForge
        try:
            if self.copy_prompt:
                context.window_manager.clipboard = Path(p.handoff_prompt).read_text(encoding='utf-8')
                self.report({'INFO'}, 'プロンプトをコピーしました。今回は事前点検のみの指示です')
            else:
                folder, payload = export_handoff(context, p)
                self.report({'WARNING'} if payload['warnings'] else {'INFO'}, '事前点検用プロンプトを出力: ' + str(folder))
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


CLASSES = (FF_OT_deform_refresh, FF_OT_deform_check, FF_OT_deform_text, FF_OT_handoff)


def attach_properties(cls):
    cls.__annotations__.update({
        'deform_objects': bpy.props.CollectionProperty(type=capture.CaptureObject),
        'deform_primary': bpy.props.StringProperty(name='主変形メッシュ'),
        'deform_instructions': bpy.props.PointerProperty(name='造形の追加指示', type=bpy.types.Text),
        'deform_status': bpy.props.StringProperty(),
        'deform_warning': bpy.props.BoolProperty(default=True),
        'handoff_target': bpy.props.EnumProperty(name='指示の実行先', items=[('LOOPCUT', 'Loopcut', ''), ('CODEX', 'Codex', '')]),
        'handoff_prompt': bpy.props.StringProperty(name='出力プロンプト', subtype='FILE_PATH'),
    })
