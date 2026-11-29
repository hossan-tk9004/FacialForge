"""Probe-only five-view weights UI, persistence and standalone preflight export."""
import json
from pathlib import Path

import bpy
from . import core, weights_core


class WeightAngle(bpy.types.PropertyGroup):
    priority: bpy.props.IntProperty(name='優先度', default=0, min=0, max=100)
    shape_strictness: bpy.props.IntProperty(name='形状の厳密さ', default=0, min=0, max=100)
    memo: bpy.props.StringProperty(name='このアングルのメモ')


def settings(p):
    if len(p.weight_angles) != 5 or len({r.name for r in p.weight_angles}) != 5:
        raise ValueError('先に承認済みセットまたは保存設定を読み込んでください')
    return {r.name: {'priority': r.priority, 'shape_strictness': r.shape_strictness, 'memo': r.memo} for r in p.weight_angles}


def set_profile(p, profile):
    p.weight_workspace_profile = ''
    p.weight_approval = profile['approval_path']
    p.weight_expression_memo = profile['expression_memo']
    p.weight_angles.clear()
    for angle in weights_core.ANGLES:
        row = p.weight_angles.add()
        row.name = angle
        for key in ('priority', 'shape_strictness', 'memo'):
            setattr(row, key, profile['views'][angle][key])


def bound_profile(p):
    """Do not silently export stale saved settings after UI edits."""
    if p.weight_profile:
        profile = weights_core.load_profile(bpy.path.abspath(p.weight_profile))
    elif p.weight_workspace_profile:
        profile = json.loads(p.weight_workspace_profile)
    else:
        if len(p.weight_angles):
            raise ValueError('重み設定を保存してから出力してください')
        return None
    current = weights_core.make_profile(bpy.path.abspath(p.weight_approval), settings(p), p.weight_expression_memo)
    if current != profile:
        raise ValueError('重み設定に未保存の変更があります。保存してから出力してください')
    return profile


class FF_OT_weights(bpy.types.Operator):
    bl_idname = 'image_probe.weights'
    bl_label = '重み設定'
    operation: bpy.props.EnumProperty(items=[('INIT', 'Init', ''), ('SAVE', 'Save', ''),
        ('LOAD', 'Load', ''), ('EXPORT', 'Export', ''), ('VIEW', 'View', '')])

    def execute(self, context):
        from . import model_handoff, show_image
        p = context.window_manager.loopcut_image_probe
        try:
            if self.operation == 'INIT':
                if not p.weight_approval:
                    raise ValueError('承認ファイルを指定してください')
                rows = {angle: {'priority': v[0], 'shape_strictness': v[1], 'memo': ''}
                        for angle, v in weights_core.DEFAULTS.items()}
                for angle in rows:
                    rows[angle]['memo'] = ('口の開口輪郭と顎先の位置を確認する。' if angle == 'front' else
                        '口の開き・顎先の下がり・唇と顎の位置関係に注目する。他方向との矛盾は優先度と厳密さに従って判断する。')
                profile = weights_core.make_profile(bpy.path.abspath(p.weight_approval), rows, weights_core.DEFAULT_MEMO)
                set_profile(p, profile)
                p.weight_profile = ''
                p.weight_status = '承認済みセットを読み込みました。初期値は正面優先・未保存'
            elif self.operation == 'SAVE':
                profile = weights_core.make_profile(bpy.path.abspath(p.weight_approval), settings(p), p.weight_expression_memo)
                folder = model_handoff.output_folder(p, 'reference-weights')
                core.write_json(folder / 'weights.json', profile)
                p.weight_profile = str(folder / 'weights.json')
                p.weight_status = '重みを保存しました: ' + profile['pose_id']
            elif self.operation == 'LOAD':
                profile = weights_core.load_profile(bpy.path.abspath(p.weight_profile))
                set_profile(p, profile)
                p.weight_status = '保存済みの画像・重み・メモを復元しました'
            elif self.operation == 'VIEW':
                # Viewing a candidate is still allowed while weight edits are unsaved.
                _, approval = weights_core.read_approval(bpy.path.abspath(p.weight_approval))
                show_image(approval['views'][p.weight_view_angle]['image'])
            else:
                profile = bound_profile(p)
                if profile is None:
                    raise ValueError('承認済み画像と重みを読み込み・保存してください')
                folder = model_handoff.output_folder(p, 'weights-handoff')
                model, effort = core.choose_model(p.model_mode, 'MODEL_EDIT', p.manual_model, p.manual_effort)
                payload = {'schema_version': 1, 'operation': 'weights_preflight_only', 'allow_mesh_edit': False,
                           'execution_target': p.handoff_target, 'requested_model': model, 'requested_effort': effort,
                           'reference_profile': profile, 'scene_binding': 'not_included',
                           'mcp_used': False, 'ai_generation': False}
                core.write_json(folder / 'handoff.json', payload)
                text = ('# Facial Forge：重み受け渡しの点検\n\n'
                        f'実行先: {p.handoff_target}。指定モデル: {model} / {effort}。文章だけではモデルは切り替わらない。\n'
                        f"設定JSON: {folder / 'handoff.json'}\n"
                        '今回は受け渡しの点検のみ。メッシュの編集・シェイプキー作成・ファイル上書きを行わない。\n'
                        '各優先度・厳密さ・メモ・画像の対応を読み取り、どう解釈するかを報告する。\n'
                        '優先度と厳密さは別の項目として扱う。優先度0の画像は参照しない。\n'
                        'シーン・変形対象はこの単独点検には含まれない。造形に使う場合は現在の対象メッシュを別途確認する。\n'
                        'BlenderMCPは使わない。\n\n' + weights_core.prompt_section(profile))
                (folder / 'prompt.md').write_text(text, encoding='utf-8')
                p.weight_handoff = str(folder / 'prompt.md')
                p.weight_status = '重みの点検用JSON・プロンプトを出力しました（造形・送信なし）'
            self.report({'INFO'}, p.weight_status or '画像を表示しました')
            return {'FINISHED'}
        except Exception as exc:
            p.weight_status = '重み設定エラー: ' + str(exc)
            self.report({'ERROR'}, p.weight_status)
            return {'CANCELLED'}


CLASSES = (FF_OT_weights,)


def attach_properties(cls):
    cls.__annotations__.update({
        'weight_angles': bpy.props.CollectionProperty(type=WeightAngle),
        'weight_approval': bpy.props.StringProperty(name='画像セットの承認記録', subtype='FILE_PATH'),
        'weight_profile': bpy.props.StringProperty(name='保存した重み設定', subtype='FILE_PATH'),
        'weight_workspace_profile': bpy.props.StringProperty(options={'HIDDEN', 'SKIP_SAVE'}),
        'weight_expression_memo': bpy.props.StringProperty(name='表情全体のメモ'),
        'weight_view_angle': bpy.props.EnumProperty(name='確認する画像', items=[(a, a, '') for a in weights_core.ANGLES]),
        'weight_status': bpy.props.StringProperty(),
        'weight_handoff': bpy.props.StringProperty(name='重み点検プロンプト', subtype='FILE_PATH'),
    })
