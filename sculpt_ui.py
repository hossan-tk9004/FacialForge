"""Launch one isolated sculpt job from the actual Loopcut scene, not BlenderMCP."""
import json
import os
from pathlib import Path
import subprocess
import time

import bpy
from . import core, model_handoff, weights_core, weights_ui

_process = None
_log = None
_started = 0


def preflight(context, p):
    profile = weights_ui.bound_profile(p)
    if profile is None or not profile.get('pose_id') or profile['pose_id']=='Neutral':
        raise ValueError('承認済み表情と保存済み重み設定を読み込んでください')
    current, warnings = model_handoff.check(context, p)
    if p.deform_primary not in current['deformation_targets']:
        raise ValueError('主変形メッシュを変形対象から指定してください')
    if p.deform_primary in current['missing_objects']:
        raise ValueError('主変形メッシュが見つかりません。置き換えは行いません')
    if current['objects_not_in_object_mode']:
        raise ValueError('対象をオブジェクトモードにしてください')
    approval = weights_core.read_approval(profile['approval_path'])[1]
    capture_path = Path(approval['target_capture_report'])
    capture = json.loads(capture_path.read_text(encoding='utf-8'))
    records = {r['name']: r for r in current['objects']}
    for old in capture['source']['objects']:
        now = records.get(old['name'])
        if now and any(old[key] != now[key] for key in ('basis_geometry_sha256', 'evaluated_geometry_sha256', 'matrix_world')):
            warnings.append('生成用Neutral撮影後に形状・位置が変わっています: '+old['name'])
    # A role choice made explicitly in the target UI does not change Neutral geometry.
    warnings = [w for w in warnings if w != '主変形メッシュの指定が変わりました']
    return profile, current, warnings, capture


def prepare(context, p, accept_warnings=False):
    profile, current, warnings, capture = preflight(context, p)
    if warnings and not accept_warnings:
        raise ValueError('事前検査の警告があります。内容を確認し、続行を明示してください: '+' / '.join(warnings))
    available = {r['name'] for r in current['objects']}
    deform = [n for n in current['deformation_targets'] if n in available]
    targets = [n for n in current['capture_targets'] if n in available]
    if not targets:
        raise ValueError('撮影対象がありません')
    if p.deform_primary != capture['framing']['primary']:
        raise ValueError('主変形メッシュと撮影の顔基準が異なります。役割を確認し顔メッシュを明示指定してください')
    model, effort = core.choose_model(p.model_mode, 'MODEL_EDIT', p.manual_model, p.manual_effort)
    binary = Path(bpy.path.abspath(p.codex_binary or core.locate_codex()))
    if not binary.is_file():
        raise ValueError('Codex実行ファイルを環境確認で指定してください')
    folder = model_handoff.output_folder(p, 'sculpt-jobs')
    prompt = (weights_core.prompt_section(profile) + '\n## 変形対象と役割\n'
              + json.dumps({'deformation_targets': deform, 'deformation_primary': p.deform_primary,
                            'capture_targets': targets}, ensure_ascii=False)
              + '\n## ユーザーの追加指示（表情全体メモと矛盾する場合は確認する）\n'
              + model_handoff.additional_instructions(p))
    config = {'schema_version': 1, 'pose_id': 'jawOpen', 'model': model, 'effort': effort,
              'codex_binary': str(binary), 'capture_targets': targets, 'deformation_targets': deform,
              'deformation_primary': p.deform_primary, 'reference_profile': profile,
              'framing': capture['framing'], 'prompt': prompt, 'warnings_acknowledged': warnings,
              'source_state': current, 'live_scene_modified': False,
              'geometry_mode': 'evaluated Neutral meshes frozen in isolated scene; no live result import'}
    core.write_json(folder/'weights.json', profile)
    core.write_json(folder/'job.json', config)
    (folder/'prompt.md').write_text(prompt, encoding='utf-8')
    # Copy mode keeps the live filepath. The worker loads only this new file.
    bpy.ops.wm.save_as_mainfile(filepath=str(folder/'input.blend'), copy=True, check_existing=False)
    if model_handoff.current_state(context, p) != current:
        raise RuntimeError('Snapshot changed the current scene state; worker was not started')
    core.write_json(folder/'status.json', {'status': 'prepared'})
    p.sculpt_job = str(folder)
    return folder


def launch(folder):
    raise RuntimeError("旧独自造形経路は廃止しました。Loopcut標準接続テストを使用してください")


def _legacy_launch_disabled(folder):
    global _process, _log, _started
    if _process and _process.poll() is None:
        raise ValueError('既に造形テストが実行中です')
    folder = Path(folder)
    script = Path(__file__).resolve().with_name('sculpt_worker.py')
    environment = core.clean_environment()
    environment['BLENDER_USER_CONFIG'] = str(folder/'blender-config')
    _log = (folder/'worker.log').open('w', encoding='utf-8')
    _process = subprocess.Popen([bpy.app.binary_path, '--background', '--factory-startup',
        str(folder/'input.blend'), '--python-exit-code', '1', '--python', str(script), '--', str(folder)],
        cwd=folder, env=environment, stdout=_log, stderr=subprocess.STDOUT,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    _started = time.monotonic()
    return _process


def poll_sculpt():
    global _process, _log
    p = bpy.context.window_manager.loopcut_image_probe
    folder = Path(p.sculpt_job)
    try:
        status = json.loads((folder/'status.json').read_text(encoding='utf-8'))
        p.sculpt_status = str(status.get('status', 'running'))
        if status.get('error'):
            p.sculpt_status += ': '+str(status['error'])
    except (OSError, ValueError):
        pass
    if _process and _process.poll() is not None:
        code = _process.returncode
        _process = None
        if _log:
            _log.close()
            _log = None
        if code and not p.sculpt_status.startswith(('error', 'cancelled')):
            p.sculpt_status = 'error: 詳細はworker.logを確認してください'
        p.sculpt_running = False
        from . import redraw, show_image
        if (folder/'result.json').is_file() and p.sculpt_status == 'candidate_ready':
            show_image(folder/'final-views/front.png')
        redraw()
        return None
    if _process and time.monotonic()-_started > 2400:
        (folder/'cancel.request').touch()
        p.sculpt_status = '実行時間上限・停止を要求しました'
    from . import redraw
    redraw()
    return 1.


class FF_OT_sculpt(bpy.types.Operator):
    bl_idname = 'image_probe.sculpt'
    bl_label = '作業用コピーでjawOpenを造形'
    accept_warnings: bpy.props.BoolProperty(name='上記の警告を確認し、この状態から続行する', default=False)

    def invoke(self, context, event):
        p = context.window_manager.loopcut_image_probe
        try:
            _, _, warnings, _ = preflight(context, p)
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        self.accept_warnings = False
        if warnings:
            return context.window_manager.invoke_props_dialog(self, width=650)
        return self.execute(context)

    def draw(self, context):
        _, _, warnings, _ = preflight(context, context.window_manager.loopcut_image_probe)
        for warning in warnings:
            self.layout.label(text=warning)
        self.layout.prop(self, 'accept_warnings')

    def execute(self, context):
        p = context.window_manager.loopcut_image_probe
        try:
            if p.running or p.sculpt_running:
                raise ValueError('別の生成処理が実行中です')
            folder = prepare(context, p, self.accept_warnings)
            launch(folder)
            p.sculpt_running = True
            p.sculpt_status = 'starting'
            bpy.app.timers.register(poll_sculpt, first_interval=1.)
            self.report({'INFO'}, '作業用コピーで造形を開始しました。元のシーンは保持します')
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


class FF_OT_sculpt_result(bpy.types.Operator):
    bl_idname = 'image_probe.sculpt_result'
    bl_label = '造形結果を確認'
    stop: bpy.props.BoolProperty(default=False)
    open_folder: bpy.props.BoolProperty(default=False)

    def execute(self, context):
        p = context.window_manager.loopcut_image_probe
        folder = Path(bpy.path.abspath(p.sculpt_job))
        try:
            if self.stop:
                (folder/'cancel.request').touch()
                p.sculpt_status = '停止を要求しました'
            elif self.open_folder:
                bpy.ops.wm.path_open(filepath=str(folder))
            else:
                from . import show_image
                show_image(folder/'final-views'/(p.sculpt_view_angle+'.png'))
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


CLASSES = (FF_OT_sculpt, FF_OT_sculpt_result)


def attach_properties(cls):
    cls.__annotations__.update({
        'sculpt_job': bpy.props.StringProperty(name='造形ジョブ', subtype='DIR_PATH'),
        'sculpt_status': bpy.props.StringProperty(),
        'sculpt_running': bpy.props.BoolProperty(default=False),
        'sculpt_view_angle': bpy.props.EnumProperty(name='造形結果のアングル', items=[(a, a, '') for a in weights_core.ANGLES]),
    })
