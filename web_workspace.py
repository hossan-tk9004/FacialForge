"""Loopcut-owned HTML workspace. Only tick()/execute() touch bpy (main thread)."""
import json
import hashlib
import copy
import os
import re
import shutil
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from uuid import uuid4
from contextlib import nullcontext

import bpy
from . import core, capture, front_preview, model_handoff, weights_core, weights_ui, native_loopcut, native_sculpt
from . import symmetry_core, usage_status, anatomy_contract, web_state
from . import tile_images, codex_sculpt, shape_revisions, auto_recovery, history_transport, model_symmetry, project_memory, desktop_integration, joint_skinning, quality_review, pose_preview
from . import character_copy, job_retention, ue_capture, dot_images
from . import consultation

_runtime = None


def addon():
    import sys
    return sys.modules[__package__]


def loopcut_available():
    """Check the native runtime APIs, not the presence of this Facial Forge add-on."""
    try:
        from loopcut import agent, state, config
        return callable(agent.send) and callable(state.session) and bool(config.CHATGPT_PLAN_BASE_URL)
    except (ImportError, AttributeError, RuntimeError):
        return False


def sculpt_handlers(mode):
    if mode == 'loopcut':
        return native_sculpt.start, native_loopcut.resume_sculpt
    if mode == 'codex':
        return codex_sculpt.start, codex_sculpt.resume
    raise ValueError('未知の造形実行先です')


def sculpt_route(manifest):
    # Legacy Loopcut jobs predate the explicit execution_route field.
    route = manifest.get('execution_route', 'loopcut')
    if route == 'loopcut':return 'loopcut'
    if route == 'codex_blender_mcp':return 'codex'
    raise ValueError('造形ジョブの実行先が不明です')


class Runtime:
    def __init__(self, context, restore_last_project=None):
        self.window = context.window
        self.scene = context.scene.name
        self.mesh_snapshot = None
        self.preview_selection = None
        self.character_scene = self.scene_identity(context)
        self.character_scope = uuid4().hex
        self.consultations = {}
        self.prompt_receipts = {}
        p = context.window_manager.loopcut_image_probe
        self.catalog_source = 'loopcut' if loopcut_available() else 'codex'
        self.codex_path = core.locate_codex()
        self.use_project_memory = not bpy.app.background if restore_last_project is None else restore_last_project
        remembered = project_memory.load() if self.use_project_memory else ''
        explicit_root = p.output_root if not self.use_project_memory else ''
        self.workspace_problem = ''
        if explicit_root:
            root = Path(bpy.path.abspath(explicit_root)).resolve()
            project = root.parent if root.name == 'outputs' and (root.parent/'project.json').is_file() else None
        else:
            try:
                project = Path(remembered) if remembered else project_memory.default_workspace()
            except OSError as exc:
                project = None
                self.workspace_problem = str(exc)
            root = project/'outputs' if project else Path.home()/'Documents'/'FacialForge'/'default-workspace'/'outputs'
        character = 'default'
        initial=dict(
            datasetPath=p.reference_root, neutralPath=p.target_neutral_dir,
            characterName=character,
            outputRoot=str(root), workFolder=str(project) if project else '', autoResumeAfterCredits=False, executionMode=self.catalog_source, modelMode=p.model_mode, manualModel=p.manual_model or 'gpt-6.2-sol',
            manualEffort=p.manual_effort, symmetry=p.symmetry_enabled, generationNote=p.note,
            overallMemo=p.deform_instructions.as_string() if p.deform_instructions else '',
            captureTargets=[r.name for r in p.capture_objects if r.include],
            meshTargets=[r.name for r in p.deform_objects if r.include],
            capturePrimary=p.capture_primary, deformPrimary=p.deform_primary,
            captureForward=p.capture_forward, captureScale=p.capture_scale,
            captureOffsetX=p.capture_offset_x, captureOffsetZ=p.capture_offset_z,
            captureTextures=p.capture_textures,captureLighting=p.capture_lighting,
            neutralResolution=p.capture_resolution, captureReport=p.capture_last_report,
            baseline='', baselineSha='',
            sculptJob=p.native_sculpt_job,rigJob=p.rig_job,previewFraming=None)
        if not explicit_root:
            initial.update(datasetPath='',
                neutralPath='',captureReport='',baseline='',baselineSha='',sculptJob='',rigJob='',activeOperation='sculpt',
                captureTargets=[],meshTargets=[],capturePrimary='',deformPrimary='',overallMemo='',generationNote='')
        self.transport = web_state.Transport(Path(__file__).with_name('web'))
        self.probe = self.thread = self.current = None
        self.ue_job = None
        self.ue_progress = None
        self.tile_inputs = None
        self.pending = []
        self.native_job = None
        self.rig_job = None
        self.usage_due = False
        self.catalog_updates = queue.Queue()
        self.catalog_status = {}
        core.model_catalogs.clear()
        core.workspace_model_source = self.catalog_source
        self.last_publish = 0
        self.closed = False
        self.timer = self.tick
        self.command_results = []
        self.folder_picker = None
        self._mirror_progress = None
        self.history_clear_job = None
        self.history_transport_cleanup = []
        self.expression_preview=pose_preview.Preview()
        try:
            if self.workspace_problem:
                raise OSError(self.workspace_problem)
            if remembered:
                project.stat()
                if not project.is_dir():
                    raise NotADirectoryError(f'作業フォルダがディレクトリではありません: {project}')
            if project and not explicit_root:
                character = project_memory.last_character(project)
                root = project_memory.output_root(project, character)
            self.store = web_state.Workspace(root, initial)
            self.config.update(workFolder=str(project) if project else '', outputRoot=str(self.store.root), characterName=character)
            self.initialize_store(context, p)
            self.store.save()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            if explicit_root:
                raise
            self.workspace_problem = ('前回の作業フォルダが見つかりません。' if remembered and isinstance(exc, FileNotFoundError)
                                      else f'作業フォルダを開けません: {exc}')
            initial.update(datasetPath='', neutralPath='', captureReport='',
                           sculptJob='', rigJob='', previewExpression=False)
            self.store = web_state.Workspace(root, initial, read_only=True)
            self.refresh_meshes(context)
        self.start_model_catalog()
        self.publish(context)
        self.url = self.transport.start()
        self.remember_project()

    @property
    def has_loopcut(self):
        # Detect the host once, but don't import a disabled add-on during polling.
        return self.catalog_source == 'loopcut' and sys.modules.get('loopcut') is not None

    def restore_execution_mode(self):
        # A Loopcut host can also run MCP. Keep an explicit MCP selection.
        if not self.has_loopcut:
            self.config['executionMode'] = 'codex'
        elif self.config.get('executionMode') not in ('loopcut', 'codex'):
            self.config['executionMode'] = 'loopcut'

    def initialize_store(self, context, props):
        self.config.setdefault('captureTextures', props.capture_textures)
        self.config.setdefault('captureLighting', props.capture_lighting)
        self.restore_execution_mode()
        self.config['autoResumeAfterCredits'] = self.config.get('autoResumeAfterCredits') is True
        self.config.setdefault('sculptSymmetry', False)
        self.config.setdefault('useBlenderSkill', True)
        self.config.setdefault('previewExpression', False)
        self.config.setdefault('sculptSymmetryDirection', 'LEFT_TO_RIGHT')
        self.config.setdefault('sculptSymmetryPairs', {})
        for key in ('historyClear','shapeReload','qualityProgress'):
            previous=self.store.data.get(key)
            if previous and previous.get('status')=='running':
                previous.update(status='failed',error='前回の独立確認は終了確認できません。「造形を再開」で再開してください' if key=='qualityProgress' else '前回の処理は終了確認できません。一覧を再読み込みしてください')
        self.sanitize_project_files()
        self.load_dataset()
        self.import_history()
        self.store.unify_weights()
        shape_revisions.import_jobs(context.scene,self.store.data['jobs'])
        job_retention.remove_archived_backup_scenes(self.store.root)
        self.finish_discarded_jobs()
        self.refresh_meshes(context, initial=not bool(self.config.get('workFolder')))
        self.store.log('Facial Forge '+core.VERSION+' — HTML workspace。画像生成と造形は明示操作で開始します。')

    @property
    def config(self):
        return self.store.data['config']

    def busy(self):
        return bool(self.ue_job or self.native_job or self.rig_job or self.history_clear_job or self.thread or self.pending or self.active_dot_run() or native_loopcut.active() or codex_sculpt.active() or addon().settings().running or (self.store.data.get('sculptBatch') or {}).get('status') in ('running','stopping'))

    def idle(self):
        native_busy=False
        if self.has_loopcut:
            from loopcut import state
            native_busy=state.session()['busy']
        if self.busy() or native_busy:
            raise ValueError('実行中の処理が終了してから操作してください')

    def context_scope(self):
        if self.window and any(w == self.window for w in bpy.context.window_manager.windows):
            return bpy.context.temp_override(window=self.window)
        return nullcontext()

    def scene_check(self, context):
        if self.character_scene is None:
            raise ValueError('キャラ切り替え後の対象を確認してください')
        if self.scene_identity(context) != self.character_scene and self.config.get('workFolder'):
            raise ValueError('開いている .blend またはシーンが変わりました。対象を確認してください')
        if context.scene.name != self.scene:
            raise ValueError('シーンが変わりました。一覧を再読み込みして対象を確認してください')

    @staticmethod
    def scene_identity(context):
        return (bpy.data.filepath, context.scene.name)

    def dataset_manifest(self):
        value=self.config.get('datasetPath','')
        if not value and self.config.get('workFolder'):
            common=Path(self.config['workFolder'])/'ARKit-FacialReferenceSet'/'manifest.json'
            if common.is_file():
                return common
        if not value:
            return None
        path=Path(value)
        return path if path.name=='manifest.json' else path/'manifest.json'

    def dataset_warning(self):
        manifest=self.dataset_manifest()
        if manifest is None and not self.store.data['poses']:
            return ''
        try:
            if manifest and manifest.is_file():
                return ''
        except OSError:
            pass
        return '参照セットの manifest.json を開けません。保存済みの表情・承認・造形設定を保持しています。「Setting / 撮影・入力」で参照セットを指定し直してください。'

    def dataset_recovery_target(self):
        if self.store.read_only or not self.store.data['poses']:
            return None
        manifest=self.dataset_manifest()
        if manifest is None and self.config.get('workFolder'):
            manifest=Path(self.config['workFolder'])/'ARKit-FacialReferenceSet'/'manifest.json'
        try:
            if manifest and manifest.parent.is_dir() and not manifest.exists():
                return manifest
        except OSError:
            pass
        return None

    def restore_dataset_index(self):
        self.idle()
        manifest=self.dataset_recovery_target()
        if manifest is None:
            raise ValueError('復元できる参照セットがありません。参照セットを指定し直してください')
        root=manifest.parent.resolve()
        pose_ids=['Neutral', *self.store.data['poses']]
        if len(set(pose_ids))!=len(pose_ids) or any(not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,79}',pose) for pose in pose_ids):
            raise ValueError('保存済みの表情IDが不正です')
        poses=[]
        for pose in pose_ids:
            record_path=(root/'poses'/pose/'pose.json').resolve()
            if not record_path.is_relative_to(root):
                raise ValueError('参照セット外の表情記録は使えません: '+pose)
            try:
                record=json.loads(record_path.read_text(encoding='utf-8'))
                images=record['images']
                if (record.get('pose_id',pose)!=pose or not isinstance(record['arkit_coefficients'],dict)
                        or len(images)!=len(web_state.ANGLES)
                        or {image['angle'] for image in images}!=set(web_state.ANGLES)):
                    raise ValueError('表情記録に必要な係数または5方向の記録が揃っていません')
                for image in images:
                    path=(root/image['path']).resolve()
                    if not path.is_relative_to(root) or path.suffix.lower()!='.png':
                        raise ValueError('参照セット内のPNGを指定してください: '+image['angle'])
                    if not path.is_file() or weights_core.sha(path)!=image['sha256']:
                        raise ValueError('画像が見つからないか、記録と一致しません: '+image['angle'])
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                raise ValueError(pose+' の参照データを確認できません: '+str(exc)) from exc
            poses.append(dict(pose_id=pose, record=record_path.relative_to(root).as_posix()))
        index=json.dumps(dict(angle_order=list(web_state.ANGLES), poses=poses), ensure_ascii=False, indent=2)
        manifest=root/manifest.name
        stream=manifest.open('x', encoding='utf-8')
        try:
            with stream:
                stream.write(index+'\n')
        except OSError:
            manifest.unlink(missing_ok=True)
            raise
        self.config['datasetPath']=str(root)
        self.store.log('元の参照データから manifest.json を復元しました')

    def load_dataset(self):
        manifest_path=self.dataset_manifest()
        if manifest_path is None:
            return
        try:
            manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        except (FileNotFoundError, NotADirectoryError):
            return
        if set(manifest['angle_order']) != set(web_state.ANGLES):
            raise ValueError('5方向のデータセットが必要です')
        poses = [p['pose_id'] for p in manifest['poses'] if p['pose_id'] != 'Neutral']
        if len(set(poses))!=len(poses) or any(not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,79}',pose) for pose in poses):
            raise ValueError('重複または不正な表情IDがあります')
        if self.config.get('datasetPath'):
            self.config['datasetPath'] = str(manifest_path.parent.resolve())
        self.store.data['poses'] = poses
        if self.store.data['selected'] not in ['Neutral'] + poses:
            self.store.data['selected'] = 'Neutral'
        self.config.setdefault('sculptMirrorPoses',model_symmetry.flags(self.store.data))

    def poll_ue_capture(self):
        job = self.ue_job
        if job is None or job.thread.is_alive() or job.progress['status'] == 'awaiting_selection':
            return
        self.ue_job = None
        self.ue_progress = job.progress
        if job.error:
            self.store.log('UE撮影: '+job.error)
            return
        previous = copy.deepcopy(self.store.data)
        try:
            self.config['datasetPath'] = str(job.folder)
            self.load_dataset()
            self.store.log(f'UEの{len(job.poses)}ポーズを撮影・読み込みしました: {job.folder}')
            self.store.save()
        except Exception as exc:
            self.store.data = previous
            self.ue_progress = {**job.progress, 'status':'failed', 'error':str(exc)}
            self.store.log('UE表情セットの読み込み: '+str(exc))

    def import_history(self):
        """No generation: import saved versions bound to the current Neutral folder only."""
        if self.dataset_manifest() is None or self.dataset_warning():
            return
        root = self.store.root
        neutral = Path(self.config.get('neutralPath') or '.').resolve()
        for path, report in core.saved_image_reports(root):
            c = report.get('context') or {}
            pose, angle = c.get('pose_id'), c.get('angle')
            if pose not in self.store.data['poses'] or angle not in web_state.ANGLES:
                continue
            refs = report.get('references') or []
            try:
                # Regeneration lineage points back to the initial character input.
                origin = report
                if c.get('neutral_dir'):
                    if Path(c['neutral_dir']).resolve()!=neutral:
                        continue
                elif report.get('regeneration'):
                    origin = json.loads(Path(report['regeneration']['original_report']).read_text(encoding='utf-8'))
                    refs = origin.get('references') or []
                if not c.get('neutral_dir') and (len(refs) < 3 or Path(refs[2]['source']).resolve().parent != neutral):
                    continue
                image = Path(report['image_path'])
                if not image.is_file() or weights_core.sha(image) != report['image_sha256']:
                    continue
                existing = self.store.profile(pose)['views'][angle]
                self.store.add_version(pose, angle, dict(id=str(path.resolve()), report=str(path.resolve()),
                    image=str(image), sha256=report['image_sha256'], neutral_dir=str(neutral),
                    capture_report=c.get('target_capture_report') or self.capture_binding(neutral),
                    revision=(report.get('regeneration') or {}).get('revision', 0),
                    created=report.get('started_at_utc', ''), mirrored=False), select=not existing['selected'])
            except (OSError, KeyError, ValueError):
                continue
        # Readable selections also support a folder copied without workspace.json.
        for pose in self.store.data['poses']:
            folder=root/'web-generation'/pose
            if not folder.is_dir():continue
            try:selection=json.loads((folder/'pose.json').read_text(encoding='utf-8'))
            except (OSError,ValueError):selection={}
            for angle in web_state.ANGLES:
                if self.store.selected(pose,angle):continue
                info=selection.get('images',{}).get(angle,{})
                image=Path(info.get('history','')) if info.get('history') else folder/(angle+'.png')
                if not image.is_file():image=folder/(angle+'.png')
                if not image.is_file():continue
                sha=weights_core.sha(image)
                if info.get('sha256') and info['sha256']!=sha:continue
                self.store.add_version(pose,angle,dict(id='folder:'+str(image.resolve()),image=str(image.resolve()),sha256=sha,
                    report=str(folder/'pose.json'),neutral_dir=self.config.get('neutralPath',''),capture_report=self.config.get('captureReport',''),
                    imported_from_folder=True))
        # Restore the exact user-approved historical set only on first import.
        approval = root/'facial-jawOpen/approval.json'
        if approval.exists() and not self.store.data.get('legacy_imported'):
            try:
                _, record = weights_core.read_approval(approval)
                if Path(record['target_capture_report']).parent.resolve() == neutral:
                    for a, v in record['views'].items():
                        versions = self.store.profile(record['pose_id'])['views'][a]['versions']
                        version = next((x for x in versions if x['sha256'] == v['sha256']), None)
                        if not version:
                            raise ValueError('承認対象版が見つかりません')
                    for a, v in record['views'].items():
                        row = self.store.profile(record['pose_id'])['views'][a]
                        row['selected'] = next(x['id'] for x in row['versions'] if x['sha256'] == v['sha256'])
                        row['status'] = 'approved'
                    self.store.data['approvals'][record['pose_id']] = str(approval)
                    profiles = sorted((root/'reference-weights').glob('*/weights.json'))
                    for path in reversed(profiles):
                        profile = weights_core.load_profile(path)
                        if profile['approval_path'] == str(approval.resolve()):
                            target = self.store.profile(profile['pose_id'])
                            target['memo'] = profile['expression_memo']
                            for a, v in profile['views'].items():
                                value=web_state.legacy_weight(a,v['priority'],v['shape_strictness'])
                                target['views'][a].update(weight=value,priority=value,strictness=value,memo=v['memo'])
                            self.store.data['profiles'][profile['pose_id']] = str(path)
                            break
            except (OSError, ValueError, KeyError) as exc:
                self.store.log('過去の承認読込: ' + str(exc))
            self.store.data['legacy_imported'] = True

    def capture_binding(self, neutral):
        path = Path(neutral)/'capture.json'
        if path.exists():
            record = json.loads(path.read_text(encoding='utf-8'))
            if record.get('status') == 'passed' and record.get('scope') == 'five_angles':
                return str(path.resolve())
        return ''

    def set_work_folder(self, context, value, character=None):
        self.idle()
        if not isinstance(value, str) or not value.strip():
            raise ValueError('作業フォルダのフルパスを指定してください')
        folder = Path(value.strip()).expanduser()
        if not folder.is_absolute():
            raise ValueError('作業フォルダはフルパスで指定してください')
        folder = folder.resolve()
        if character is None:
            character = (self.config['characterName'] if str(folder)==self.config.get('workFolder')
                         else project_memory.last_character(folder))
        root = project_memory.output_root(folder, character)
        if root == self.store.root:
            if not self.store.read_only:
                self.remember_project();return
        folder.mkdir(parents=True, exist_ok=True)
        initial = copy.deepcopy(self.config)
        # A new project starts with settings, not another project's approvals or captures.
        initial.update(workFolder=str(folder), outputRoot=str(root), datasetPath='', characterName=character,
                       neutralPath='',captureReport='',previewFraming=None,sculptJob='',rigJob='',activeOperation='sculpt',baseline='',baselineSha='',
                       overallMemo='',generationNote='',captureTargets=[],meshTargets=[],capturePrimary='',deformPrimary='',
                       sculptSymmetry=False,sculptSymmetryPairs={},sculptMirrorPoses={},autoResumeAfterCredits=False)
        candidate = web_state.Workspace(root, initial)
        candidate.data['config']={**initial,**candidate.data['config']}
        candidate.data['config'].update(workFolder=str(folder),outputRoot=str(root),characterName=character)
        front_preview.close(self)
        self.clear_expression_preview()
        previous = self.store
        self.store = candidate
        self.config['autoResumeAfterCredits']=self.config.get('autoResumeAfterCredits') is True
        self.restore_execution_mode()
        try:
            self.sanitize_project_files()
            self.load_dataset()
            self.import_history()
            self.refresh_meshes(context)
            self.store.log('作業フォルダ: '+str(folder))
            self.store.save()
            if previous.dirty:
                previous.save()
        except Exception:
            self.store = previous
            raise
        self._mirror_progress=None
        p=addon().settings()
        p.output_root=str(root)
        p.native_sculpt_job=self.config.get('sculptJob','')
        p.rig_job=self.config.get('rigJob','')
        for key in ('deform_status','native_status','native_report','native_chat_export','weight_profile','weight_workspace_profile','weight_expression_memo','weight_handoff','handoff_prompt','sculpt_mirror','sculpt_revision_profile'):
            setattr(p,key,'')
        p.weight_angles.clear()
        self.workspace_problem = ''
        self.character_scene = None
        self.character_scope = uuid4().hex
        self.usage_due = True
        self.finish_discarded_jobs()
        self.remember_project()

    def remember_project(self):
        if not self.store.read_only and self.config.get('workFolder'):
            folder=Path(self.config['workFolder'])
            try:
                project_memory.write_project(folder, self.config['characterName'])
                if self.use_project_memory:
                    project_memory.save(folder)
            except (OSError, ValueError) as exc:self.store.log('作業フォルダの記憶に失敗: '+str(exc))

    def sanitize_project_files(self):
        c=self.config;data=self.store.data
        if not c.get('neutralPath') or not Path(c['neutralPath']).is_dir():
            c['neutralPath']=''
            captures=sorted((self.store.root/'captures').glob('*/capture.json'),key=lambda path:path.stat().st_mtime,reverse=True)
            if captures:c.update(neutralPath=str(captures[0].parent),captureReport=str(captures[0]))
        if not c.get('captureReport') or not Path(c['captureReport']).is_file():c['captureReport']=''
        c.pop('previewReport',None)
        data.pop('capturePreview',None)
        legacy_preview = c.pop('previewSignature', '')
        if not isinstance(c.get('previewFraming'), dict):
            c['previewFraming'] = {} if re.fullmatch(r'[0-9a-f]{64}', str(legacy_preview)) else None
        if not c.get('sculptJob') or not (Path(c['sculptJob'])/'sculpt.json').is_file():
            c['sculptJob']=''
            for key in ('sculptBatch','creditRecovery','sculptResult','checkpoint','chat','sculptPreflight','sculptBatchPreflight'):
                if key=='creditRecovery' and c.get('activeOperation')=='rig':continue
                data.pop(key,None)
        if not c.get('rigJob') or not (Path(c['rigJob'])/'rig.json').is_file():
            c['rigJob']='';data.pop('rigResult',None)
        for pose,profile in data['reviews'].items():
            missing=False
            for row in profile.get('views',{}).values():
                row['versions']=[v for v in row.get('versions',[]) if v.get('image') and Path(v['image']).is_file()]
                if not any(v['id']==row.get('selected') for v in row['versions']):
                    row.update(selected='',status='pending');missing=True
            if missing:data['approvals'].pop(pose,None);data['profiles'].pop(pose,None)
        for pose,path in list(data['approvals'].items()):
            if not Path(path).is_file():
                data['approvals'].pop(pose,None);data['profiles'].pop(pose,None)
                for row in data['reviews'].get(pose,{}).get('views',{}).values():
                    if row['status']=='approved':row['status']='pending'
        data['profiles'] = {pose: path for pose, path in data['profiles'].items()
                            if not Path(path).is_relative_to(self.store.path.parent/'weights')}
        data['jobs']=[job for job in data['jobs'] if job.get('operation') != 'difference'
                      and job.get('report') and Path(job['report']).is_file()]
        if not any(row.get('versions') for profile in data['reviews'].values() for row in profile.get('views',{}).values()):
            data.pop('generationProgress',None);data.pop('mirrorResult',None)
        for key,filekey in (('handoffPrompt','handoffPath'),):
            if not data.get(filekey) or not Path(data[filekey]).is_file():data.pop(key,None);data.pop(filekey,None)
        data.pop('weightsExport',None)

    def reset_modeling_instructions(self):
        self.idle()
        self.config['overallMemo']=''
        for pose in self.store.data['poses']:
            profile=self.store.profile(pose)
            profile.update(memo='',revisionPrompt='')
            for angle,row in profile['views'].items():
                value=weights_core.DEFAULTS[angle][0]
                row.update(weight=value,priority=value,strictness=value,memo='')
        self.store.data['profiles']={}
        for key in ('weightsExport','handoffPrompt','handoffPath','sculptPreflight','sculptBatchPreflight'):
            self.store.data.pop(key,None)
        batch=self.store.data.get('sculptBatch')
        if batch and batch.get('status') in ('stopped','interrupted'):batch['status']='superseded'
        self.store.data['creditRecovery']=dict(status='blocked',job=self.config.get('sculptJob',''),message='造形指示を初期化しました。内容を確認して手動で造形を開始してください')
        p=addon().settings()
        if p.deform_instructions:p.deform_instructions.clear()
        p.weight_angles.clear()
        for key in ('weight_profile','weight_workspace_profile','weight_expression_memo','weight_handoff','handoff_prompt'):setattr(p,key,'')
        self.store.log('全表情の造形指示を初期化：ウエイトを正面100・斜め25・側面50へ戻し、造形用追加プロンプトと角度メモを消去')
        self.store.dirty=True

    def pick_work_folder(self):
        self.idle()
        if self.folder_picker:
            raise ValueError('フォルダ選択ダイアログは既に開いています')
        if sys.platform == 'darwin':
            script = '''try
    return POSIX path of (choose folder with prompt "Facial Forge の作業フォルダを選択")
on error number -128
    return ""
end try'''
            self.folder_picker = subprocess.Popen(['/usr/bin/osascript', '-e', script],
                                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            return
        if os.name != 'nt':
            raise ValueError('この環境ではフルパスを入力してください')
        # A separate process keeps Blender's main thread and the browser responsive.
        python = Path(bpy.app.binary_path).parent / f'{bpy.app.version[0]}.{bpy.app.version[1]}' / 'python/bin/python.exe'
        if not python.is_file():
            raise ValueError('Loopcut同梱Pythonが見つかりません。フルパスを入力してください')
        self.folder_picker = subprocess.Popen([str(python),str(Path(__file__).with_name('folder_picker.py')),
            self.config.get('workFolder','')],stdout=subprocess.PIPE,stderr=subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW)

    def poll_folder_picker(self, context):
        if self.folder_picker and self.folder_picker.poll() is not None:
            process, self.folder_picker = self.folder_picker, None
            output, error = process.communicate()
            if process.returncode:
                raise ValueError('フォルダ選択に失敗しました: '+error.decode('utf-8',errors='replace')[-1000:])
            value = output.decode('utf-8-sig').strip()
            if value:
                self.set_work_folder(context,value)

    def refresh_meshes(self, context, initial=False):
        c = self.config
        meshes = [o for o in context.scene.objects if o.type == 'MESH']
        if initial and not c['captureTargets'] and not c['meshTargets']:
            chosen = [o.name for o in meshes if o.select_get()]
            c['captureTargets'] = chosen
            c['meshTargets'] = chosen
        self.scene = context.scene.name
        self.meshes = [dict(name=o.name, type=o.type,
                      group=o.users_collection[0].name if o.users_collection else 'Scene')
                       for o in sorted(meshes, key=lambda x:x.name)]

    def sync_meshes(self, context):
        # Compare the scene and mesh identities without evaluating their geometry.
        snapshot = (context.scene.as_pointer(), context.scene.name, tuple(
            (obj.as_pointer(), obj.data.as_pointer(), obj.name, tuple(c.name for c in obj.users_collection))
            for obj in context.scene.objects if obj.type == 'MESH'))
        if snapshot != self.mesh_snapshot:
            if self.mesh_snapshot is not None and self.mesh_snapshot[:2] != snapshot[:2]:
                self.character_scene = None
            self.mesh_snapshot = snapshot
            self.clear_expression_preview()
            self.refresh_meshes(context)

    def clear_expression_preview(self):
        self.expression_preview.restore()
        self.preview_selection = None
        self.store.data.pop('expressionPreview', None)

    def sync_expression_preview(self, context):
        if not self.config.get('previewExpression') or self.busy() or front_preview.is_open(self):
            return
        selection = self.expression_preview.selection(context, self.store.data)
        signature = (self.store.data['selected'], selection)
        if signature != self.preview_selection:
            self.store.data['expressionPreview'] = self.expression_preview.apply(context, self.store.data, selection)
            self.preview_selection = signature

    def apply(self, context):
        self.scene_check(context)
        if self.store.read_only:raise ValueError(self.workspace_problem)
        p, c = addon().settings(), self.config
        core.modeling_route = c['executionMode']
        p.output_root = str(self.store.root)
        p.codex_binary = self.codex_path
        for prop, key in [('target_neutral_dir','neutralPath'), ('model_mode','modelMode'),
                          ('manual_model','manualModel'), ('manual_effort','manualEffort'),
                          ('capture_primary','capturePrimary'), ('deform_primary','deformPrimary'),
                          ('capture_forward','captureForward'), ('capture_scale','captureScale'),
                          ('capture_offset_x','captureOffsetX'), ('capture_offset_z','captureOffsetZ'),
                          ('capture_resolution','neutralResolution'), ('capture_last_report','captureReport'),
                          ('capture_textures','captureTextures'),('capture_lighting','captureLighting'),
                          ('rig_job','rigJob'),
                          ('use_blender_skill','useBlenderSkill'),
                          ('native_sculpt_job','sculptJob')]:
            if key in c:
                setattr(p, prop, c[key])
        manifest=self.dataset_manifest()
        p.reference_root=str(manifest.parent) if manifest else ''
        framing = c.get('previewFraming')
        p.capture_preview_framing = json.dumps(framing) if framing is not None else ''
        for rows, key in [(p.capture_objects, 'captureTargets'), (p.deform_objects, 'meshTargets')]:
            rows.clear()
            for name in c[key]:
                row = rows.add()
                row.name, row.include = name, True
        if p.deform_instructions is None:
            p.deform_instructions = bpy.data.texts.new('FacialForge_造形追加指示')
        if p.deform_instructions.as_string() != c.get('overallMemo', ''):
            p.deform_instructions.clear()
            p.deform_instructions.write(c.get('overallMemo', ''))
        return p

    def open_capture_preview(self, context):
        self.idle()
        if context.window != self.window:
            raise ValueError('Facial Forgeを開いたBlenderウィンドウから操作してください')
        front_preview.open(context, self.apply(context), self)

    def confirm_capture_preview(self, context, framing):
        self.idle()
        p = self.apply(context)
        look = framing['appearance_settings']
        values = dict(captureScale=framing['scale_multiplier'], captureOffsetX=framing['offset_x'],
                      captureOffsetZ=framing['offset_z'], captureTextures=look['textures'],
                      captureLighting=look['lighting'], previewFraming=framing)
        previous = {key: self.config[key] for key in values}
        self.config.update(values)
        try:
            self.store.save()
        except OSError:
            self.config.update(previous)
            raise
        p.capture_scale = values['captureScale']
        p.capture_offset_x = values['captureOffsetX']
        p.capture_offset_z = values['captureOffsetZ']
        p.capture_textures = values['captureTextures']
        p.capture_lighting = values['captureLighting']
        p.capture_preview_framing = json.dumps(framing)

    def edit(self, command):
        """Allowlisted, bounded data; never accept arbitrary bpy properties or code."""
        c = self.config
        patch = command.get('config', {})
        if not isinstance(patch, dict):
            raise ValueError('config形式が不正です')
        if self.busy() and patch:
            raise ValueError('実行中は入力・対象設定を固定します')
        for key in ('useBlenderSkill','previewExpression'):
            if key in patch:
                if type(patch[key]) is not bool:raise ValueError(key+' はON/OFFで指定してください')
                c[key]=patch[key]
        strings = ['datasetPath','neutralPath','generationNote','overallMemo',
                   'capturePrimary','deformPrimary','captureForward','modelMode','manualModel','manualEffort',
                   'imageModelMode','imageManualModel','imageManualEffort','executionMode']
        for key in ('modelMode', 'imageModelMode'):
            modes = ('AUTO', 'MANUAL', 'DOT') if key == 'imageModelMode' else ('AUTO', 'MANUAL')
            if key in patch and patch[key] not in modes:
                raise ValueError('この設定では指定されたモードを選択できません')
        for key in ('manualEffort', 'imageManualEffort'):
            if key in patch and patch[key] not in core.MODEL_EFFORTS:
                raise ValueError('未対応の推論強度です')
        if 'executionMode' in patch:
            if patch['executionMode'] not in ('loopcut','codex'):
                raise ValueError('未知の実行先です')
            if patch['executionMode']=='loopcut' and not self.has_loopcut:
                raise ValueError('通常のBlenderではLoopcut標準Astra経路を選択できません')
        for key in strings:
            if key in patch:
                if not isinstance(patch[key], str) or len(patch[key]) > 100_000:
                    raise ValueError('入力値が不正: ' + key)
                c[key] = patch[key]
        for key in ['captureTargets','meshTargets']:
            if key in patch:
                if not isinstance(patch[key], list) or any(not isinstance(x,str) for x in patch[key]):
                    raise ValueError('対象一覧が不正です')
                c[key] = list(dict.fromkeys(patch[key]))
        for key, lo, hi in [('captureScale',.1,10),('captureOffsetX',-2,2),('captureOffsetZ',-2,2),('neutralResolution',128,4096)]:
            if key in patch:
                value = float(patch[key])
                if not lo <= value <= hi:
                    raise ValueError('撮影値が範囲外: ' + key)
                c[key] = int(value) if key == 'neutralResolution' else value
        if 'symmetry' in patch:
            c['symmetry'] = patch['symmetry'] is True
        if 'captureTextures' in patch:
            if type(patch['captureTextures']) is not bool:raise ValueError('テクスチャ表示はON/OFFで指定してください')
            c['captureTextures']=patch['captureTextures']
        if 'captureLighting' in patch:
            lighting = patch['captureLighting']
            if not isinstance(lighting, str) or lighting not in capture.LIGHTING_LABELS:
                raise ValueError('撮影ライティングが不正です')
            c['captureLighting'] = lighting
        if 'sculptSymmetry' in patch:
            if type(patch['sculptSymmetry']) is not bool:raise ValueError('左右対称モードはON/OFFで指定してください')
            c['sculptSymmetry']=patch['sculptSymmetry'];c['sculptSymmetryPairs']={}
        if 'sculptSymmetryDirection' in patch:
            if patch['sculptSymmetryDirection'] not in ('LEFT_TO_RIGHT','RIGHT_TO_LEFT'):raise ValueError('左右対称の方向が不正です')
            c['sculptSymmetryDirection']=patch['sculptSymmetryDirection']
        if 'sculptSymmetryPairs' in patch:
            pairs=patch['sculptSymmetryPairs']
            if not isinstance(pairs,dict) or any(not model_symmetry.pair(self.store.data['poses'],key) or not key.endswith('Left') or type(value) is not bool for key,value in pairs.items()):raise ValueError('表情別の左右対称設定が不正です')
            c['sculptSymmetryPairs']=dict(pairs)
        if any(key in patch for key in ('sculptSymmetry','sculptSymmetryDirection','sculptSymmetryPairs')):
            c.pop('sculptMirrorPoses',None)
            c['sculptMirrorPoses']=model_symmetry.flags(self.store.data)
        if 'sculptMirrorPoses' in patch:
            flags=patch['sculptMirrorPoses']
            if not isinstance(flags,dict) or any(not model_symmetry.pair(self.store.data['poses'],key) or type(value) is not bool for key,value in flags.items()):raise ValueError('表情別のミラー指定が不正です')
            c['sculptMirrorPoses']=dict(flags)
        if 'tileGeneration' in patch:
            c['tileGeneration'] = patch['tileGeneration'] is True
        if 'selected' in command:
            if command['selected'] not in ['Neutral'] + self.store.data['poses']:
                raise ValueError('未知の表情')
            self.store.data['selected'] = command['selected']
        if 'profile' in command:
            if self.busy():
                raise ValueError('実行中はレビュー設定を固定します')
            pose = command.get('pose', self.store.data['selected'])
            current = self.store.profile(pose)
            edit = command['profile']
            feedback = str(edit.get('feedback', current['feedback']))[:100_000]
            if feedback != current['feedback'] and feedback.strip():
                for row in current['views'].values():
                    if row['status'] == 'approved':
                        row['status'] = 'feedback'
                self.store.invalidate(pose)
            current['feedback'] = feedback
            current['memo'] = str(edit.get('memo', current['memo']))[:100_000]
            current['revisionPrompt']=str(edit.get('revisionPrompt',current.get('revisionPrompt','')))[:100000]
            current['revisionSource']=str(edit.get('revisionSource',current.get('revisionSource','')))[:300]
            for a, row in edit.get('views', {}).items():
                if a not in web_state.ANGLES:
                    raise ValueError('未知のアングル')
                target = current['views'][a]
                for key in ['feedback','memo']:
                    if key in row:
                        value = str(row[key])[:100_000]
                        if key == 'feedback' and value != target[key] and target['status'] == 'approved':
                            target['status'] = 'feedback'
                            self.store.invalidate(pose)
                        target[key] = value
                if any(key in row for key in ('weight','priority','strictness')):
                    value=row.get('priority',row.get('weight',row.get('strictness')))
                    if type(value) is not int or not 0<=value<=100:raise ValueError('ウエイトは0〜100の整数です')
                    target.update(weight=value,priority=value,strictness=value)
            self.store.data['profiles'].pop(pose, None)
        self.store.dirty = True

    def refresh_usage_if_due(self):
        # Defer until a previous metadata read finishes, including when the binary changes.
        usage_status.poll()
        if not self.usage_due:
            return
        worker = usage_status._worker
        if worker and worker.is_alive():
            return
        p = addon().settings()
        p.codex_binary = self.codex_path
        p.output_root = str(self.store.root)
        # Keep the last successful values visible while a metadata read is pending.
        usage_status.refresh(p,route=self.config['executionMode'])
        self.usage_due = False

    def start_model_catalog(self):
        for route in dict.fromkeys((self.catalog_source, 'codex')):
            self.catalog_status[route] = 'loading'
            threading.Thread(target=self.fetch_model_catalog, args=(route,self.codex_path), daemon=True).start()

    def collect_model_catalog(self):
        while not self.catalog_updates.empty():
            route, rows, error = self.catalog_updates.get_nowait()
            core.model_catalogs[route] = rows
            self.catalog_status[route] = 'ready' if rows else 'unavailable'
            if not rows:
                self.store.log(f'{route} のモデル一覧を取得できません: {error}')

    def fetch_model_catalog(self, route, key):
        rows = []
        error = ''
        try:
            if route == 'loopcut':
                from loopcut import chatgpt_auth
                rows = chatgpt_auth.list_models()
            else:
                if not Path(key).is_file():
                    raise ValueError('Codex実行ファイルが見つかりません')
                with tempfile.TemporaryDirectory(prefix='facial-forge-models-') as folder:
                    probe = core.Probe(key, folder, timeout=15, mode='catalog')
                    probe.run()
                    rows = probe.report.get('available_models', [])
                    error = probe.report.get('error', '')
            rows = core.catalog_rows(rows, route)
        except Exception as exc:
            rows = []
            error = str(exc) or type(exc).__name__
        self.catalog_updates.put((route,rows,error or '利用可能なモデルがありません'))

    def generation(self, command):
        self.idle()
        dot_route = self.config['imageModelMode'] == 'DOT'
        manifest=self.dataset_manifest()
        if manifest is None or self.dataset_warning():
            raise ValueError('参照セットの manifest.json を指定してください')
        dataset=manifest.parent
        poses = command['poses'] if 'poses' in command else [command.get('pose', self.store.data['selected'])]
        batches = None
        if 'batch_ids' in command or command.get('all_batches') is True:
            poses, batches = web_state.batch_selection(self.store.data['poses'],command.get('batch_ids',''),
                command.get('all_batches') is True,self.config['symmetry'])
        angles = command.get('angles', list(web_state.ANGLES))
        if not angles or any(a not in web_state.ANGLES for a in angles):
            raise ValueError('アングル指定が不正です')
        candidates = []
        for pose in dict.fromkeys(poses):
            profile = self.store.profile(pose)
            if self.config['symmetry'] and pose.endswith('Right') and pose[:-5]+'Left' in self.store.data['poses']:
                raise ValueError('対称モードでは左表情を生成し「反転作成」を実行してください: ' + pose)
            wanted=[a for a in dict.fromkeys(angles) if command['action']!='generate' or not self.store.selected(pose,a)]
            if not wanted:
                continue
            common=dict(pose=pose,neutral_dir=str(Path(self.config['neutralPath']).resolve()),
                capture_report=self.capture_binding(self.config['neutralPath']),
                mirror_missing_only=command['action']=='generate',
                model=None if dot_route else core.choose_model(self.config['imageModelMode'],'REFERENCE_IMAGE',
                                        self.config['imageManualModel'],self.config['imageManualEffort']))
            if self.config.get('tileGeneration',True) and len(angles)>1:
                sources={a:core.reference_request(dataset,self.config['neutralPath'],pose,a,
                                                 self.config['generationNote'])[0] for a in web_state.ANGLES}
                candidates.append(dict(common,kind='tile',angle='tile',angles=wanted,sources=sources,
                    note=self.config['generationNote'],feedback=profile['feedback'] if command['action']=='regenerate' else '',
                    angle_feedback={a:profile['views'][a]['feedback'] for a in wanted} if command['action']=='regenerate' else {}))
            else:
                for angle in wanted:
                    regeneration=None
                    if command['action']=='regenerate':
                        feedback='\n'.join(x for x in [profile['feedback'],profile['views'][angle]['feedback']] if x.strip())
                        refs,prompt,regeneration=core.current_regeneration_request(dataset,
                            self.config['neutralPath'],pose,angle,feedback,self.config['generationNote'],self.store.selected(pose,angle))
                    else:
                        refs,prompt=core.reference_request(dataset,self.config['neutralPath'],pose,angle,self.config['generationNote'])
                    candidates.append(dict(common,kind='single',angle=angle,angles=[angle],references=refs,prompt=prompt,regeneration=regeneration))
        if candidates and not dot_route and not Path(self.codex_path or '').is_file():
            raise ValueError('Codexを自動検出できません。インストール後に再検出してください')
        if candidates and dot_route:
            self.dot_sender()
        mirrored = 0
        if command['action']=='generate' and self.config['symmetry'] and (dot_route or command.get('all_batches') is True):
            for left in poses if dot_route else self.store.data['poses']:
                if not left.endswith('Left') or left[:-4]+'Right' not in self.store.data['poses']:
                    continue
                try:
                    self.create_mirror(left, only_missing=True)
                    mirrored += self.store.data['mirrorResult']['created']
                except (ValueError,OSError) as exc:
                    self.store.log(left+' の右側補完は未完了: '+str(exc))
        run = uuid4().hex
        if dot_route and candidates:
            folder = dot_images.export(self, candidates, run)
        else:
            self.pending.extend(candidates)
        progress = self.store.data['generationProgress'] = dict(run=run,total=sum(len(c['angles']) for c in candidates),requests=len(candidates),requests_completed=0,completed=0,failed=0,cancelled=0,
            status='queued' if candidates else 'completed',current=None,stage='',
            batches=batches,mirrored_completed=mirrored,operation=command['action'],started_at=core.datetime.now(core.timezone.utc).isoformat())
        if dot_route and candidates:
            saved_items = [{key:value for key,value in item.items() if key not in
                            ('sources','references','model','note','feedback','angle_feedback')}
                           for item in candidates]
            progress.update(dot_run=run,dot_items=saved_items,stage='dot_waiting',status='running',
                            dot_updated_at=time.time())
            self.store.dirty = True
            self.store.save()
            self.start_dot_dispatch(folder, progress)
        self.store.dirty=True
        if batches is not None:
            self.store.log('対象バッチ: '+','.join(map(str,batches))+' / '+('不足画像だけ生成' if command['action']=='generate' else 'すべて生成（旧版保持）'))
        self.store.log(str(sum(len(c['angles']) for c in candidates))+'方向 / 生成'+str(len(candidates))+'回をキューに登録（旧版を保持）')

    def prepare_tile(self,item,folder):
        neutral=tile_images.pack({a:refs[2]['path'] for a,refs in item['sources'].items()},folder/'neutral.png')
        expression=tile_images.pack({a:refs[1]['path'] for a,refs in item['sources'].items()},folder/'expression.png')
        refs=[dict(path=neutral,role='Target character Neutral 3x2 sheet: preserve THIS identity and all camera framing'),
              dict(path=expression,role='MetaHuman expression 3x2 sheet: transfer only the facial action in each matching cell')]
        prompt=(f"画像1の対象キャラのNeutralタイルを、画像2の表情 {item['pose']} にしてください。"
            '出力は横3列×縦2行、縦横比3:2のタイル画像1枚のみ。1536x1024を目安とし、各セルを同じ大きさの正方形にする。'
            '上段左からfront、left_45、right_45。下段左からleft_90、right_90、空き。'
            'セルの位置・境界を正確に維持し、セル間に枠・隙間・文字・見出しを追加しない。右下は無地のまま。'
            '各セルは同じ方向の入力と対応させ、頭部の向き・画角・カメラ・顔立ち・髪・材質・背景を画像1に合わせる。'
            'MetaHumanの顔立ち・髪を転写せず表情の変化だけを移す。左右はキャラクター本人基準。'
            '\nユーザー補足: '+item['note']+'\n表情全体の修正: '+item['feedback']+
            '\n角度別修正: '+json.dumps(item['angle_feedback'],ensure_ascii=False))
        if item['pose']=='mouthClose':
            prompt+='\nこのmouthClose単体の参照はNeutral相当。存在しない変形を足さない。'
        core.write_json(folder/'layout.json',dict(columns=3,rows=2,cell_size=512,angles=list(web_state.ANGLES),
            blank_cell=5,sources={a:[dict(path=r['path'],sha256=weights_core.sha(r['path'])) for r in entries] for a,entries in item['sources'].items()}))
        return refs,prompt

    def clear_tile_inputs(self):
        temporary, self.tile_inputs = self.tile_inputs, None
        if temporary is not None:
            try:
                temporary.cleanup()
            except OSError as exc:
                self.store.log('タイル準備ファイルの整理に失敗: '+str(exc))

    def collect_images(self,job,report,folder,images=None):
        if images is not None:
            if any(tile_images.png_dimensions(images[angle]) != (512,512) for angle in job['angles']):
                raise ValueError('Dot画像の寸法が不正です')
        elif job['kind']=='tile':
            images=tile_images.split(report['image_path'],folder/'split')
        else:
            normalized=folder/'normalized.png'
            images={job['angle']:tile_images.normalize(report['image_path'],normalized)}
        prepared=[]
        views=self.store.data.get('reviews',{}).get(job['pose'],{}).get('views',{})
        for angle in job['angles']:
            target=self.store.root/'web-generation'/job['pose']/angle/folder.name
            target.mkdir(parents=True, exist_ok=True)
            image=target/(angle+'.png')
            path=target/'report.json'
            content=Path(images[angle]).read_bytes()
            digest=hashlib.sha256(content).hexdigest()
            versions=views.get(angle,{}).get('versions',[])
            registered=next((v for v in versions if v['id']==str(path)),None)
            if registered or path.exists():
                saved=json.loads(path.read_text(encoding='utf-8'))
                if (saved.get('source_image_sha256')!=report['image_sha256']
                        or saved.get('image_sha256')!=digest or weights_core.sha(image)!=digest
                        or (registered and registered['sha256']!=digest)):
                    raise ValueError('保存済みの画像履歴と一致しません: '+angle)
                if registered:
                    continue
            else:
                # A crash may leave an empty folder or a partial, unregistered crop.
                if image.exists() and not content.startswith(image.read_bytes()):
                    raise ValueError('保存先に別の画像があります: '+angle)
                temporary=image.with_suffix('.png.tmp')
                temporary.write_bytes(content)
                temporary.replace(image)
            context=dict(report.get('context') or {},angle=angle)
            child=dict(probe_version=core.VERSION,started_at_utc=report['started_at_utc'],context=context,
                status='ready_to_review',operation='tile_split' if job['kind']=='tile' else 'resize',
                image_saved=True,generation_event_seen=report.get('generation_event_seen',False),
                generation_event_origin='source_generation_report',source_generation_report=str(folder/'report.json'),
                source_image_sha256=report['image_sha256'],image_path=str(image),image_sha256=digest,
                decoded_dimensions=[512,512],regeneration=report.get('regeneration'),prompt=report['prompt'])
            if not path.exists():
                core.write_json(path,child)
            prepared.append((angle,dict(id=str(path),report=str(path),image=str(image),sha256=child['image_sha256'],
                revision=(report.get('regeneration') or {}).get('revision',0),created=report['started_at_utc'],
                mirrored=False,neutral_dir=job['neutral_dir'],capture_report=job['capture_report'],resolution=[512,512])))
        # Select only after every requested crop has been saved successfully.
        if not prepared:
            # The last add_version may have stopped while exporting the selection.
            self.store.export_pose(job['pose'])
        for angle,version in prepared:
            self.store.add_version(job['pose'],angle,version)

    def active_dot_run(self):
        progress = self.store.data.get('generationProgress') or {}
        return progress.get('dot_run') if progress.get('status') in ('running','stopping') else None

    def image_stop_state(self):
        progress = self.store.data.get('generationProgress') or {}
        if self.active_dot_run():
            poses = {item['pose'] for item in progress['dot_items'] if not item.get('result')}
        else:
            poses = {item['pose'] for item in self.pending}
            if self.current and not self.current.get('stop_requested'):
                poses.add(self.current['pose'])
        return dict(run=progress.get('run'), poses=sorted(poses),
                    batch=bool(poses) and progress.get('batches') is not None)

    def stop_images(self, command):
        state = self.image_stop_state()
        scope = command['scope']
        if not state['run'] or command.get('run') != state['run']:
            return
        if scope == 'batch':
            poses = set(state['poses'])
        elif scope == 'pose':
            poses = {command.get('pose')} & set(state['poses'])
        else:
            raise ValueError('画像生成の停止範囲が不正です')
        if not poses:
            return
        progress = self.store.data['generationProgress']
        if self.active_dot_run():
            folder = dot_images.run_folder(self.store.root, progress['dot_run'])
            path = folder/'cancel.request.json'
            previous = dot_images.read(path) if path.exists() else dict(all=False, poses=[])
            dot_images.write(path, dict(run=progress['dot_run'], all=previous['all'] or poses==set(state['poses']),
                                        poses=sorted(poses | set(previous['poses']))))
            for item in progress['dot_items']:
                if not item.get('result') and item['pose'] in poses:
                    item['result'] = 'cancelled'
                    progress['cancelled'] += len(item['angles'])
            if not any(not item.get('result') for item in progress['dot_items']):
                if progress.get('dot_dispatch_stage') == 'not_sent' and not (folder/'webview-attempt.json').exists():
                    progress.update(status='stopped',stage='dot_stopping',current=None)
                else:
                    progress.update(status='stopping',stage='dot_stopping',stop_at=time.time())
        else:
            keep = [item for item in self.pending if item['pose'] not in poses]
            progress['cancelled'] += sum(len(item['angles']) for item in self.pending if item['pose'] in poses)
            self.pending[:] = keep
            if self.thread and self.current['pose'] in poses and not self.current.get('stop_requested'):
                self.current['stop_requested'] = True
                self.probe.stop()
                if not keep:
                    progress['status'] = 'stopping'
            elif not self.thread and not keep:
                progress['status'] = 'stopped'
        self.store.dirty = True

    @staticmethod
    def dot_sender():
        if sys.platform != 'win32':
            raise ValueError('dot経由はWindows x64に対応しています。')
        executable = Path(__file__).with_name('dot_webview') / 'DotSender.exe'
        if not executable.is_file():
            raise ValueError('Dot送信用WebView2ヘルパーが見つかりません。')
        return executable

    def start_dot_dispatch(self, folder, progress):
        dot_images.write(folder/'receiver.json', dict(url=self.url+'api/command'))
        dot_images.write(folder/'webview-result.json', dict(run=folder.name, stage='connecting'))
        self._dot_receiver = (folder.name, self.url)
        profile = Path(os.environ.get('LOCALAPPDATA') or Path.home()) / 'FacialForge' / 'DotWebView2'
        try:
            process = subprocess.Popen(
                [str(self.dot_sender()), str(folder), str(profile)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                env=core.clean_environment(), creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        except OSError as exc:
            progress.update(status='failed',stage='dot_failed',failed=progress['total'])
            self.store.log('Dot送信用WebView2を起動できませんでした。'+str(exc))
        else:
            self._dot_dispatch = (folder.name,process)
            progress.update(stage='dot_waiting', dot_updated_at=time.time())
            progress.pop('dot_dispatch_stage', None)
            progress.pop('dot_guidance', None)
            self.store.log('Dotの受付確認を待っています。')

    def dot_window_action(self, command):
        run = self.active_dot_run()
        if not run or command.get('run') != run:
            return
        progress = self.store.data['generationProgress']
        folder = dot_images.run_folder(self.store.root, run)
        if command['action'] == 'show_dot':
            if progress.get('dot_dispatch_stage') in ('login_required','destination_required','conversation_required'):
                (folder/'webview-show.request').touch()
            return
        if (progress.get('dot_dispatch_stage') != 'not_sent'
                or progress['status'] != 'running'
                or any((folder/name).exists() for name in (
                    'webview-attempt.json','status.json','finished.json','Codex-request.txt'))
                or any(item.get('result') not in (None,'cancelled') for item in progress['dot_items'])
                or not any(not item.get('result') and not dot_images.cancelled(folder,item['pose'])
                           for item in progress['dot_items'])):
            return
        dispatch = getattr(self,'_dot_dispatch',None)
        if dispatch and dispatch[1].poll() is None:
            return
        self.start_dot_dispatch(folder, progress)
        self.store.dirty = True

    def read_dot_status(self, folder, progress):
        dispatch = getattr(self,'_dot_dispatch',None)
        live = dispatch and dispatch[0]==folder.name and dispatch[1].poll() is None
        if dispatch and dispatch[0]==folder.name and not live:
            self._dot_dispatch = None
        result = folder/'webview-result.json'
        if progress['status']=='running' and not (folder/'status.json').exists():
            try:
                receipt = dot_images.read(result) if result.is_file() else {}
            except (OSError, ValueError):
                receipt = {}
            stage = receipt.get('stage') if receipt.get('run') == folder.name else None
            waiting = (None,'connecting','awaiting_setup','login_required','destination_required','conversation_required','sending')
            expired = result.is_file() and time.time()-result.stat().st_mtime > 660
            attempted = (folder/'webview-attempt.json').exists()
            if stage=='cancelled' and not attempted and any(
                    not item.get('result') and not dot_images.cancelled(folder,item['pose'])
                    for item in progress['dot_items']):
                stage='not_sent'
            if not live and stage in waiting and (dispatch or expired or stage is None):
                stage = 'not_sent' if result.is_file() and not attempted else 'unknown'
            if stage and stage != progress.get('dot_dispatch_stage'):
                progress['dot_dispatch_stage'] = stage
                if stage == 'submitted':
                    progress.update(stage='dot_submitted', dot_updated_at=time.time())
                    progress.pop('dot_guidance', None)
                    self.store.log('Dotに依頼文が表示されました。')
                elif stage in ('awaiting_setup','login_required','destination_required','conversation_required'):
                    progress.update(stage='dot_'+stage)
                    self.store.log(receipt.get('detail') or 'Dot画面でログインし、画像生成に使うDotを開いてください。', attention=True)
                elif stage == 'not_sent' and not attempted:
                    progress.update(stage='dot_not_sent')
                    self.store.log('Dotへの依頼は未送信です。「Dotへの依頼を再開」を押してください。', attention=True)
                elif stage in ('connecting','sending'):
                    progress.update(stage='dot_waiting')
                elif stage == 'cancelled':
                    progress.update(stage='dot_failed', status='failed')
                    progress.pop('dot_guidance', None)
                    for item in progress['dot_items']:
                        if not item.get('result'):
                            item['result'] = 'failed'
                            progress['failed'] += len(item['angles'])
                    self.store.log('Dotへ送信する前に終了しました。'+str(receipt.get('detail','')))
                else:
                    progress.update(stage='dot_uncertain')
                    self.store.log('Dotへの送信結果を確認できません。重複を防ぐため再送を保留しています。', attention=True)
                self.store.dirty = True
        status_path = folder/'status.json'
        if not status_path.is_file():
            return
        try:
            status = dot_images.read(status_path)
        except (OSError,ValueError):
            return
        stage = status.get('stage')
        event = status.get('id')
        if status.get('run')!=folder.name or not event or event==progress.get('dot_status_id') or stage not in dot_images.STAGES:
            return
        progress.update(dot_status_id=event,dot_updated_at=time.time())
        if progress['status']=='running':
            progress['stage'] = 'dot_'+stage
        detail = ' '.join(str(status.get('detail','')).split())[:500]
        label = dot_images.STAGES[stage] + (' · '+detail if detail else '')
        self.store.log(label)
        if stage in ('submitted', 'started'):
            progress.pop('dot_guidance',None)
        elif stage=='login_required':
            progress['dot_guidance'] = '専用のDotウィンドウでログインしてください。'
        else:
            progress['dot_guidance'] = '登録済み画像は保持しています。Dotの会話で実行状況を確認してください。'
        if progress.get('dot_guidance'):
            self.store.log(progress['dot_guidance'], attention=True)
        self.store.dirty = True

    def process_dot_images(self, progress):
        now = time.monotonic()
        if now < getattr(self, '_dot_next_scan', 0):
            return
        self._dot_next_scan = now + 1
        run = progress['dot_run']
        folder = dot_images.run_folder(self.store.root, run)
        receiver = folder/'receiver.json'
        endpoint = dict(url=self.url+'api/command')
        if getattr(self, '_dot_receiver', None) != (run,self.url):
            dot_images.write(receiver,endpoint)
            self._dot_receiver = (run,self.url)
        self.read_dot_status(folder,progress)
        if progress['status'] == 'stopping' and not (folder/'webview-attempt.json').exists():
            result = folder/'webview-result.json'
            if result.is_file():
                receipt = dot_images.read(result)
                if receipt.get('run') == run and receipt.get('stage') in ('cancelled', 'not_sent'):
                    progress.update(status='stopped', current=None)
                    progress.pop('dot_guidance', None)
                    self.store.dirty = True
                    return
        finished_path = folder/'finished.json'
        finished = finished_path.exists() and dot_images.read(finished_path).get('run') == run
        for item in progress['dot_items']:
            if item.get('result'):
                continue
            directory = folder/item['dot_id']
            status_path = directory/'status.json'
            if dot_images.cancelled(folder, item['pose']):
                item['result'] = 'cancelled'
                progress['cancelled'] += len(item['angles'])
            elif status_path.exists():
                try:
                    status = dot_images.read(status_path)
                    expected = dict(run=run,id=directory.name,pose=item['pose'],angles=item['angles'],status='completed')
                    if status != expected:
                        raise ValueError('Dotの画像通知が依頼内容と一致しません')
                    source = directory/'source.png'
                    report = dict(started_at_utc=progress['started_at'], prompt=item.get('prompt', ''),
                                  image_sha256=weights_core.sha(source), regeneration=item.get('regeneration'),
                                  context=dict(route='dot',pose_id=item['pose']))
                    core.write_json(directory/'report.json',report)
                    self.collect_images(item,report,directory,
                        {angle:directory/'views'/(angle+'.png') for angle in item['angles']})
                except (OSError,ValueError,KeyError) as exc:
                    if not finished:
                        continue
                    item['result'] = 'failed'
                    progress['failed'] += len(item['angles'])
                    self.store.log('Dot画像の取り込みに失敗: '+str(exc))
                else:
                    item['result'] = 'completed'
                    progress['requests_completed'] += 1
                    progress['completed'] += len(item['angles'])
                    if not progress.get('dot_guidance'):
                        progress['stage'] = 'image_saved'
                    progress['current'] = dict(pose=item['pose'],angle=item['angle'])
                    if (self.config['symmetry'] and item['pose'].endswith('Left')
                            and not any(other['pose']==item['pose'] and other.get('result')!='completed'
                                        for other in progress['dot_items'])
                            and item['pose'][:-4]+'Right' in self.store.data['poses']):
                        try:
                            self.create_mirror(item['pose'],only_missing=item['mirror_missing_only'])
                            progress['mirrored_completed'] += self.store.data['mirrorResult']['created']
                        except (OSError,ValueError) as exc:
                            self.store.log('右表情の反転作成は未完了: '+str(exc))
            elif finished:
                item['result'] = 'failed'
                progress['failed'] += len(item['angles'])
            else:
                continue
            progress['dot_updated_at'] = time.time()
            self.store.dirty = True
        if progress['status']=='running' and time.time()-progress.get('dot_updated_at',time.time()) > 300:
            if progress.get('stage') not in ('dot_unreported','dot_login_required','dot_awaiting_setup','dot_destination_required',
                    'dot_conversation_required','dot_not_sent','dot_uncertain','dot_quota_exhausted','dot_failed'):
                progress['stage'] = 'dot_unreported'
                self.store.log('Dotから5分間進捗報告がありません。内蔵ブラウザーのDot会話で実行状況を確認してください。')
                self.store.dirty = True
        if not any(not item.get('result') for item in progress['dot_items']):
            if progress['cancelled'] and not finished:
                if progress['status']!='stopping':
                    progress.update(status='stopping',stage='dot_stopping',stop_at=time.time())
                    self.store.dirty = True
                if time.time()-progress['stop_at'] < 90:
                    return
                phase = 'stop_unconfirmed'
            else:
                phase = 'stopped' if progress['cancelled'] else 'failed' if progress['failed'] else 'completed'
            progress.update(status=phase,current=None)
            progress.pop('dot_guidance',None)
            self.store.dirty = True

    def process_generation(self):
        progress = self.store.data.get('generationProgress')
        if self.active_dot_run():
            self.process_dot_images(progress)
            return
        if progress and progress.get('status')=='stop_unconfirmed':
            finished = dot_images.run_folder(self.store.root, progress['dot_run'])/'finished.json'
            if finished.exists() and dot_images.read(finished).get('run')==progress['dot_run']:
                progress['status'] = 'stopped'
                self.store.dirty = True
        if self.thread:
            while True:
                try:
                    report = self.probe.updates.get_nowait()
                except queue.Empty:
                    break
                self.current['detail'] = report.get('status')
                if progress:
                    progress['stage'] = report.get('status')
            if self.thread.is_alive():
                return
            # The worker has finished reading the sheets. Its own inputs/ snapshots
            # and the output used to collect image versions are in web-generation.
            self.clear_tile_inputs()
            report = self.probe.report
            job = self.current
            count=len(job['angles'])
            if progress and report.get('turn_status')=='completed':
                progress['requests_completed'] += 1
            processing_error=None
            stopped = job.get('stop_requested')
            saved = report.get('image_saved') and report.get('turn_status')=='completed'
            if saved and not stopped:
                try:
                    self.collect_images(job,report,self.probe.folder)
                except Exception as exc:
                    processing_error='生成画像の分割・解像度合わせに失敗: '+str(exc)
            if stopped:
                job['phase'] = 'cancelled'
                progress['cancelled'] += count
                progress['status'] = 'queued' if self.pending else 'stopped'
            elif saved and not processing_error:
                job['phase'] = 'completed'
                if progress:
                    progress['completed'] += count
                self.store.log(job['pose']+'/'+('5方向タイル' if job['kind']=='tile' else job['angle'])+' 保存済み・承認待ち')
            else:
                job.update(phase='cancelled' if report.get('status')=='cancelled' else 'failed',
                           error=processing_error or report.get('error') or report.get('turn_error') or '画像生成未完了')
                if progress:
                    progress['cancelled'] += sum(len(item['angles']) for item in self.pending) + (count if job['phase']=='cancelled' else 0)
                    progress['failed'] += count if job['phase']=='failed' else 0
                    progress['status'] = 'stopped' if job['phase']=='cancelled' else 'failed'
                    progress['error'] = job['error']
                self.pending.clear()
                self.store.log('画像生成停止: ' + str(job['error']))
            self.thread = self.probe = self.current = None
            addon().settings().running = False
            if progress:
                progress['current'] = None
                if not self.pending and progress['status'] not in ('failed','stopped'):
                    progress['status'] = 'completed' if progress['completed']==progress['total'] else 'stopped'
            if (job['phase']=='completed' and self.config['symmetry'] and job['pose'].endswith('Left')
                    and not any(item['pose']==job['pose'] for item in self.pending)
                    and all(self.store.selected(job['pose'],a) for a in web_state.ANGLES)):
                try:
                    self.create_mirror(job['pose'],only_missing=job.get('mirror_missing_only',False))
                    if progress:
                        progress['mirrored_completed']=progress.get('mirrored_completed',0)+self.store.data['mirrorResult']['created']
                except (ValueError,OSError) as exc:
                    self.store.log('右表情の反転作成は未完了: '+str(exc))
            self.store.dirty = True
        if self.pending:
            item = self.pending.pop(0)
            model, effort = item.pop('model')
            try:
                if item['kind']=='tile':
                    parent = self.store.root/'web-tile-inputs'
                    parent.mkdir(parents=True, exist_ok=True)
                    self.tile_inputs = tempfile.TemporaryDirectory(dir=parent)
                    item['references'],item['prompt']=self.prepare_tile(item, Path(self.tile_inputs.name))
                    item['regeneration']=None
                probe = core.Probe(self.codex_path,self.store.root/'web-generation'/item['pose']/'_jobs',model,
                    item['prompt'],effort=effort,references=item['references'],regeneration=item['regeneration'],catalog_checked=True,
                    context=dict(pose_id=item['pose'],angle=item['angle'],stage='REFERENCE_IMAGE',
                                 target_capture_report=item['capture_report'], neutral_dir=item['neutral_dir']))
                probe.report['workspace_raw_output']=True
                thread = threading.Thread(target=probe.run,daemon=True,name='FacialForge-Image')
                thread.start()
            except Exception as exc:
                self.clear_tile_inputs()
                if progress:
                    progress.update(status='failed',current=None,error=str(exc))
                    progress['failed']+=len(item['angles'])
                    progress['cancelled']+=sum(len(p['angles']) for p in self.pending)
                self.pending.clear();self.store.log('画像生成の準備エラー: '+str(exc));self.store.dirty=True
                return
            self.probe, self.thread = probe, thread
            self.current = dict(id=str(self.probe.folder),operation='image',phase='running',
                kind=item['kind'],angles=item['angles'],
                mirror_missing_only=item['mirror_missing_only'],
                pose=item['pose'],angle=item['angle'],report=str(self.probe.folder/'report.json'),
                neutral_dir=item['neutral_dir'],capture_report=item['capture_report'],model=model,effort=effort)
            self.store.data['jobs'].append(self.current)
            self.store.log(f"{item['pose']} / 画像生成開始 · {model} / {effort} / Codex")
            if progress:
                progress.update(status='running',current=dict(pose=item['pose'],angle=item['angle']),stage='connecting')
            addon().settings().running = True
            self.store.dirty = True

    def bind_weights(self, context, pose, revision=False):
        p = self.apply(context)
        p.sculpt_mirror=''
        p.sculpt_revision_profile=''
        source=model_symmetry.source_for(self.store.data,pose)
        if source and revision:
            row=self.store.profile(pose)
            preferred=revision.get('source_key') if isinstance(revision,dict) else row.get('revisionSource','')
            chosen=shape_revisions.selection(context.scene,pose,self.config['meshTargets'],preferred,self.store.root)
            profile=dict(schema_version=1,pose_id=pose,views={},expression_memo=row.get('memo',''),
                         shape_revision=dict(source_key=chosen),revision_mirror_source=source)
            p.sculpt_revision_profile=json.dumps(profile,ensure_ascii=False)
            return p,profile
        if source:
            source_profile=self.store.profile(source)
            info=model_symmetry.contract(context.scene,source,pose,self.config['meshTargets'],source_profile.get('revisionSource',''),self.store.root)
            p.sculpt_mirror=json.dumps(info,ensure_ascii=False)
            return p,model_symmetry.profile(info)
        profile = self.store.weights(pose)
        weights_ui.set_profile(p, profile)
        p.weight_profile = ''
        p.weight_workspace_profile = json.dumps(profile, ensure_ascii=False)
        return p, profile

    def require_native_sculpt(self):
        mode=self.config['executionMode']
        if mode=='loopcut':
            if not self.has_loopcut:raise ValueError('Loopcut標準Astra経路はこの環境では利用できません')
        elif mode=='codex':
            if not Path(self.codex_path).is_file():raise ValueError('Codexを自動検出できません。インストール後に再検出してください')
            codex_sculpt.server_name()
        else:raise ValueError('未知の造形実行先です')

    def sculpt_input_signature(self, poses):
        # Inert legacy baseline fields only preserve saved batch signatures; never read or compared.
        keys=('datasetPath','neutralPath','meshTargets','captureTargets','deformPrimary','baseline','baselineSha',
              'overallMemo','modelMode','manualModel','manualEffort','executionMode','captureReport',
              'sculptSymmetry','sculptSymmetryDirection','sculptSymmetryPairs','sculptMirrorPoses','useBlenderSkill')
        content=dict(config={k:self.config.get(k) for k in keys},
                     profiles={pose:{k:v for k,v in self.store.profile(pose).items() if k not in ('revisionPrompt','revisionSource')} for pose in poses},
                     approvals={pose:self.store.data['approvals'].get(pose) for pose in poses})
        return hashlib.sha256(json.dumps(content,sort_keys=True,ensure_ascii=False).encode()).hexdigest()

    def checked_poses(self, context, values, *, defer_dependencies=False):
        available = self.store.data['poses']
        if not isinstance(values,list) or not values or any(not isinstance(p,str) or p not in available for p in values):
            raise ValueError('表情一覧で1つ以上の表情にチェックを入れてください')
        poses = [pose for pose in available if pose in values]
        if 'mouthClose' in poses:
            sources = shape_revisions.MOUTH_SOURCES
            if not defer_dependencies:
                status = shape_revisions.mouth_close_status(context.scene,self.config['meshTargets'])
                missing = [row['pose'] for row in status['sources'] if not row['ready'] and row['pose'] not in poses]
                if missing:
                    raise ValueError('mouthCloseの計算元を本番に適応するか、一緒にチェックしてください: '+', '.join(missing))
            poses = [p for p in sources if p in poses]+['mouthClose']+[p for p in poses if p not in (*sources,'mouthClose')]
        poses = model_symmetry.order(self.store.data,poses,include_unselected=False,defer_cycles=defer_dependencies)
        if defer_dependencies:
            return poses
        for pose in poses:
            source = model_symmetry.source_for(self.store.data,pose)
            if source and source not in poses:
                model_symmetry.contract(context.scene,source,pose,self.config['meshTargets'],
                                        self.store.profile(source).get('revisionSource',''),self.store.root)
        return poses

    def check_sculpt_batch(self, context, checked=None):
        self.require_native_sculpt()
        self.idle()
        poses=(model_symmetry.order(self.store.data,shape_revisions.modeling_order(self.store.data['poses']),defer_cycles=True)
               if checked is None else self.checked_poses(context,checked,defer_dependencies=True))
        missing=[pose for pose in poses if pose!='mouthClose' and not model_symmetry.source_for(self.store.data,pose) and not self.store.data['approvals'].get(pose)]
        if not poses or missing:
            raise ValueError('一括造形には対象表情の5方向承認が必要です。未承認: '+', '.join(missing))
        warnings=[]
        for pose in poses:
            if pose=='mouthClose' or model_symmetry.source_for(self.store.data,pose):continue
            try:
                p,_=self.bind_weights(context,pose)
                _,current,issues,_=native_sculpt.preflight(context,p)
                warnings.extend(issues)
            except (ValueError,OSError,KeyError) as exc:
                raise ValueError(pose+' / 造形前点検: '+str(exc)) from exc
        warnings=list(dict.fromkeys(warnings))
        guard=native_sculpt.source_guard(context)
        signature=self.sculpt_input_signature(poses)
        token=hashlib.sha256(json.dumps([guard,signature,warnings],sort_keys=True).encode()).hexdigest()
        check=dict(poses=poses,total=len(poses),warnings=warnings,token=token)
        self.store.data['sculptBatchPreflight']=check
        return check,guard,signature

    def launch_sculpt(self, context, pose, acknowledged='',revision=None):
        if pose=='mouthClose':raise ValueError('mouthCloseはFacial Forgeの差分計算を使ってください')
        p,_=self.bind_weights(context,pose,revision=revision)
        self.config['activeOperation']='sculpt'
        previous=p.native_sculpt_job
        model_settings = None
        if not p.sculpt_mirror:
            model_settings = core.choose_model(p.model_mode,'MODEL_EDIT',p.manual_model,p.manual_effort)
        try:
            starter, _ = sculpt_handlers(self.config['executionMode'])
            folder=starter(context,p,acknowledged,revision=revision) if revision else starter(context,p,acknowledged)
        except Exception:
            # Preparation may already have produced keys before an authentication/dispatch failure.
            if p.native_sculpt_job and p.native_sculpt_job!=previous:
                self.config['sculptJob']=p.native_sculpt_job
                batch=self.store.data.get('sculptBatch')
                if batch and batch.get('status')=='running':
                    batch['current']=pose
                    self.remember_batch_keys(Path(p.native_sculpt_job))
            raise
        self.config['sculptJob']=str(folder)
        try:quality_review.bind_store(folder,self.store,pose)
        except (OSError,ValueError,KeyError) as exc:self.store.log('確認用の表情意図の固定に失敗。確認工程で再点検します: '+str(exc))
        self.native_job=dict(id=str(folder),operation='sculpt',phase='running',pose=pose,report=str(folder/'result.json'))
        self.store.data['jobs'].append(self.native_job)
        if self.config.get('autoResumeAfterCredits') is True:
            self.store.data['creditRecovery']=dict(status='armed',job=str(folder),message='利用枠による停止時に自動再開します')
        route = 'Codex・Blender MCP' if self.config['executionMode']=='codex' else 'Loopcut'
        settings = ' / '.join(model_settings) if model_settings else '固定Python左右転写'
        self.store.log(f'{pose} / 造形開始 · {settings} / {route}')
        try:
            transfer=json.loads((Path(folder)/'symmetry-transfer.json').read_text(encoding='utf-8'))
            summary=transfer['summary']
            self.store.log(pose+' / Python左右転写済み: 頂点 '+str(summary['vertex'])+'、面補間 '+str(summary['triangle'])+'、未対応 '+str(summary['unmatched'])+'、低信頼 '+str(summary['low_confidence'])+'。同じキーをAstraが確認・微調整')
        except (OSError,ValueError,KeyError):pass
        return folder

    def remember_batch_keys(self, folder):
        batch=self.store.data['sculptBatch']
        manifest=json.loads((folder/'sculpt.json').read_text(encoding='utf-8'))
        for name,keys in manifest['ignored_new_keys'].items():
            batch['ignored'][name]=list(dict.fromkeys(batch['ignored'].get(name,[])+keys))
        batch['jobs'][manifest['reference_profile']['pose_id']]=str(folder)

    def batch_dependency_issue(self, context, batch, position, pose):
        targets = self.config['meshTargets']
        if pose=='mouthClose':
            status=shape_revisions.mouth_close_status(context.scene,targets)
            applied={(row['pose'],Path(row['job']).resolve()) for row in shape_revisions.records(context.scene)
                     if row.get('status')=='applied' and row['key']==row['pose']}
            pending=[source for source in shape_revisions.MOUTH_SOURCES if batch['jobs'].get(source)
                     and (source,Path(batch['jobs'][source]).resolve()) not in applied]
            if pending:
                return '今回の計算元が本番キーに未適応: '+', '.join(pending)
            return '' if status['ready'] else status['message']

        source = model_symmetry.source_for(self.store.data,pose)
        if not source:
            return ''
        if source in batch['poses'] and (source not in batch['poses'][:position] or source in batch['outcomes']):
            return source+' の今回の造形結果を転写できません'
        try:
            model_symmetry.contract(context.scene,source,pose,targets,
                                    self.store.profile(source).get('revisionSource',''),self.store.root)
        except ValueError as exc:
            return str(exc)
        return ''

    def start_next_sculpt(self, context):
        batch=self.store.data['sculptBatch']
        if batch['status']!='running':
            return
        try:
            if self.sculpt_input_signature(batch['poses'])!=batch['input_signature']:
                raise ValueError('全表情の造形条件が開始時から変更されています。設定を確認してください')
            if not native_sculpt.same_guard(native_sculpt.source_guard(context,batch['ignored']),batch['guard']):
                raise ValueError('今回追加したキー以外のシーン状態に変更があります。確認してから再開してください')
            batch['current']=None
            batch.pop('dependency_wait',None)
            outcomes=batch.setdefault('outcomes',{})
            for position in range(batch['completed']+len(outcomes),batch['total']):
                pose=batch['poses'][position]
                issue=self.batch_dependency_issue(context,batch,position,pose)
                if issue:
                    outcomes[pose]=dict(status='deferred',reason=issue)
                    self.store.log(f'{pose} / 保留 · {issue}')
                    continue
                if pose=='mouthClose':
                    result=self.calculate_mouth_close(context)
                    for name in result['objects']:
                        batch['ignored'].setdefault(name,[]).append(result['key'])
                    batch['jobs'][pose]=result['job']
                    batch['completed']+=1
                    if not native_sculpt.same_guard(native_sculpt.source_guard(context,batch['ignored']),batch['guard']):
                        raise ValueError('差分計算後に対象シーンの状態が変わりました。確認してから再開してください')
                    continue
                p,_=self.bind_weights(context,pose)
                _,current,warnings,_=native_sculpt.preflight(context,p)
                folder=self.launch_sculpt(context,pose,native_sculpt.warning_token(current,warnings) if warnings else '')
                batch['current']=pose
                self.remember_batch_keys(folder)
                break
            else:
                batch['status']='completed'
                review=sum(row['status']=='needs_review' for row in outcomes.values())
                self.store.log(f"一括造形の処理終了 · 完了 {batch['completed']} / 要確認 {review} / 保留 {len(outcomes)-review}")
        except Exception as exc:
            batch.update(status='interrupted',error=str(exc))
            self.store.log('全表情造形を中断: '+str(exc))
        self.store.dirty=True
        self.store.save()

    def calculate_mouth_close(self,context):
        self.scene_check(context)
        result=shape_revisions.derive_mouth_close(context,self.config['meshTargets'],self.store.root/'shape-differences'/uuid4().hex)
        self.store.profile('mouthClose')['revisionSource']=result['key']
        self.store.data['mouthCloseResult']=result
        self.store.log('mouthClose / 本番のjawOpenとjawOpen_mouthCloseから差分候補を作成（AI送信なし・旧キー保持）')
        self.store.dirty=True
        return result

    def collect_rig_result(self):
        if self.rig_job and not native_loopcut.active() and not codex_sculpt.active():
            job=self.rig_job
            try:result=json.loads(Path(job['report']).read_text(encoding='utf-8'))
            except (OSError,ValueError):result=dict(status='interrupted',error='ジョイント処理の結果を確認できません')
            job.update(phase='completed' if result['status'] in ('completed','unchanged') else 'interrupted',detail=result['status'])
            self.store.data['rigResult']=result;self.rig_job=None
            if job['phase'] == 'completed' and result.get('retention', {}).get('status') == 'pending_save':
                pending = self.store.data.setdefault('rigCleanupPending', [])
                if job['id'] not in pending:
                    pending.append(job['id'])
            self.store.log(joint_skinning.KINDS[job['kind']]['title']+' / '+result['status']+(' / '+str(result['error']) if result.get('error') else ''))
            if self.config.get('autoResumeAfterCredits') is True:self.arm_credit_recovery()
            self.store.dirty=True
            return True
        return False

    def collect_sculpt_result(self, context):
        if self.collect_rig_result():
            return
        if not self.native_job or native_loopcut.active() or codex_sculpt.active():
            return
        job=self.native_job
        manifest={}
        review_only=False
        try:
            result=json.loads(Path(job['report']).read_text(encoding='utf-8'))
            manifest=json.loads((Path(job['id'])/'sculpt.json').read_text(encoding='utf-8'))
            is_quality=bool(manifest.get('quality_review'))
            corrected=(result.get('spike_cleanup') or {}).get('corrected_vertices',0)
            if corrected:self.store.log(job['pose']+' / 固定Python後処理：飛び頂点 '+str(corrected)+' 点を局所補正')
            next_review=result['status']=='shape_keys_ready_for_manual_review' and not is_quality and not manifest.get('symmetry_transfer')
            if is_quality:
                try:review=json.loads((Path(job['id'])/'quality-review.json').read_text(encoding='utf-8'))
                except (OSError,ValueError):review={}
                checks=result.get('checks') or {}
                safe=all(checks.get(key) is True for key in (
                    'original_neutral_and_existing_keys_unchanged','backup_unchanged','quality_protected_state','any_target_deformed'))
                safe=safe and all(v is True for k,v in checks.items() if k!='independent_visual_review')
                safe=safe and not (result.get('error') or result.get('errors') or result.get('quota_exhausted'))
                review_only=(result['status']=='needs_review' and safe and checks.get('independent_visual_review') is False
                             and review.get('status') in ('needs_review','recapture_required')
                             and (Path(job['id'])/'paused.blend').is_file())
                next_review=review_only and review.get('status')=='recapture_required' and manifest['quality_round']<quality_review.MAX_ROUNDS
                if result['status']=='shape_keys_ready_for_manual_review' and not quality_review.passed(job['id'],manifest):result['status']='needs_review'
            if next_review:
                try:
                    self.start_quality_review(context,job)
                    return
                except (OSError, ValueError, KeyError) as exc:
                    result.update(status='interrupted', error=str(exc))
                    review_only=False
            job['phase']='completed' if result['status']=='shape_keys_ready_for_manual_review' else 'interrupted'
            job['detail']=result['status']
            if result.get('error'):job['error']=str(result['error'])
        except (OSError,ValueError,KeyError):
            job.update(phase='interrupted',error='造形結果の保存を確認してください')
            review_only=False
        self.store.log(job['pose']+' / 造形: '+job['phase']+'（見た目はBlenderで確認）'+(' / '+job['error'] if job.get('error') else ''))
        ready=job['phase']=='completed'
        production_job=manifest.get('production_job',job['id'])
        shape_revisions.complete(context.scene,production_job,ready)
        if manifest.get('quality_review'):
            for row in self.store.data['jobs']:
                if row['id']==production_job:row.update(phase='completed' if ready else 'interrupted',detail='独立確認済み' if ready else '独立確認で中断')
            self.store.data['qualityProgress']=dict(pose=job['pose'],round=manifest['quality_round'],status='completed' if ready else 'interrupted')
        if ready:
            manifest=json.loads((Path(job['id'])/'sculpt.json').read_text(encoding='utf-8'))
            self.store.profile(job['pose'])['revisionSource']=manifest['shape_key']
            self.schedule_sculpt_cleanup(context, job['id'], manifest)
        self.native_job=None
        batch=self.store.data.get('sculptBatch')
        mirror_target=model_symmetry.target_for(self.store.data,job['pose']) if ready else None
        if mirror_target and not (batch and batch.get('status') in ('running','stopping')):
            try:
                p,_=self.bind_weights(context,mirror_target)
                _,current,warnings,_=native_sculpt.preflight(context,p)
                self.launch_sculpt(context,mirror_target,native_sculpt.warning_token(current,warnings) if warnings else '')
            except Exception as exc:
                self.store.log('反対側の左右対称造形を開始できません: '+str(exc))
                folder=Path(self.config.get('sculptJob',''))
                if str(folder)!=job['id'] and (folder/'result.json').is_file():
                    self.native_job=dict(id=str(folder),operation='sculpt',phase='running',pose=mirror_target,report=str(folder/'result.json'))
                    self.store.data['jobs'].append(self.native_job)
                    self.collect_sculpt_result(context)
            self.store.dirty=True
            return
        if batch and batch.get('current')==job['pose'] and batch.get('status') in ('running','stopping'):
            if job['phase']=='completed':
                batch['completed']+=1
                batch['current']=None
            elif review_only:
                reason=review.get('notes') or '独立品質チェックで見た目の確認が必要です'
                batch.setdefault('outcomes',{})[job['pose']]=dict(status='needs_review',reason=reason)
                batch['current']=None
                self.store.profile(job['pose'])['revisionSource']=manifest['shape_key']
                self.store.log(f"{job['pose']} / 要確認 · 修正候補を保持 · {reason}")
            if batch['status']=='stopping':
                batch['status']='stopped'
            elif not ready and not review_only:
                batch.update(status='interrupted',error=job.get('error') or job.get('detail'))
            else:
                self.start_next_sculpt(context)
        if self.config.get('autoResumeAfterCredits') is True and not self.busy():self.arm_credit_recovery()
        self.store.dirty=True

    def schedule_sculpt_cleanup(self, context, job, manifest):
        try:
            folder = job_retention.mark_complete(self.store.root, job, manifest, context.scene)
            pending = self.store.data.setdefault('sculptCleanupPending', [])
            if folder not in pending:
                pending.append(folder)
            self.store.dirty = True
        except (OSError, ValueError, KeyError) as exc:
            self.store.log('造形ジョブの整理を保留: '+str(exc))

    def saved_blend(self, path):
        if self.store.read_only:
            return
        self.collect_rig_result()
        for key, clean, label in job_retention.SAVE_CLEANUP:
            pending = self.store.data.get(key, [])
            for folder in list(pending):
                try:
                    if clean(self.store.root, folder, path):
                        pending.remove(folder)
                        self.store.log('保存済みの'+label+'データを整理: '+Path(folder).name)
                        if (key == 'rigCleanupPending' and (self.store.data.get('rigResult') or {}).get('backup_file')
                                == str(Path(folder)/'before-rig.blend')):
                            self.store.data['rigResult'] = job_retention.read(Path(folder)/'result.json')
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    self.store.log(label+'ジョブの整理を保留: '+str(exc))
        if self.store.dirty:
            self.store.save()

    def finish_discarded_jobs(self):
        pending = self.store.data.get('discardedSculptFolders', [])
        for folder in list(pending):
            try:
                job_retention.finish_discard(self.store.root, folder)
                pending.remove(folder)
                self.store.dirty = True
            except (OSError, ValueError) as exc:
                self.store.log('中断ジョブのファイル削除を保留: '+str(exc))

    def interrupted_job_options(self):
        remembered = (self.config.get('sculptJob'), self.config.get('rigJob'))
        return job_retention.interrupted(self.store.root, self.store.data['jobs'], self.current_job(), remembered)

    def select_interrupted_job(self, job):
        self.idle()
        option = next((item for item in self.interrupted_job_options() if item['id'] == job), None)
        if not option:
            raise ValueError('中断ジョブを選び直してください')
        operation = option['operation']
        if self.current_job() != job or self.config.get('activeOperation') != operation:
            key = 'rigJob' if operation=='rig' else 'sculptJob'
            self.config.update({key: job, 'activeOperation': operation})
            self.store.dirty = True
            if self.config.get('autoResumeAfterCredits'):
                self.arm_credit_recovery()
        return option

    def paused_sculpt_batch(self):
        batch = self.store.data.get('sculptBatch') or {}
        return batch if batch.get('status') in ('stopped', 'interrupted') else None

    def discard_interrupted_jobs(self, command, discard_all=False):
        self.idle()
        if command.get('confirmed') is not True:
            raise ValueError('中断ジョブの破棄には確認が必要です')
        options = self.interrupted_job_options()
        batch = self.paused_sculpt_batch()
        if discard_all:
            expected = command.get('jobs')
            if (not isinstance(expected, list)
                    or sorted(item['id'] for item in options) != sorted(expected, key=str)
                    or command.get('batch') is not bool(batch)):
                raise ValueError('中断ジョブの一覧が変わりました。確認し直してください')
            if not options and not batch:
                raise ValueError('中断ジョブがありません')
        else:
            options = [item for item in options if item['id'] == command.get('job')]
            if not options:
                raise ValueError('中断ジョブを選び直してください')
        plans = [(item, *job_retention.prepare_discard(self.store.root, item)) for item in options]
        self.expression_preview.restore()
        for option, folder, pending in plans:
            self.discard_interrupted_job(option, folder, pending)
        if discard_all and batch:
            self.store.data.pop('sculptBatch', None)
            self.store.log('中断中の一括造形を破棄しました')
        self.finish_discarded_jobs()
        if self.store.dirty:
            self.store.save()

    def discard_interrupted_job(self, option, folder, pending):
        from . import normal_finish
        if option['operation'] == 'sculpt':
            scene, keys, rows = job_retention.discard_keys(option)
        else:
            # A rig may share bones or weights with another job or with an existing rig.
            scene = None
        self.store.data.setdefault('discardedSculptFolders', []).append(str(pending))
        self.store.save()
        folder.rename(pending)
        belongs = lambda value: bool(value) and Path(value).is_relative_to(folder)
        if scene:
            for obj, key in keys:
                normal_finish.remove(obj, key)
                obj.shape_key_remove(key)
            shape_revisions.save(scene, rows)
            if belongs(scene.get('facial_forge_last_job')):
                del scene['facial_forge_last_job']
        job_retention.remove_backup_scenes(folder)
        data = self.store.data
        data['jobs'] = [row for row in data['jobs'] if not belongs(row.get('id'))]
        if belongs(self.config.get('sculptJob')):
            self.config['sculptJob'] = ''
            p = addon().settings()
            p.native_sculpt_job = ''
            p.native_report = ''
            for key in ('qualityProgress', 'sculptPreflight', 'sculptBatchPreflight'):
                data.pop(key, None)
        if belongs(self.config.get('rigJob')):
            self.config['rigJob'] = ''
            addon().settings().rig_job = ''
            data.pop('rigResult', None)
            if self.config.get('activeOperation') == 'rig':
                self.config['activeOperation'] = 'sculpt'
        batch = self.paused_sculpt_batch()
        if batch and any(belongs(job) for job in batch.get('jobs', {}).values()):
            data.pop('sculptBatch')
        if belongs((data.get('creditRecovery') or {}).get('job')):
            data.pop('creditRecovery')
        self.store.log(option['pose']+' / 中断ジョブを破棄しました')
        self.store.save()

    def start_quality_review(self,context,parent_job):
        p=addon().settings()
        parent_path=Path(parent_job['id']);old=json.loads((parent_path/'sculpt.json').read_text(encoding='utf-8'))
        if not old.get('quality_sources'):
            old['quality_sources']=quality_review.freeze(p,old['reference_profile'],parent_path)
            core.write_json(parent_path/'sculpt.json',old);quality_review.bind_store(parent_path,self.store,parent_job['pose'])
            self.store.log('旧ジョブの確認入力を現在指定されているNeutralと表情意図から固定しました')
        folder,manifest=quality_review.prepare(context,p,parent_job['id'])
        parent_job.update(phase='reviewing',detail='別のAstraによる確認待ち')
        self.config['sculptJob']=str(folder)
        self.native_job=dict(id=str(folder),operation='sculpt',phase='running',pose=parent_job['pose'],
                             report=str(folder/'result.json'),quality_round=manifest['quality_round'])
        self.store.data['jobs'].append(self.native_job)
        self.store.data['qualityProgress']=dict(pose=parent_job['pose'],round=manifest['quality_round'],status='running')
        self.store.dirty=True
        try:
            batch=self.store.data.get('sculptBatch')
            if batch and batch.get('status')=='stopping':raise InterruptedError('停止要求を受け付けました。独立確認は再開時に開始します')
            route = sculpt_route(manifest)
            self.store.log(f"{parent_job['pose']} / 独立品質チェック {manifest['quality_round']}/{quality_review.MAX_ROUNDS} · "
                           f"{manifest['requested_model']} / {manifest['requested_effort']} / {route}")
            quality_review.dispatch(context,p,folder,manifest,route)
            if self.config.get('autoResumeAfterCredits') is True:self.store.data['creditRecovery']=dict(status='armed',job=str(folder),message='独立確認の利用枠による停止時に自動再開します')
        except Exception as exc:
            core.write_json(folder/'result.json',dict(status='interrupted',error=str(exc) or type(exc).__name__,quota_exhausted=auto_recovery.quota_error(str(exc))))
            core.write_json(folder/'run-state.json',dict(phase='interrupted',model=manifest['requested_model'],effort=manifest['requested_effort'],geometry_hashes=native_sculpt.geometry(manifest,context.scene)[1]))
            self.collect_sculpt_result(context)

    def restore_history_marker(self,job):
        scene=bpy.data.scenes.get(job['scene'])
        if scene and scene.get(codex_sculpt.MARKER)==job['token']:
            if job['had_marker']:scene[codex_sculpt.MARKER]=job['old_marker']
            else:del scene[codex_sculpt.MARKER]

    def finish_history_clear(self,job,error=''):
        try:
            record=json.loads((job['folder']/'clear.json').read_text(encoding='utf-8'))
            if record.get('token')!=job['token'] or record.get('pose')!=job['pose'] or record.get('status') not in ('cleared','noop'):
                raise ValueError('削除結果の識別情報が一致しません')
            scene=bpy.data.scenes[job['scene']]
            if shape_revisions.history_plan(scene,job['pose'],self.store.root):raise ValueError('削除されていない履歴キーがあります')
            profile=self.store.profile(job['pose'])
            profile['revisionSource']=shape_revisions.selection(scene,job['pose'],self.config['meshTargets'],root=self.store.root)
            if record['removed_count']:
                if (self.store.data.get('creditRecovery') or {}).get('status') in ('checking','waiting','armed','resuming'):
                    self.set_credit_recovery(False)
                    self.store.log('履歴削除に伴い、自動再開の待機を解除しました')
                batch=self.store.data.get('sculptBatch')
                if batch and batch.get('status') in ('stopped','interrupted'):batch['status']='superseded'
                current=self.config.get('sculptJob')
                if current:
                    try:
                        manifest=json.loads((Path(current)/'sculpt.json').read_text(encoding='utf-8'))
                        if manifest['reference_profile']['pose_id']==job['pose'] and any(manifest['shape_key'] in names for names in record['removed'].values()):
                            self.store.data['historyClearedJob']=current
                    except (OSError,ValueError,KeyError):pass
            self.store.data['historyClear']=dict(status='completed',pose=job['pose'],route=job['route'],
                removed_count=record['removed_count'],warning=error)
            self.store.log(job['pose']+' / '+job['route']+'経由で修正履歴 '+str(record['removed_count'])+'件を削除（本番・Basisは保持）')
            if error:self.store.log('削除後の通信確認: '+error)
        except Exception as exc:
            self.store.data['historyClear']=dict(status='failed',pose=job['pose'],route=job['route'],error=error or str(exc))
            self.store.log('修正履歴のクリアに失敗: '+(error or str(exc)))
        finally:
            self.restore_history_marker(job)
            self.history_transport_cleanup.append((self.store.root, job['folder']))
            self.store.dirty=True

    def start_history_clear(self,context,pose):
        self.idle();self.scene_check(context);self.store.profile(pose)
        fresh=shape_revisions.refresh(context.scene,pose,self.config['meshTargets'],self.store.profile(pose).get('revisionSource',''),self.store.root)
        self.store.profile(pose)['revisionSource']=fresh['selection']
        expected=fresh['history']
        native=self.has_loopcut
        if not native:
            if not Path(self.codex_path).is_file():raise ValueError('Codexを自動検出できません。インストール後に再検出してください')
            codex_sculpt.server_name()
        token=uuid4().hex
        folder=self.store.root/'shape-history-clear'/pose/token
        folder.mkdir(parents=True)
        job=dict(pose=pose,folder=folder,token=token,scene=context.scene.name,route='Loopcut' if native else 'BlenderMCP',
                 had_marker=codex_sculpt.MARKER in context.scene,old_marker=context.scene.get(codex_sculpt.MARKER))
        payload=dict(pose=pose,output=str(folder),token=token,expected=expected,root=str(self.store.root))
        manifest=dict(source_scene=context.scene.name,codex_nonce=token)
        context.scene[codex_sculpt.MARKER]=token
        self.store.data['historyClear']=dict(status='running',pose=pose,route=job['route'])
        try:
            core.write_json(folder/'request.json',dict(route=job['route'],payload=payload,ai_turns=0))
        except OSError as exc:
            self.finish_history_clear(job,str(exc))
            return
        if native:
            error=''
            try:history_transport.native(payload,manifest)
            except Exception as exc:error=str(exc)
            self.finish_history_clear(job,error)
        else:
            try:
                worker=history_transport.McpCleanup(self.codex_path,folder,payload,manifest)
                job['worker']=worker;self.history_clear_job=job
                worker.thread.start()
            except Exception as exc:
                self.history_clear_job=None
                self.finish_history_clear(job,str(exc))
        self.store.dirty=True

    def poll_history_clear(self):
        job=self.history_clear_job
        if not job or job['worker'].thread.is_alive():return
        self.history_clear_job=None
        if job.get('operation')=='reload':self.finish_shape_reload(job,job['worker'].error)
        else:self.finish_history_clear(job,job['worker'].error)

    def finish_shape_reload(self,job,error=''):
        try:
            if error:raise ValueError(error)
            record=json.loads((job['folder']/'refresh.json').read_text(encoding='utf-8'))
            if record.get('token')!=job['token'] or record.get('pose')!=job['pose'] or record.get('status')!='refreshed':raise ValueError('再取得結果の識別情報が一致しません')
            self.store.profile(job['pose'])['revisionSource']=record['selection']
            self.store.data['shapeReload']=dict(status='completed',pose=job['pose'],route=job['route'])
            self.store.log(job['pose']+' / '+job['route']+'経由で現在のシェイプ一覧を再取得: '+str(len(record['options']))+'件')
        except Exception as exc:
            self.store.data['shapeReload']=dict(status='failed',pose=job['pose'],error=str(exc))
            self.store.log('シェイプ一覧の再取得に失敗: '+str(exc))
        finally:
            self.restore_history_marker(job)
            self.history_transport_cleanup.append((self.store.root, job['folder']))
            self.store.dirty=True

    def clean_history_transport_folders(self):
        for root, folder in self.history_transport_cleanup[:]:
            try:
                if folder.exists():
                    if (folder.parent.parent.parent != root
                            or folder.parent.parent.name not in ('shape-history-reload', 'shape-history-clear')
                            or not re.fullmatch(r'[0-9a-f]{32}', folder.name)
                            or folder.resolve() != folder
                            or any(job_retention.linked(path) for path in (folder.parent.parent, folder.parent))):
                        raise ValueError('シェイプ履歴処理の一時フォルダを確認できません')
                    job_retention.remove_transients([folder])
            except OSError:
                continue  # Retry on a later publish if another process still has a file open.
            except ValueError as exc:
                self.store.log(str(exc))
            self.history_transport_cleanup.remove((root, folder))

    def start_shape_reload(self,context,pose):
        self.idle();self.scene_check(context);profile=self.store.profile(pose)
        native=self.has_loopcut
        if not native:
            if not Path(self.codex_path).is_file():raise ValueError('Codexを自動検出できません。インストール後に再検出してください')
            codex_sculpt.server_name()
        token=uuid4().hex;folder=self.store.root/'shape-history-reload'/pose/token;folder.mkdir(parents=True)
        job=dict(operation='reload',pose=pose,folder=folder,token=token,scene=context.scene.name,route='Loopcut' if native else 'BlenderMCP',
                 had_marker=codex_sculpt.MARKER in context.scene,old_marker=context.scene.get(codex_sculpt.MARKER))
        payload=dict(_action='refresh',pose=pose,targets=self.config['meshTargets'],preferred=profile.get('revisionSource',''),output=str(folder),token=token,root=str(self.store.root))
        manifest=dict(source_scene=context.scene.name,codex_nonce=token);context.scene[codex_sculpt.MARKER]=token
        self.store.data['shapeReload']=dict(status='running',pose=pose,route=job['route'])
        try:
            core.write_json(folder/'request.json',dict(route=job['route'],payload=payload,ai_turns=0))
            if native:
                history_transport.native(payload,manifest)
            else:
                worker=history_transport.McpCleanup(self.codex_path,folder,payload,manifest)
                job['worker']=worker;self.history_clear_job=job;worker.thread.start()
                self.store.dirty=True
                return
        except Exception as exc:
            self.history_clear_job=None
            self.finish_shape_reload(job, str(exc))
        else:
            self.finish_shape_reload(job)

    def credit_resume_signature(self,pose):
        if pose in ('rig_eyes','rig_jaw'):
            return self.sculpt_input_signature(joint_skinning.KINDS[pose[4:]]['poses'])
        profile=self.store.profile(pose)
        value=[self.sculpt_input_signature([pose]),profile.get('revisionPrompt',''),profile.get('revisionSource','')]
        return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()

    def arm_credit_recovery(self):
        self.store.dirty=True
        job=self.current_job()
        state=self.store.data.get('creditRecovery') or {}
        if job and job==self.store.data.get('historyClearedJob'):
            self.store.data['creditRecovery']=dict(status='blocked',job=job,message='履歴シェイプを削除済みのため、このジョブは再開できません')
            return
        if not job:
            self.store.data['creditRecovery']=dict(status='idle',message='利用枠による停止時に自動再開します',job='')
            return
        try:
            folder=Path(job)
            result=json.loads((folder/'result.json').read_text(encoding='utf-8'))
            manifest=json.loads((folder/('rig.json' if self.config.get('activeOperation')=='rig' else 'sculpt.json')).read_text(encoding='utf-8'))
            if manifest.get('reference_profile',{}).get('modeling_symmetry'):
                self.store.data['creditRecovery']=dict(status='blocked',job=job,message='ミラーは固定処理です。生成AIの自動再開は行いません')
                return
            is_quota=result.get('quota_exhausted')
            if is_quota is None:
                legacy_errors=result.get('errors') or []
                last_error=legacy_errors[-1] if isinstance(legacy_errors,list) and legacy_errors else legacy_errors
                is_quota=auto_recovery.quota_error(result.get('error') or last_error)
            if result.get('status') in ('shape_keys_ready_for_manual_review','completed','unchanged'):
                self.store.data['creditRecovery']=dict(status='completed',job=job,message='造形は完了しています')
                return
            if not is_quota:
                self.store.data['creditRecovery']=dict(status='blocked',job=job,message='利用枠による停止ではありません。ログを確認して手動で再開してください')
                return
            now=time.time()
            attempts=state.get('attempts',0) if state.get('job')==job else 0
            delay=min(900,60*(2**min(attempts-1,4))) if attempts else 0
            request_metadata=json.loads((folder/'request.json').read_text(encoding='utf-8')) if (folder/'request.json').is_file() else {}
            checkpoint=json.loads((folder/'run-state.json').read_text(encoding='utf-8')) if (folder/'run-state.json').is_file() else {}
            self.store.data['creditRecovery']=dict(schedule_version=2,refresh_attempts=0,status='checking',job=job,pose=manifest['reference_profile']['pose_id'],
                model=request_metadata.get('model') or checkpoint.get('model',''),
                input_signature=self.credit_resume_signature(manifest['reference_profile']['pose_id']),attempts=attempts,not_before=max(now,state.get('last_attempt',0)+delay),fresh_after=now,next_check=now+60,
                message='利用枠を確認中',reset_at=None)
            self.usage_due=True
            self.store.log('クレジット回復後の自動再開を待機: '+manifest['reference_profile']['pose_id'])
        except (OSError,ValueError,KeyError) as exc:
            self.store.data['creditRecovery']=dict(status='blocked',job=job,message='再開記録を確認できません: '+str(exc))
        self.store.dirty=True

    def set_credit_recovery(self,enabled):
        if type(enabled) is not bool:raise ValueError('自動再開の設定値が不正です')
        self.config['autoResumeAfterCredits']=enabled
        if not enabled:
            self.store.data['creditRecovery']=dict(status='cancelled',job=self.current_job(),message='自動再開はOFFです')
        elif self.busy():
            self.store.data['creditRecovery']=dict(status='armed',job=self.current_job(),message='利用枠による停止時に自動再開します')
        else:self.arm_credit_recovery()
        self.store.dirty=True

    def tick_credit_recovery(self,context):
        if self.character_scene != self.scene_identity(context):
            return
        if self.config.get('autoResumeAfterCredits') is not True or self.busy():return
        state=self.store.data.get('creditRecovery')
        if not state or state.get('job')!=self.current_job() or state.get('status')=='armed':
            self.arm_credit_recovery()
            state=self.store.data.get('creditRecovery') or {}
        if state.get('status') not in ('checking','waiting'):return
        if state.get('schedule_version')!=2:
            # Old versions could store a weekly deadline. Re-acquire a five-hour one.
            self.arm_credit_recovery()
            return
        if state.get('input_signature') and state['input_signature']!=self.credit_resume_signature(state['pose']):
            state.update(status='blocked',message='待機中に指示・設定が変更されました。内容を確認して手動で再開してください')
            self.store.dirty=True
            return
        try:snapshot=json.loads(addon().settings().usage_snapshot or '{}')
        except ValueError:snapshot={}
        if snapshot.get('route') not in (None,self.config['executionMode']):snapshot={}
        now=time.time()
        if self.has_loopcut:
            from loopcut import state as native_state
            if native_state.session()['busy']:
                state.update(message='Loopcutの他の処理が終了するまで待機',next_check=now+5)
                self.store.dirty=True
                return
        stamp=snapshot.get('fetched_at',0)
        fresh=stamp>=state['fresh_after'] and stamp>state.get('checked_snapshot_at',-1)
        if now<state['next_check'] and not (state['status']=='checking' and fresh):return
        decision=auto_recovery.plan(snapshot,now,state['fresh_after'],state['not_before'],state.get('model',''),reset_at=state.get('reset_at'))
        state['checked_snapshot_at']=stamp
        state.update(message=decision['message'],next_check=decision['next_check'])
        if 'reset_at' in decision:
            if state.get('reset_at')!=decision['reset_at']:
                self.store.log('5時間枠の自動再開予定を保存: '+time.strftime('%Y/%m/%d %H:%M:%S',time.localtime(decision['next_check'])))
            state['reset_at']=decision['reset_at']
        if decision['action']=='wait':
            state['status']='waiting'
            state['refresh_attempts']=0
            # A reset deadline must be followed by a new account read before a model request.
            if decision.get('reset_at'):state['fresh_after']=decision['next_check']
        elif decision['action']=='refresh':
            if state.get('refresh_attempts',0)>=3:
                state.update(status='blocked',message='利用枠の取得に3回失敗しました。接続を確認して手動で再開してください')
                self.store.log(state['message'])
            else:
                state['refresh_attempts']=state.get('refresh_attempts',0)+1
                state['status']='checking';state['fresh_after']=now;self.usage_due=True
                self.store.log('自動再開に向け利用枠を更新: '+state.get('pose',''))
        elif decision['action']=='blocked':
            state['status']='blocked'
            self.store.log(state['message'])
        else:
            state.update(status='resuming',attempts=state['attempts']+1,last_attempt=now)
            try:
                self.execute(context,dict(action='resume',automatic_credit_resume=True))
                if not self.busy():raise ValueError('再開処理を開始できませんでした。対象とログを確認してください')
                state.update(status='running',message='利用枠の回復を確認し、自動再開しました',reset_at=None)
                self.store.log('クレジット回復を確認。中断した造形を自動再開しました')
            except Exception as exc:
                if auto_recovery.quota_error(str(exc)):
                    self.arm_credit_recovery()
                else:
                    state.update(status='blocked',message='自動再開を停止: '+str(exc))
                    self.store.log(state['message'])
        self.store.dirty=True

    def create_mirror(self, pose, only_missing=False):
        if pose.endswith('Right'):
            pose=pose[:-5]+'Left'
        if (not self.config['symmetry'] or not pose.endswith('Left') or
                pose not in self.store.data['poses'] or pose[:-4]+'Right' not in self.store.data['poses']):
            raise ValueError('対称モードONで左右に対のある表情を選んでください（生成元は左表情）')
        right=pose[:-4]+'Right'
        self.store.data['mirrorResult']=dict(source_pose=pose,target_pose=right,created=0)
        sources=[self.store.selected(pose,a) for a in web_state.ANGLES]
        if not only_missing and any(not v for v in sources):
            raise ValueError('左表情の5方向を揃えてください')
        if len({(v['neutral_dir'],v['capture_report']) for v in sources if v})>1:
            raise ValueError('異なるNeutralの左画像が混在しています')
        # Validate and prepare all flips before writing or selecting any right revision.
        prepared={}
        for target, source in symmetry_core.VIEW_MAP.items():
            existing=self.store.selected(right,target)
            if only_missing and existing and not existing.get('stale') and Path(existing['image']).is_file():
                continue
            v=self.store.selected(pose,source)
            if only_missing and not v:
                continue
            if weights_core.sha(v['image'])!=v['sha256']:
                raise ValueError('元画像が変更されています')
            prepared[target]=(v,source,symmetry_core.flip_png(Path(v['image']).read_bytes()))
        if not prepared:
            return right
        self.store.profile(right)
        folder=self.store.root/'web-generation'/right/'_jobs'/('mirror_'+core.datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
        folder.mkdir(parents=True)
        record=dict(source_pose=pose,target_pose=right,images={})
        for target,(v,source,data) in prepared.items():
            dest=self.store.root/'web-generation'/right/target/folder.name/(target+'.png')
            dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(data)
            version=dict(id=str(dest),image=str(dest),sha256=weights_core.sha(dest),report=str(folder/'symmetry.json'),
                mirrored=True,source_pose=pose,source_angle=source,source_version=v['id'],
                neutral_dir=v['neutral_dir'],capture_report=v['capture_report'],revision=0)
            record['images'][target]=version
            self.store.add_version(right,target,version)
            self.mirror_progress_step()
        core.write_json(folder/'symmetry.json',record)
        self.store.data['mirrorResult']['created']=len(prepared)
        self.store.log(right+' / '+str(len(prepared))+'方向を左表情から反転作成。右側もレビュー・承認してください')
        return right

    def mirror_progress_step(self):
        if self._mirror_progress is not None:
            self._mirror_progress['completed'] += 1
            self.store.dirty = True
            self.publish(bpy.context)

    def run_manual_mirror(self, context, cmd, pose):
        self.idle()
        progress = dict(operation=cmd['action'],operation_id=str(cmd.get('operation_id',''))[:80],
            status='running',stage='mirroring',total=1 if cmd['action']=='flip_angle' else 5,
            completed=0,requests=0,requests_completed=0,failed=0,cancelled=0,current=None,
            started_at=core.datetime.now(core.timezone.utc).isoformat())
        self.store.data['generationProgress'] = self._mirror_progress = progress
        self.publish(context)
        try:
            if cmd['action']=='flip_angle':
                self.flip_angle(pose,cmd.get('angle'))
            else:
                self.store.data['selected'] = self.create_mirror(pose)
            progress['status']='completed'
        except Exception as exc:
            progress.update(status='failed',failed=progress['total']-progress['completed'],error=str(exc))
            raise
        finally:
            self._mirror_progress = None
            self.store.dirty = True
            self.publish(context)

    def flip_angle(self, pose, target):
        self.idle()
        if target not in symmetry_core.VIEW_MAP or target == 'front':
            raise ValueError('反転先は左右45度・左右90度のいずれかを指定してください')
        source = symmetry_core.VIEW_MAP[target]
        version = self.store.selected(pose,source)
        if not version or not Path(version['image']).is_file():
            raise ValueError('反転元の画像がありません。先に反対側のアングルを生成・選択してください: '+source)
        if weights_core.sha(version['image']) != version['sha256']:
            raise ValueError('反転元画像が保存時から変更されています。画像を確認してください')
        # Preserve PNG pixels exactly where supported; Blender decodes historical JPEG/WebP/other PNGs.
        try:
            flipped = symmetry_core.flip_png(Path(version['image']).read_bytes())
            pixels = None
        except ValueError:
            flipped = None
            pixels = tile_images.pixels(version['image'])[:,::-1,:]
        folder = self.store.root/'web-generation'/pose/target/('angle_flip_'+
            core.datetime.now().strftime('%Y%m%d_%H%M%S_%f')+'_'+uuid4().hex[:8])
        folder.mkdir(parents=True)
        image = folder/(target+'.png')
        if flipped is not None:
            image.write_bytes(flipped)
        else:
            tile_images.write_png(image,pixels)
        path = folder/'report.json'
        stamp = core.datetime.now(core.timezone.utc).isoformat()
        digest = weights_core.sha(image)
        core.write_json(path,dict(probe_version=core.VERSION,operation='opposite_angle_flip',
            started_at_utc=stamp,status='ready_to_review',image_saved=True,generation_event_seen=False,
            image_path=str(image),image_sha256=digest,
            context=dict(pose_id=pose,angle=target,neutral_dir=version['neutral_dir'],
                         target_capture_report=version.get('capture_report','')),
            copied_from=dict(pose=pose,angle=source,version=version['id'],image=version['image'],sha256=version['sha256'])))
        # This manual copy is a snapshot, not a live mirror dependency (avoids reciprocal-angle cycles).
        self.store.add_version(pose,target,dict(id=str(path),report=str(path),image=str(image),sha256=digest,
            operation='opposite_angle_flip',mirrored=True,copied_from_pose=pose,copied_from_angle=source,
            copied_from_version=version['id'],neutral_dir=version['neutral_dir'],
            capture_report=version.get('capture_report',''),created=stamp,revision=0))
        self.mirror_progress_step()
        self.store.log(pose+' / '+source+' を左右反転して '+target+' に採用（旧版保持・再承認が必要）')

    def execute(self, context, cmd):
        action = cmd['action']
        if 'character_scope' in cmd and cmd['character_scope'] != self.character_scope:
            raise ValueError('キャラが切り替わりました。現在のキャラを確認してください')
        if self.store.read_only and action not in ('set_work_folder', 'pick_work_folder', 'open_default_workspace', 'ui_ready'):
            raise ValueError('作業フォルダを選択してください')
        if action in ('prompt','prepare_sculpt','sculpt','prepare_sculpt_all','sculpt_all','derive_mouth_close','apply_revision','clear_shape_history','rig_start','rig_prompt','resume','mirror_shape','set_work_folder','reload_models','reload_meshes','reload_capture_meshes') and not self.busy():
            self.clear_expression_preview()
        pose = cmd.get('pose', self.store.data['selected'])
        if 'work_folder' in cmd and action in ('preview','capture','generate','generate_all','regenerate',
                'prompt','prompt_checked','prepare_sculpt','sculpt','derive_mouth_close','prepare_sculpt_all','sculpt_all','apply_revision','clear_shape_history','reload_shapes','mirror','flip_angle','open_work_folder','reset_modeling_instructions','rig_start','rig_prompt','mirror_shape'):
            # Apply before writing files or queuing AI work. An invalid folder aborts the operation.
            self.set_work_folder(context,cmd['work_folder'])
            if pose in ['Neutral'] + self.store.data['poses']:
                self.store.data['selected'] = pose
        if action in ('resume', 'discard_job', 'discard_all_jobs'):
            self.scene_check(context)
        if action == 'set_auto_credit_resume':
            if cmd.get('enabled') is True and cmd.get('job'):
                self.select_interrupted_job(cmd['job'])
            self.set_credit_recovery(cmd.get('enabled'))
        elif action == 'edit':
            changes=cmd.get('config',{})
            self.edit(cmd)
            if changes.get('previewExpression') is False:
                self.clear_expression_preview()
            self.sync_expression_preview(context)
        elif action == 'mirror_shape':
            self.idle();self.scene_check(context)
            pair=model_symmetry.pair(self.store.data['poses'],pose)
            if not pair:raise ValueError('左右で対になる表情を選択してください')
            source=pair[1] if pose==pair[0] else pair[0]
            info=model_symmetry.contract(context.scene,source,pose,self.config['meshTargets'],self.store.profile(source).get('revisionSource',''),self.store.root)
            p=self.apply(context);previous=p.sculpt_mirror;p.sculpt_mirror=json.dumps(info,ensure_ascii=False)
            try:
                _,current,warnings,_=native_sculpt.preflight(context,p)
                folder,manifest=native_sculpt.prepare(context,p,native_sculpt.warning_token(current,warnings) if warnings else '')
                manifest['manual_mirror']=True;core.write_json(folder/'sculpt.json',manifest)
                native_sculpt.finish_transfer(context,p,folder,manifest)
            finally:p.sculpt_mirror=previous
            result=json.loads((folder/'result.json').read_text(encoding='utf-8'));ready=result['status']=='shape_keys_ready_for_manual_review'
            shape_revisions.complete(context.scene,folder,ready)
            self.store.profile(pose)['revisionSource']=manifest['shape_key']
            self.config.update(sculptJob=str(folder),activeOperation='sculpt')
            self.store.data['jobs'].append(dict(id=str(folder),operation='sculpt',pose=pose,phase='completed' if ready else 'interrupted',report=str(folder/'result.json')))
            if ready:
                self.schedule_sculpt_cleanup(context, str(folder), manifest)
            self.store.data['fixedMirrorResult']=dict(pose=pose,source=source,status='completed' if ready else 'needs_review',summary=result['summary'])
            self.store.log(source+' → '+pose+' / 固定Python反転造形: '+('完了' if ready else '未対応・低信頼箇所を確認してください')+'（生成AI不使用）')
            self.store.dirty=True
        elif action == 'flip_angle':
            self.run_manual_mirror(context,cmd,pose)
        elif action == 'copy_opposite_settings':
            self.idle()
            self.store.copy_opposite_settings(pose)
        elif action == 'set_work_folder':
            self.set_work_folder(context,cmd.get('path',''))
        elif action == 'confirm_character_scene':
            self.idle()
            identity=self.scene_identity(context)
            if (cmd.get('blend_file', identity[0]), cmd.get('scene', identity[1])) != identity:
                raise ValueError('開いている .blend またはシーンが変わりました。対象を確認し直してください')
            self.refresh_meshes(context)
            self.character_scene=identity
        elif action == 'duplicate_character':
            self.idle()
            if not self.config.get('workFolder'):
                raise ValueError('作業フォルダを選択してください')
            project = Path(self.config['workFolder']).resolve()
            folder = character_copy.reserve_name(project, cmd.get('name'))
            try:
                character_copy.write(self.store, folder)
                self.set_work_folder(context, str(project), folder.name)
            except Exception:
                if self.store.root != folder/'outputs':
                    shutil.rmtree(folder)
                raise
            self.store.log('キャラクターを複製しました: '+folder.name)
            return dict(duplicatedCharacter=folder.name)
        elif action in ('select_character', 'create_character'):
            folder=Path(self.config['workFolder'])
            requested=project_memory.character_name(cmd.get('name'))
            if action=='create_character':
                match=next((item for item in folder.iterdir() if item.name.casefold()==requested.casefold()),None)
                if match is not None and not match.is_dir():
                    raise ValueError('同名のファイルがあります')
                name=match.name if match is not None else requested
            else:
                if requested not in project_memory.characters(folder):
                    raise ValueError('キャラフォルダが見つかりません')
                name=requested
                match=None
            self.set_work_folder(context,str(folder),project_memory.character_name(name))
            return dict(existingCharacter=match is not None)
        elif action == 'open_default_workspace':
            self.set_work_folder(context, str(project_memory.default_workspace()))
        elif action == 'pick_work_folder':
            self.pick_work_folder()
        elif action == 'open_work_folder':
            path = Path(self.config.get('workFolder') or self.store.root)
            if not path.is_dir():
                raise ValueError('作業フォルダが見つかりません')
            desktop_integration.open_folder(str(path.resolve()),focus=not bpy.app.background)
        elif action == 'reset_modeling_instructions':
            self.reset_modeling_instructions()
        elif action == 'ui_ready':
            self.usage_due = True
        elif action in ('reload_models','reload_meshes','reload_capture_meshes'):
            self.idle()
            self.refresh_meshes(context)
            self.store.log(f'{self.scene} のメッシュ一覧を再読み込みしました（{len(self.meshes)}件）')
        elif action == 'reload':
            self.idle()
            self.refresh_meshes(context)
            self.load_dataset()
            warning = self.dataset_warning()
            if warning:
                raise ValueError(warning)
            self.import_history()
            self.store.log('このLoopcutの対象一覧と保存済み画像を再読み込み')
        elif action == 'restore_dataset_index':
            self.restore_dataset_index()
        elif action == 'capture_ue':
            self.idle()
            if not self.config.get('workFolder'):
                raise ValueError('作業フォルダを選択してください')
            self.ue_job = ue_capture.Job(self.config['workFolder'])
            self.ue_progress = None
            self.ue_job.thread.start()
        elif action in ('choose_ue_metahuman', 'cancel_ue_selection'):
            job = self.ue_job
            if (job is None or cmd.get('job') != job.token or
                    job.progress['status'] != 'awaiting_selection'):
                raise ValueError('MetaHumanの選択待ちの撮影がありません')
            if action == 'choose_ue_metahuman':
                job.select(cmd.get('candidate'))
            else:
                self.ue_job = None
        elif action == 'neutral_import':
            self.idle()
            for a in web_state.ANGLES:
                core.target_image_path(self.config['neutralPath'],a)
            self.config['captureReport'] = self.capture_binding(self.config['neutralPath'])
            self.import_history()
            self.store.log('Neutral 5画像を確認。capture.jsonがない場合、画像生成は可能・現行造形は不可です。')
        elif action == 'preview':
            self.open_capture_preview(context)
        elif action == 'capture':
            self.idle()
            if front_preview.is_open(self):
                raise ValueError('Blenderで構図を確定するか、正面プレビューを閉じてください')
            p = self.apply(context)
            result = bpy.ops.image_probe.capture(all_angles=True,display_in_blender=False)
            if result != {'FINISHED'}:
                raise ValueError(p.capture_status)
            self.config['captureReport'] = p.capture_last_report
            self.config['neutralPath'] = str(Path(p.capture_last_report).parent)
            self.store.log(p.capture_status)
        elif action == 'stop_images':
            self.stop_images(cmd)
        elif action == 'dot_images_ready':
            if cmd.get('run') and self.active_dot_run() == cmd['run']:
                self._dot_next_scan = 0
        elif action in ('resume_dot','show_dot'):
            self.dot_window_action(cmd)
        elif action in ('generate','generate_all','regenerate'):
            self.generation(cmd)
        elif action == 'select_version':
            self.idle()
            row = self.store.profile(pose)['views'][cmd['angle']]
            version = next(v for v in row['versions'] if v['id']==cmd['version'])
            self.store.add_version(pose,cmd['angle'],version)
        elif action == 'approve':
            self.idle()
            angles = cmd.get('angles', list(web_state.ANGLES))
            if not angles or any(a not in web_state.ANGLES for a in angles):
                raise ValueError('未知のアングル')
            self.store.approve(pose,angles,self.config.get('captureReport',''))
            self.store.log(pose+' / '+','.join(angles)+' ユーザー承認を保存')
        elif action == 'mirror':
            self.run_manual_mirror(context,cmd,pose)
        elif action == 'prompt_checked':
            self.idle()
            self.scene_check(context)
            mode = self.config['executionMode']
            if mode=='loopcut' and not self.has_loopcut:
                raise ValueError('Loopcut標準Astra経路はこの環境では利用できません')
            poses = self.checked_poses(context,cmd.get('checked_poses'))
            sections = ['指定した表情のみを、この順で処理してください。\n'+ ' → '.join(poses)]
            for pose in poses:
                source = model_symmetry.source_for(self.store.data,pose)
                if pose=='mouthClose':
                    sections.append('## mouthClose\n造形AIは使いません。jawOpen と jawOpen_mouthClose を本番キーに適応後、Facial Forgeの差分計算を実行してください。')
                elif source and source in poses:
                    info = dict(source_pose=source,target_pose=pose,source_key='今回完成したキー',objects=self.config['meshTargets'],shapes={},resolve_after_source_completed=True)
                    sections.append(model_symmetry.prompt(info,context.scene.name,self.config['meshTargets'],route=mode.upper(),
                                                         output_root=str(self.store.root),blend_file=bpy.data.filepath))
                else:
                    p, profile = self.bind_weights(context,pose)
                    folder,_ = model_handoff.export_modeling_prompt(context,p,pose,profile,mode.upper())
                    sections.append((folder/'prompt.md').read_text(encoding='utf-8'))
            output = self.store.root/'model-handoff'/('checked_'+uuid4().hex[:12])
            output.mkdir(parents=True)
            prompt = '\n\n---\n\n'.join(sections)
            (output/'prompt.md').write_text(prompt,encoding='utf-8')
            self.store.data.update(handoffPrompt=prompt,handoffPath=str(output/'prompt.md'),handoffTarget=mode)
            self.store.log('チェックした'+str(len(poses))+'表情のプロンプトを出力')
            self.store.dirty=True
        elif action == 'prompt':
            self.idle()
            if pose=='mouthClose':raise ValueError('mouthCloseはAIへの指示を使わず、Facial Forge内で差分計算します')
            p, profile = self.bind_weights(context,pose)
            mode=self.config['executionMode']
            if mode=='loopcut' and not self.has_loopcut:
                raise ValueError('Loopcut標準Astra経路はこの環境では利用できません')
            folder, payload=model_handoff.export_modeling_prompt(context,p,pose,profile,'LOOPCUT' if mode=='loopcut' else 'CODEX')
            paired=model_symmetry.target_for(self.store.data,pose)
            if paired:
                plan=dict(source_pose=pose,target_pose=paired,source_key='今回完成したキー（本番キーまたは今回の候補キー）',objects=self.config['meshTargets'],shapes={},resolve_after_source_completed=True)
                payload['paired_modeling_symmetry']=plan
                core.write_json(folder/'handoff.json',payload)
                with (folder/'prompt.md').open('a',encoding='utf-8') as stream:
                    stream.write('\n\n## 上の造形完了後に続ける左右対称造形\n'+model_symmetry.prompt(plan,context.scene.name,self.config['meshTargets'],route=mode.upper(),
                                                                                                      output_root=str(self.store.root),blend_file=bpy.data.filepath))
            self.store.data['handoffPrompt']=(folder/'prompt.md').read_text(encoding='utf-8')
            self.store.data['handoffPath']=str(folder/'prompt.md')
            self.store.data['handoffTarget']=mode
            self.store.log(('Loopcut' if mode=='loopcut' else 'CODEX / BlenderMCP')+'向け造形プロンプトを出力（送信・変形なし）')
        elif action in ('rig_start','rig_prompt'):
            self.idle();self.scene_check(context)
            kind=cmd.get('kind')
            if kind not in joint_skinning.KINDS:raise ValueError('目または顎を指定してください')
            p=self.apply(context)
            if action=='rig_prompt':
                folder,_=joint_skinning.export(context,self.store,kind)
                self.store.data.update(handoffPrompt=(folder/'prompt.md').read_text(encoding='utf-8'),handoffPath=str(folder/'prompt.md'),handoffTarget=self.config['executionMode'])
                self.store.log(joint_skinning.KINDS[kind]['title']+' / プロンプトを出力（送信・シーン変更なし）')
            else:
                self.require_native_sculpt()
                previous=p.rig_job
                try:folder=joint_skinning.start(context,p,self.store,kind)
                except Exception:
                    if p.rig_job and p.rig_job!=previous:
                        self.config['activeOperation']='rig'
                        self.config['rigJob']=p.rig_job
                        if (Path(p.rig_job)/'result.json').is_file():
                            self.track_rig(Path(p.rig_job),kind);self.collect_sculpt_result(context)
                    raise
                self.config['activeOperation']='rig'
                batch=self.store.data.get('sculptBatch')
                if batch and batch.get('status') in ('stopped','interrupted'):batch['status']='superseded'
                self.config['rigJob']=str(folder);self.track_rig(folder,kind)
                rig = json.loads((Path(folder)/'rig.json').read_text(encoding='utf-8'))
                self.store.log(f"{joint_skinning.KINDS[kind]['title']} / ジョイント処理開始 · "
                               f"{rig['requested_model']} / {rig['requested_effort']} / {self.config['executionMode']}")
        elif action in ('prepare_sculpt_all','sculpt_all'):
            checked = (cmd['checked_poses'] or []) if 'checked_poses' in cmd else None
            check,guard,signature=self.check_sculpt_batch(context,checked)
            if action=='sculpt_all':
                if check['warnings'] and cmd.get('warning_token')!=check['token']:
                    raise ValueError('事前点検後に警告状態が更新されました。造形を再実行してください')
                if check['warnings']:self.store.log('実行時警告（確認ダイアログなしで続行）: '+' / '.join(check['warnings']))
                self.store.data['sculptBatch']=dict(status='running',poses=check['poses'],total=check['total'],
                    completed=0,current=None,guard=guard,ignored={},jobs={},outcomes={},input_signature=signature,error='',checked='checked_poses' in cmd)
                self.start_next_sculpt(context)
        elif action=='derive_mouth_close' or (action in ('prepare_sculpt','sculpt') and pose=='mouthClose'):
            self.idle()
            self.scene_check(context)
            status=shape_revisions.mouth_close_status(context.scene,self.config['meshTargets'])
            if not status['ready']:raise ValueError(status['message'])
            if cmd.get('revision_mode'):raise ValueError('mouthCloseのAI修正は使いません。計算元を修正して再計算してください')
            if action!='prepare_sculpt':
                batch=self.store.data.get('sculptBatch')
                if batch and batch.get('status') in ('stopped','interrupted'):batch['status']='superseded'
                self.calculate_mouth_close(context)
        elif action in ('prepare_sculpt','sculpt'):
            self.require_native_sculpt()
            self.idle()
            if pose not in self.store.data['poses']:
                raise ValueError('造形する表情を選択してください')
            p, profile = self.bind_weights(context,pose,revision=dict(source_key=cmd.get('source_key','')) if cmd.get('revision_mode') else False)
            revision=None
            if cmd.get('revision_mode'):
                row=self.store.profile(pose)
                source=cmd.get('source_key') or shape_revisions.selection(context.scene,pose,self.config['meshTargets'],row.get('revisionSource',''),self.store.root)
                revision=shape_revisions.request(context,p,pose,cmd['revision_mode'],source,row.get('revisionPrompt',''))
            _, current, warnings, _ = native_sculpt.preflight(context,p)
            token = native_sculpt.warning_token(current,warnings)
            self.store.data['sculptPreflight']=dict(warnings=warnings,token=token,pose=pose)
            if action == 'sculpt':
                if warnings and cmd.get('warning_token')!=token:
                    raise ValueError('事前点検後にNeutral・対象の状態が更新されました。造形を再実行してください')
                if warnings:self.store.log('実行時警告（確認ダイアログなしで続行）: '+' / '.join(warnings))
                old_batch=self.store.data.get('sculptBatch')
                if old_batch and old_batch.get('status') in ('stopped','interrupted'):
                    old_batch['status']='superseded'
                self.launch_sculpt(context,pose,token if warnings else '',revision)
        elif action == 'clear_shape_history':
            self.start_history_clear(context,pose)
        elif action == 'reload_shapes':
            self.start_shape_reload(context,pose)
        elif action == 'apply_revision':
            self.idle()
            self.scene_check(context)
            row=self.store.profile(pose)
            chosen=cmd.get('source_key') or row.get('revisionSource','')
            fresh=shape_revisions.refresh(context.scene,pose,self.config['meshTargets'],chosen,self.store.root)
            row['revisionSource']=fresh['selection'];self.store.dirty=True
            if not any(option['key']==chosen and option['can_apply'] for option in fresh['options']):
                raise ValueError('選択した修正版は削除されたか適応できない状態です。一覧を再取得しました。適応するキーを選び直してください')
            batch=self.store.data.get('sculptBatch')
            dependency_wait=bool(batch and batch.get('status')=='interrupted' and batch.get('dependency_wait') and pose in shape_revisions.MOUTH_SOURCES)
            if dependency_wait and self.sculpt_input_signature(batch['poses'])!=batch['input_signature']:
                raise ValueError('待機中に造形条件が変更されました。開始時の設定に戻してください')
            if dependency_wait and not native_sculpt.same_guard(native_sculpt.source_guard(context,batch['ignored']),batch['guard']):
                raise ValueError('バッチ開始後のシーン変更を確認してください。計算元の適応前に造形条件を揃えてください')
            folder=self.store.root/'shape-applications'/uuid4().hex
            result=shape_revisions.apply(context,pose,chosen,self.config['meshTargets'],folder,self.store.root)
            row['revisionSource']=pose
            self.store.data['shapeApplication']=result
            batch=self.store.data.get('sculptBatch')
            if dependency_wait:
                batch['guard']=native_sculpt.source_guard(context,batch['ignored'])
                batch['input_signature']=self.sculpt_input_signature(batch['poses'])
            elif batch and batch.get('status') in ('stopped','interrupted'):batch['status']='superseded'
            self.store.log(pose+' / 修正版を本番キーへ適応。旧版を削除しました')
        elif action == 'select_interrupted_job':
            self.select_interrupted_job(cmd.get('job'))
        elif action in ('discard_job', 'discard_all_jobs'):
            self.discard_interrupted_jobs(cmd, discard_all=action=='discard_all_jobs')
        elif action == 'resume':
            if cmd.get('batch_only') is True:
                self.require_native_sculpt()
                self.idle()
                batch = self.paused_sculpt_batch()
                if not batch or batch.get('current'):
                    raise ValueError('引き継げる一括造形がありません')
                batch.update(status='running', error='')
                self.start_next_sculpt(context)
                return
            if cmd.get('job'):
                self.select_interrupted_job(cmd['job'])
            if self.config.get('activeOperation')!='rig' and self.config.get('sculptJob'):
                saved=json.loads((Path(self.config['sculptJob'])/'sculpt.json').read_text(encoding='utf-8'))
                if saved.get('reference_profile',{}).get('modeling_symmetry'):
                    self.store.log('ミラーは固定Python処理です。必要なら「反対側の表情から反転造形する」で作成してください');return
            if self.config.get('activeOperation')=='rig':
                self.require_native_sculpt();self.idle();p=self.apply(context)
                folder=joint_skinning.resume(context,p,self.config['rigJob'],self.config['executionMode'])
                manifest=json.loads((Path(folder)/'rig.json').read_text(encoding='utf-8'));self.track_rig(folder,manifest['kind'],resuming=True)
                if not cmd.get('automatic_credit_resume'):self.store.data['creditRecovery']=dict(status='running',job=str(folder),message='ジョイント処理を手動で再開しました')
                self.store.log('ジョイントとスキニングの中断処理を再開: '+manifest['kind'])
                return
            if self.config.get('sculptJob')==self.store.data.get('historyClearedJob'):
                raise ValueError('このジョブの履歴シェイプは削除済みです。新たに造形を開始してください')
            self.require_native_sculpt()
            self.idle()
            batch=self.paused_sculpt_batch()
            batch_job = batch.get('jobs', {}).get(batch.get('current')) if batch else None
            continuing=bool(batch and (
                (batch_job and Path(self.config.get('sculptJob') or '.').is_relative_to(batch_job))
                or (not batch.get('current') and not cmd.get('job') and not cmd.get('automatic_credit_resume'))))
            if continuing:
                if self.sculpt_input_signature(batch['poses'])!=batch['input_signature']:
                    raise ValueError('全表情造形の設定が変更されています。開始時の設定に戻して再開してください')
                if not batch.get('current'):
                    batch.update(status='running',error='')
                    self.start_next_sculpt(context)
                    return
            p = self.apply(context)
            job_manifest=json.loads((Path(self.config['sculptJob'])/'sculpt.json').read_text(encoding='utf-8'))
            if job_manifest['reference_profile']['pose_id']=='mouthClose':
                raise ValueError('旧方式のmouthClose造形は再開しません。計算元を本番に適応し「差分からmouthCloseを作成」を実行してください')
            expected=sculpt_route(job_manifest)
            if self.config['executionMode']!=expected:
                raise ValueError('再開元の実行先と現在の設定が一致しません')
            path=Path(self.config['sculptJob'])
            if job_retention.archived(self.store.root, str(path)):
                raise ValueError('この造形ジョブは完了し、保存済みです')
            try:finished=json.loads((path/'result.json').read_text(encoding='utf-8'))
            except (OSError,ValueError):finished={}
            if finished.get('status')=='shape_keys_ready_for_manual_review':
                if job_manifest.get('symmetry_transfer'):
                    self.store.log('固定反転は完了済みです。生成AIによる再開・修正は行いません');return
                record=json.loads((path/'run-state.json').read_text(encoding='utf-8'));native_sculpt.validate_resume(context,job_manifest,record)
                if job_manifest.get('quality_review') and any(row.get('job')==job_manifest['production_job'] and row.get('status') in ('ready','applied') for row in shape_revisions.records(context.scene)):
                    self.store.log('独立確認は完了済みです。造形・確認の再実行は行いません')
                    return
                if continuing:batch.update(status='running',error='')
                pose_id=job_manifest['reference_profile']['pose_id']
                job=dict(id=str(path),operation='sculpt',pose=pose_id,phase='running',report=str(path/'result.json'))
                if job_manifest.get('quality_review'):
                    self.native_job=job;self.store.data['jobs'].append(job);self.collect_sculpt_result(context)
                else:self.start_quality_review(context,job)
                self.store.log('完了済み工程から独立確認を再開: '+pose_id)
                return
            if job_manifest.get('quality_review') and not job_manifest.get('attachment_views'):
                path=Path(self.config['sculptJob']);record=json.loads((path/'run-state.json').read_text(encoding='utf-8'))
                native_sculpt.validate_resume(context,job_manifest,record)
                if not quality_review.inputs_valid(job_manifest):
                    production=Path(job_manifest['production_job']);original=json.loads((production/'sculpt.json').read_text(encoding='utf-8'))
                    original['quality_sources']=quality_review.freeze(p,original['reference_profile'],production)
                    core.write_json(production/'sculpt.json',original);quality_review.bind_store(production,self.store,original['reference_profile']['pose_id'])
                    job_manifest['quality_sources']=json.loads((production/'sculpt.json').read_text(encoding='utf-8'))['quality_sources']
                    core.write_json(path/'sculpt.json',job_manifest);self.store.log('確認画像を現在指定のNeutralと表情意図から再固定しました')
                folder=quality_review.dispatch(context,p,path,job_manifest,expected)
            else:
                _, resume = sculpt_handlers(expected)
                folder = resume(context,p)
            manifest=json.loads((Path(folder)/'sculpt.json').read_text(encoding='utf-8'))
            resumed_pose=manifest['reference_profile']['pose_id']
            self.native_job=dict(id=str(folder),operation='sculpt',phase='running',pose=resumed_pose,report=str(folder/'result.json'))
            if manifest.get('quality_review'):
                self.native_job['quality_round']=manifest['quality_round']
            self.store.data['jobs'].append(self.native_job)
            if continuing:
                batch.update(status='running',error='')
            if not cmd.get('automatic_credit_resume'):
                self.store.data['creditRecovery']=dict(status='running',job=str(folder),message='手動で再開しました')
            self.store.log('保存済み造形ジョブを再開: '+resumed_pose)
        elif action == 'stop':
            if self.ue_job:
                raise ValueError('UE撮影の完了を待ってください')
            if self.history_clear_job:raise ValueError('履歴クリアは完了までお待ちください')
            if self.active_dot_run():
                self.stop_images(dict(run=self.active_dot_run(),scope='batch'))
                return
            self.set_credit_recovery(False)
            batch=self.store.data.get('sculptBatch')
            if batch and batch.get('status')=='running':
                batch['status']='stopping' if self.native_job or native_loopcut.active() or codex_sculpt.active() else 'stopped'
            progress=self.store.data.get('generationProgress')
            if progress and progress['status'] in ('queued','running','stopping'):
                progress['cancelled']+=sum(len(item['angles']) for item in self.pending)
                progress['status']='stopping' if self.thread else 'stopped'
            self.pending.clear()
            if self.probe:
                self.probe.stop()
            legacy_probe = getattr(addon(), '_probe', None)
            if legacy_probe and addon().settings().running:
                legacy_probe.stop()
            if codex_sculpt.active():
                codex_sculpt.stop()
            if native_loopcut.active():
                from loopcut import agent
                native_loopcut.stop_steering()
                agent.stop()
            self.store.log('停止を要求しました。処理終了を待っています')
        elif action == 'usage':
            self.usage_due = True
        elif action == 'auto_codex':
            self.idle()
            self.codex_path=core.locate_codex()
            self.usage_due=True
            self.start_model_catalog()
        elif action == 'consultation_settings':
            self.store.data['consultationSettings'] = self.consultation_settings(cmd)
        elif action in ('consult_codex', 'send'):
            self.send_prompt(cmd)
        else:
            raise ValueError('未対応の操作: ' + action)
        self.store.dirty=True

    def publish(self, context):
        core.modeling_route = self.config['executionMode']
        self.sync_meshes(context)
        self.sync_expression_preview(context)
        dataset_warning = self.dataset_warning()
        if not dataset_warning:
            self.store.sync_mirror_approvals()
        data=self.store.public()
        data.pop('consultationSession', None)
        data['consultationBusy'] = self.store.root in self.consultations
        data['consultationScope'] = hashlib.sha256(str(self.store.root).encode()).hexdigest()
        data['steeringTarget'] = self.steering_target()
        data['imageStop'] = self.image_stop_state()
        if data.get('generationProgress', {}).get('dot_run'):
            data['generationProgress'] = {key:value for key,value in data['generationProgress'].items()
                                          if key!='dot_items'}
        data['modelCatalogs'] = core.model_catalogs
        data['modelCatalogStatus'] = self.catalog_status
        data['modelCatalogSource'] = self.catalog_source
        data['automaticModels'] = {}
        data['modelSelectionErrors'] = {}
        for stage, mode, model, effort in (
            ('REFERENCE_IMAGE','imageModelMode','imageManualModel','imageManualEffort'),
            ('MODEL_EDIT','modelMode','manualModel','manualEffort'),
        ):
            try:
                data['automaticModels'][stage] = core.choose_model('AUTO',stage)
            except ValueError as exc:
                if self.config[mode] == 'AUTO':
                    data['modelSelectionErrors'][stage] = str(exc)
            if self.config[mode] == 'MANUAL':
                try:
                    core.choose_model('MANUAL',stage,self.config[model],self.config[effort])
                except ValueError as exc:
                    data['modelSelectionErrors'][stage] = str(exc)
            if stage in data['modelSelectionErrors'] and self.catalog_status.get(self.catalog_source)=='loading':
                data['modelSelectionErrors'][stage] = 'モデル一覧を取得中…'
        c=self.config
        data.update(version=core.VERSION,meshes=self.meshes,scene=context.scene.name,
                    queued=sum(len(item['angles']) for item in self.pending),queued_requests=len(self.pending),
                    busy=self.busy() or self._mirror_progress is not None,sculptBusy=native_loopcut.active(),codexSculptBusy=codex_sculpt.active(),
                    neutralImages={a:self.store.asset(core.target_image_path(c['neutralPath'],a))
                                   for a in web_state.ANGLES if self.neutral_exists(a)},
                    commands=self.command_results[-20:])
        p=addon().settings()
        data['ueCapture'] = self.ue_job.progress if self.ue_job else self.ue_progress
        data['captureLook']=('テクスチャON' if c.get('captureTextures',True) else 'テクスチャOFF')+' / '+capture.LIGHTING_LABELS.get(c.get('captureLighting'), 'フラットライト')
        data['frontPreviewOpen'] = front_preview.is_open(self)
        folder=c.get('workFolder','')
        if self.store.read_only:status='missing';message=self.workspace_problem
        elif data.get('neutralImages') or c.get('captureReport') or data.get('jobs') or any(row.get('versions') for profile in data['reviews'].values() for row in profile['views'].values()):status='loaded';message='保存済みの画像・進捗を読み込みました'
        elif c.get('datasetPath') or c.get('neutralPath') or c.get('meshTargets') or c.get('overallMemo'):status='configured';message='表情集・設定を読み込みました（画像・造形の進捗はありません）'
        else:status='empty';message='作業フォルダ内に画像・進捗がありません。空の状態で表示しています。'
        data['projectStatus']=dict(status=status,message=message,path=folder)
        data['characterScope']=self.character_scope
        data['characters']=project_memory.characters(folder) if folder and not self.store.read_only else []
        data['characterSceneConfirmed']=self.character_scene==self.scene_identity(context)
        data['blendFile']=bpy.data.filepath
        pose = self.store.data['selected']
        pair=model_symmetry.pair(data['poses'],pose)
        mirror_source=(pair[1] if pose==pair[0] else pair[0]) if pair else None
        ready=False
        if mirror_source:
            options=shape_revisions.inventory(context.scene,mirror_source,c['meshTargets'],self.store.root)
            chosen=shape_revisions.select_option(options,mirror_source,self.store.profile(mirror_source).get('revisionSource',''))
            ready=any(r['key']==chosen and not r['missing'] and not r['target_mismatch'] and r['status'] in ('original','ready','applied') and c['deformPrimary'] in r['objects'] for r in options)
        data['fixedMirrorAvailable']=dict(ready=ready,source=mirror_source)
        data['historyShapeCount']=sum(len(names) for names in shape_revisions.history_plan(context.scene,pose,self.store.root).values()) if pose!='Neutral' else 0
        data['resumeInvalidated']=bool(c.get('sculptJob') and c['sculptJob']==self.store.data.get('historyClearedJob'))
        data['shapeOptions']=shape_revisions.inventory(context.scene,pose,c['meshTargets'],self.store.root) if pose!='Neutral' else []
        data['sculptSymmetryTargets']={target:source for target in self.store.data['poses'] if (source:=model_symmetry.source_for(self.store.data,target))}
        data['rigAvailability']={kind:joint_skinning.availability(self.store,kind) for kind in joint_skinning.KINDS}
        data['rigBusy']=bool(self.rig_job)
        data['rigKind']=self.rig_job['kind'] if self.rig_job else None
        data['activeSculpt']=None
        if self.native_job:
            round_=self.native_job.get('quality_round')
            data['activeSculpt']=dict(pose=self.native_job['pose'],qualityRound=round_,
                                      qualityTotal=quality_review.MAX_ROUNDS)
        data['rigKind']=self.rig_job['kind'] if self.rig_job else None
        data['mouthClose']=shape_revisions.mouth_close_status(context.scene,c['meshTargets']) if pose=='mouthClose' else None
        preferred=self.store.profile(pose).get('revisionSource','') if pose!='Neutral' else ''
        data['revisionSelection']=shape_revisions.selection(context.scene,pose,c['meshTargets'],preferred,self.store.root) if pose!='Neutral' else ''
        data['datasetWarning']=dataset_warning
        data['canRestoreDatasetIndex']=bool(dataset_warning and self.dataset_recovery_target())
        dataset=self.dataset_manifest()
        data['referenceImages']=({a:self.store.asset(dataset.parent/'poses'/pose/(a+'.png')) for a in web_state.ANGLES}
                                 if dataset and not dataset_warning else {})
        data['codexPath']=self.codex_path
        data['folderPicking']=self.folder_picker is not None
        data['connection']=dict(loopcut=self.has_loopcut,codex=Path(self.codex_path).is_file(),ue=False)
        try:
            data['usage']=json.loads(p.usage_snapshot) if p.usage_snapshot else {}
        except ValueError:
            data['usage']={}
        data['usageStatus']=p.usage_status
        jobdir=Path(self.current_job()) if self.current_job() else None
        data['resumeJob']=self.current_job()
        data['sculptArchived'] = bool(jobdir and self.config.get('activeOperation') != 'rig'
                                      and job_retention.archived(self.store.root, str(jobdir)))
        data['discardableJobs'] = ([] if self.store.read_only or self.busy() else
                                        self.interrupted_job_options())
        options = data['discardableJobs']
        data['currentInterruptedJob'] = options[0]['id'] if options else ''
        if jobdir:
            for name,key in [('chat.json','chat'),('result.json','sculptResult'),('run-state.json','checkpoint')]:
                try:
                    data[key]=json.loads((jobdir/name).read_text(encoding='utf-8'))
                except (OSError,ValueError):
                    pass
            if (self.config.get('activeOperation') == 'rig'
                    and (data.get('rigResult') or {}).get('backup_file') == str(jobdir/'before-rig.blend')
                    and data.get('sculptResult', {}).get('operation') == joint_skinning.OPERATION):
                data['rigResult'] = data['sculptResult']
        self.transport.publish(data,self.store.assets)
        self.clean_history_transport_folders()

    def current_job(self):
        return self.config.get('rigJob','') if self.config.get('activeOperation')=='rig' else self.config.get('sculptJob','')

    def track_rig(self,folder,kind,resuming=False):
        self.rig_job=dict(id=str(folder),operation='rig',pose='rig_'+kind,kind=kind,phase='running',report=str(Path(folder)/'result.json'))
        self.store.data['jobs'].append(self.rig_job)
        if not resuming and self.config.get('autoResumeAfterCredits') is True:
            self.store.data['creditRecovery']=dict(status='armed',job=str(folder),message='利用枠による停止時に自動再開します')

    def neutral_exists(self, angle):
        try:
            core.target_image_path(self.config['neutralPath'],angle)
            return True
        except (OSError,ValueError):
            return False

    def steering_target(self):
        if not self.native_job or self.rig_job or self.native_job.get('phase') != 'running':
            return None
        target = native_loopcut.steering_target(self.native_job['id'])
        return dict(target, pose=self.native_job['pose']) if target else None

    @staticmethod
    def consultation_settings(settings):
        model, effort = settings.get('model', ''), settings.get('effort', '')
        if not isinstance(model, str) or not isinstance(effort, str):
            raise ValueError('モデルまたはウエイトの形式が不正です。')
        if model:
            entry = next((row for row in core.model_catalogs.get('codex', ()) if row['model'] == model), None)
            if entry is None:
                raise ValueError('個別相談のモデルを選び直してください。')
            if effort and (effort not in core.MODEL_EFFORTS or effort not in entry['efforts']):
                raise ValueError('選択したモデルはこのウエイトに対応していません。')
        elif effort:
            raise ValueError('ウエイトを指定するには先にモデルを選択してください。')
        return dict(model=model, effort=effort)

    def send_prompt(self, command):
        request = command.get('request_id')
        if not isinstance(request, str) or not re.fullmatch(r'[0-9a-f-]{36}', request):
            raise ValueError('送信リクエストの識別子が不正です。')
        if request in self.prompt_receipts:
            return
        if command['action'] == 'consult_codex':
            self.start_consultation(command)
        else:
            target = self.steering_target()
            if not target or target['id'] != command.get('target'):
                raise ValueError('造形対象が切り替わりました。対象を確認してから送信してください。')
            from loopcut import agent
            text = str(command.get('text', '')).strip()
            if not text or len(text) > 12000 or not agent.send(text):
                raise ValueError('造形への追加指示を送信できませんでした。')
            self.store.log(target['pose']+' の造形へ追加指示を送信')
        self.prompt_receipts[request] = None
        if len(self.prompt_receipts) > 256:
            del self.prompt_receipts[next(iter(self.prompt_receipts))]

    def start_consultation(self, command):
        text = str(command.get('text', '')).strip()
        if not text or len(text) > 12000:
            raise ValueError('個別プロンプトは1〜12000文字で入力してください。')
        if not Path(self.codex_path or '').is_file():
            raise ValueError('Codexを検出できません。接続先を再検出してください。')
        root = self.store.root
        if root in self.consultations:
            raise ValueError('このキャラのCodexの返信を待っています。')
        settings = self.consultation_settings(self.store.data.get('consultationSettings', {}))
        previous = self.store.data.get('consultationAppliedSettings', {})
        pose = self.store.data['selected']
        views = self.store.data['reviews'].get(pose, {}).get('views', {})
        progress = self.store.data.get('generationProgress') or {}
        snapshot = dict(pose=pose, names=self.store.data['poses'],
                        history={angle: dict(versions=len(row['versions']), selected=next(
                            (i for i, version in enumerate(row['versions'], 1)
                             if version['id'] == row['selected']), None))
                            for angle, row in views.items()},
                        generation={key:progress[key] for key in
                            ('status','stage','total','completed','failed','cancelled') if key in progress})
        job = self.native_job or self.rig_job
        if job:
            snapshot['running_job'] = {key: job[key] for key in ('pose','phase','operation','kind') if key in job}
        snapshot['captured_at_utc'] = core.datetime.now(core.timezone.utc).isoformat()
        folder = self.store.path.parent / 'consultation'
        folder.mkdir(exist_ok=True)
        binary, session = self.codex_path, self.store.data.get('consultationSession')
        if session and any(previous.get(key) and not settings[key] for key in settings):
            session = None
            self.store.log('既定の設定を使うため、新しい個別相談を開始します。')
        result = queue.Queue(maxsize=1)

        def work():
            try:
                result.put((True, consultation.ask(binary, folder, session, snapshot, text, **settings)))
            except subprocess.TimeoutExpired:
                result.put((False, 'Codexの応答待ちがタイムアウトしました。'))
            except (OSError, ValueError, RuntimeError) as exc:
                result.put((False, str(exc)))

        self.consultations[root] = (command['request_id'], result, settings)
        threading.Thread(target=work, daemon=True).start()
        self.store.log('Codexへ個別相談（'+(settings['model'] or '既定')+' / '+(settings['effort'] or '既定')+'） → '+text)

    def collect_consultation(self):
        pending = self.consultations.get(self.store.root)
        if not pending:
            return
        request_id, result, settings = pending
        try:
            ok, value = result.get_nowait()
        except queue.Empty:
            return
        del self.consultations[self.store.root]
        if ok:
            session, reply = value
            self.store.data['consultationSession'] = session
            self.store.data['consultationAppliedSettings'] = settings
            self.store.log('Codexの返信 → '+reply)
        else:
            self.store.log('個別プロンプトのエラー → '+value, attention=True)
        self.store.data['consultationResult'] = dict(id=request_id, ok=ok)

    def tick(self):
        if self.closed:
            return None
        try:
            with self.context_scope():
                context=bpy.context
                self.sync_meshes(context)
                try:
                    self.poll_folder_picker(context)
                except (OSError, ValueError) as exc:
                    self.store.log(str(exc))
                    if self.store.read_only:
                        self.workspace_problem = str(exc)
                # At most one command per tick, avoiding an unbounded UI stall.
                try:
                    cmd=self.transport.commands.get_nowait()
                except queue.Empty:
                    cmd=None
                if cmd:
                    previous = copy.deepcopy(self.store.data) if cmd['action']=='edit' else None
                    try:
                        result=self.execute(context,cmd)
                        self.command_results.append(dict(id=cmd['id'],ok=True,**(result if isinstance(result,dict) else {})))
                    except Exception as exc:
                        if previous is not None:
                            self.store.data = previous
                        self.command_results.append(dict(id=cmd['id'],ok=False,error=str(exc)))
                        self.store.log('エラー: '+str(exc))
                    else:
                        if cmd['action']=='duplicate_character':
                            self.publish(context)
                self.collect_model_catalog()
                if not self.store.read_only:
                    self.collect_consultation()
                    self.poll_ue_capture()
                    self.process_generation()
                    self.refresh_usage_if_due()
                    self.poll_history_clear()
                    codex_sculpt.poll(context,addon().settings())
                    self.collect_sculpt_result(context)
                    self.tick_credit_recovery(context)
                    if self.store.dirty:
                        self.store.save()
                self.publish(context)
        except Exception as exc:
            self.store.log('workspace監視: '+str(exc))
        return .25

    def close(self):
        if self.busy() or any(result.empty() for _, result, _ in self.consultations.values()):
            raise RuntimeError('Facial Forgeの処理が終了してから再読み込みしてください')
        front_preview.close(self)
        self.expression_preview.restore()
        self.closed=True
        if self.folder_picker:
            self.folder_picker.terminate()
            self.folder_picker.communicate(timeout=5)
            self.folder_picker=None
        if bpy.app.timers.is_registered(self.timer):
            bpy.app.timers.unregister(self.timer)
        self.store.save()
        self.remember_project()
        self.transport.close()
        core.workspace_model_source = None


def active():
    return _runtime is not None and _runtime.busy()


def stop_server():
    global _runtime
    if _runtime:
        _runtime.close()
        _runtime=None


def open_window(url):
    # Browser app mode keeps the HTML in its own OS window, without installing Qt.
    for relative in ('Microsoft/Edge/Application/msedge.exe','Google/Chrome/Application/chrome.exe'):
        for base in (os.environ.get('PROGRAMFILES(X86)'),os.environ.get('PROGRAMFILES'),os.environ.get('LOCALAPPDATA')):
            if base and (Path(base)/relative).is_file():
                if os.name=='nt':
                    from . import taskbar_win32
                    before=taskbar_win32.browser_windows()
                subprocess.Popen([str(Path(base)/relative),'--app='+url,'--new-window','--window-size=1600,1000'],
                                 creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
                if os.name=='nt':
                    taskbar_win32.apply_to_new_window(before,Path(__file__).parent/'web'/'facialforge.ico')
                return
    webbrowser.open(url,new=1)


class FF_OT_workspace(bpy.types.Operator):
    bl_idname='image_probe.workspace'
    bl_label='Open Facial Forge'

    def execute(self, context):
        global _runtime
        try:
            if _runtime is None:
                _runtime=Runtime(context)
            elif _runtime.window != context.window:
                _runtime.idle()
                if front_preview.is_open(_runtime):
                    raise ValueError('正面プレビューを閉じてから別のウィンドウで開いてください')
                _runtime.window = context.window
            if not bpy.app.timers.is_registered(_runtime.timer):
                # Keep servicing the browser when Blender opens another .blend file.
                bpy.app.timers.register(_runtime.timer,first_interval=.2,persistent=True)
            open_window(_runtime.url)
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'},str(exc))
            return {'CANCELLED'}


CLASSES=(FF_OT_workspace,)
