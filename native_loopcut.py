"""Dispatch through Loopcut's own agent/session/tools. No Forge app-server client."""
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import bpy
from . import anatomy_contract, core, model_handoff, weights_core, weights_ui, auto_recovery

_job = None


@contextmanager
def scoped_environment(values):
    old = {key: os.environ.get(key) for key in values}
    try:
        os.environ.update(values)
        yield
    finally:
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def active():
    return _job is not None


def steering_target(folder):
    if not _job or not _job.get('steering_id') or not _job.get('sculpt') or str(_job['folder']) != folder:
        return None
    from loopcut import state
    session = _job['session']
    if state.session() is not session or not session.get('busy'):
        return None
    return dict(id=_job['steering_id'], model=_job['model'], effort=_job['effort'])


def stop_steering():
    if _job:
        _job['steering_id'] = None


def export_chat(folder, session, running=False):
    """Local export of visible conversation; never an additional model request."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    items = [{k: item[k] for k in ('kind', 'text', 'name', 'summary', 'code', 'status', 'output', 'error')
              if k in item} for item in list(session.get('items', []))]
    replies = [str(i.get('text', '')) for i in items if i.get('kind') == 'assistant' and i.get('text')]
    # The display items include intermediate replies/errors even when messages are incomplete.
    response = '\n\n'.join(replies)
    if not response:
        response = '\n\n'.join(m['content'] for m in session.get('messages', [])
                                if m.get('role') == 'assistant' and isinstance(m.get('content'), str))
    (folder/'response.txt').write_text(response, encoding='utf-8')
    (folder/'response.md').write_text(response, encoding='utf-8')
    core.write_json(folder/'chat.json', {'session_id': session.get('id'), 'title': session.get('title'),
                     'running': running, 'turn_outcome': session.get('turn_outcome'),
                     'usage': session.get('usage'), 'items': items, 'assistant_response': response})
    lines = ['Loopcut conversation: ' + str(session.get('title', '')),
             'Session: ' + str(session.get('id', '')), 'Running: ' + str(running)]
    for item in items:
        lines.extend(['', '[' + str(item.get('kind', '')) + '] ' + str(item.get('status', ''))])
        for key in ('name', 'summary', 'text', 'code', 'output', 'error'):
            if item.get(key):
                value = item[key]
                lines.append(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str))
    (folder/'chat.txt').write_text('\n'.join(lines), encoding='utf-8')
    return str(folder)


def start(context, p):
    global _job
    from loopcut import agent, conversations, state, config
    if active() or state.session()['busy'] or p.running:
        raise RuntimeError('LoopcutまたはFacial Forgeの実行完了を待ってください')
    binary = bpy.path.abspath(p.codex_binary or core.locate_codex())
    if not Path(binary).is_file():
        raise RuntimeError('Codex実行ファイルを指定してください')
    current, warnings = model_handoff.check(context, p)
    profile = weights_ui.bound_profile(p)
    folder = model_handoff.output_folder(p, 'native-loopcut')
    model, effort = core.choose_model(p.model_mode, 'MODEL_EDIT', p.manual_model, p.manual_effort)
    payload = {'route': 'loopcut.agent.send -> native Loopcut agent/tools',
               'operation': 'read_only', 'requested_model': model, 'requested_effort': effort,
               'source_state': current, 'warnings': warnings, 'reference_profile': profile,
               'additional_instructions': model_handoff.additional_instructions(p),
               'anatomy': anatomy_contract.contract(), 'mcp_used': False}
    prompt = ('''Facial Forge: Loopcut標準経路の読み取り専用接続テスト。
今回は一切造形しない。標準get_scene_infoをちょうど1回呼び、実在するメッシュ名を報告する。
それ以外のツール、run_python/run_blender、シェル、ファイル編集、シェイプキー作成、
画像生成・レンダー・外部MCPは禁止。追加指示は将来の造形に関する文脈であり編集許可ではない。
以下の対象・重み・補助メッシュ指示を短く解釈し、jawOpenの解剖学的な造形計画と
造形後の検査計画を返す。現在の形状や解剖学の合否は認定しない。
対象不足や基準変更があれば明示する。最後にFF_NATIVE_READONLY_OKと記載する。
設定:\n''' + json.dumps({k: payload[k] for k in ('source_state', 'warnings', 'additional_instructions')}, ensure_ascii=False)
              + '\n' + (weights_core.prompt_section(profile) if profile else '参照重み未設定。設定済みと仮定しない。')
              + '\n' + anatomy_contract.prompt_section())
    core.write_json(folder/'request.json', payload)
    (folder/'prompt.md').write_text(prompt, encoding='utf-8')
    return dispatch(context, p, folder, current, prompt, model, effort)


def dispatch(context, p, folder, current, prompt, model, effort, sculpt=None, images=None, resume_session=None):
    """Shared native transport; sculpting still uses Loopcut's standard tools."""
    if sculpt and sculpt.get('reference_profile',{}).get('modeling_symmetry'):raise ValueError('ミラー造形は固定Python処理のみです。AIには送信しません')
    global _job
    from loopcut import agent, conversations, state, config, attachments
    if active() or state.session()['busy'] or p.running:
        raise RuntimeError('LoopcutまたはFacial Forgeの実行完了を待ってください')
    binary = bpy.path.abspath(p.codex_binary or core.locate_codex())
    old = state.session()
    conversations.save(old)
    session = state.replace(resume_session) if resume_session is not None else state.reset()
    # User explicitly requested unattended execution for this scoped sculpt task.
    session['auto_run'] = bool(sculpt)
    session['title'] = 'Facial Forge — '+sculpt.get('title',sculpt['reference_profile']['pose_id']+'造形') if sculpt else 'Facial Forge — 標準経路・読取テスト'
    p.native_report = str(folder/'result.json')
    environment = scoped_environment({'LOOPCUT_CODEX_APP': 'on', 'LOOPCUT_CODEX_BIN': binary,
                                     'LOOPCUT_CODEX_MODEL': model, 'LOOPCUT_CODEX_EFFORT': effort,
                                     'LOOPCUT_BASE_URL': config.CHATGPT_PLAN_BASE_URL,
                                     'LOOPCUT_WORKER_BASE_URL': config.CHATGPT_PLAN_BASE_URL,
                                     'LOOPCUT_ORCH_BASE_URL': config.CHATGPT_PLAN_BASE_URL,
                                     'LOOPCUT_ROUTER': 'false', 'LOOPCUT_ORCHESTRATE': 'false',
                                     'LOOPCUT_SINGLE_CRAFT': 'false',
                                     'LOOPCUT_AUTO_RUN': 'true' if sculpt else 'false'})
    environment.__enter__()
    item_start=len(session.get('items',[]))
    prior_errors=[i for i in session.get('items',[]) if i.get('kind')=='error']
    try:
        problems = attachments.add(session, images or [])
        if problems:
            raise RuntimeError('参照画像の添付に失敗: ' + ' / '.join(problems))
        if resume_session is not None and state.can_resume(session):
            sent = agent.resume()
        else:
            sent = agent.send(prompt)
        if not sent:
            raise RuntimeError('Loopcut標準送信が拒否されました: ' + str(session.get('items', [])[-1:]))
        turn = session.get('turn')
        app = getattr(turn, 'codex', None)
        configured = {'model': getattr(app, 'model', None), 'effort': getattr(app, 'effort', None)}
        if configured != {'model': model, 'effort': effort}:
            agent.stop()
            raise RuntimeError('Loopcut側のモデル設定が指定と一致しません: ' + str(configured))
    except Exception as exc:
        environment.__exit__(None, None, None)
        conversations.save(session)
        p.native_chat_export = export_chat(folder, session, session.get('busy', False))
        core.write_json(folder/'result.json', {'status':'error', 'error':str(exc),
                         'session_id':session['id'], 'quota_exhausted':auto_recovery.quota_error(str(exc)), 'user_approved':False})
        if sculpt:
            from . import native_sculpt
            checkpoint=dict(phase='interrupted',session_id=session['id'],codex_thread=session.get('codex_thread'),model=model,effort=effort)
            try:
                if sculpt.get('operation')=='joint_skinning':
                    from . import joint_skinning
                    checkpoint['state_hash']=joint_skinning.digest(joint_skinning.snapshot(bpy.data.scenes[sculpt['source_scene']]))
                else:checkpoint['geometry_hashes']=native_sculpt.geometry(sculpt,bpy.data.scenes[sculpt['source_scene']])[1]
            except Exception as geometry_error:checkpoint['geometry_error']=str(geometry_error)
            core.write_json(folder/'run-state.json',checkpoint)
        session['auto_run'] = False
        if not session['busy']:
            state.replace(old)
        raise
    _job = {'folder': folder, 'session': session, 'before': current,
            'steering_id': uuid4().hex,
            'configured': configured, 'model': model, 'effort': effort,
            'sculpt': sculpt,
            'item_start':item_start,'prior_errors':prior_errors,'last_export': 0,
            'last_usage': time.monotonic(),
            'resumed': resume_session is not None,
            'previous_session_id': old['id'], 'started': time.monotonic(), 'environment': environment}
    p.native_report = str(folder/'result.json')
    p.native_chat_export = export_chat(folder, session, True)
    p.native_status = 'Loopcut標準経路で実行中: ' + model + ' / ' + effort
    save_checkpoint(_job,'running')
    from . import usage_status
    usage_status.refresh(p)
    if not bpy.app.background:
        bpy.app.timers.register(poll, first_interval=0.5)
    return folder


def save_checkpoint(job, phase, result=None):
    if not job.get('sculpt'):
        return
    from . import native_sculpt
    manifest = job['sculpt']
    payload = {'phase':phase, 'session_id':job['session']['id'],
               'codex_thread':job['session'].get('codex_thread'), 'model':job['model'], 'effort':job['effort'],
               'turn_outcome':job['session'].get('turn_outcome'), 'updated_at':time.time(),
               'result_status':(result or {}).get('status')}
    try:
        scene = bpy.data.scenes[manifest['source_scene']]
        if manifest.get('operation')=='joint_skinning':
            from . import joint_skinning
            payload['state_hash']=joint_skinning.digest(joint_skinning.snapshot(scene))
        else:payload['geometry_hashes'] = native_sculpt.geometry(manifest,scene)[1]
    except Exception as exc:
        payload['geometry_error'] = str(exc)
    core.write_json(job['folder']/'run-state.json',payload)


def resume_sculpt(context,p):
    from loopcut import conversations,state
    from . import native_sculpt
    if active() or state.session()['busy'] or p.running:
        raise ValueError('現在の処理が終了してから再開してください')
    folder,manifest,scene = native_sculpt.load_job(bpy.path.abspath(p.native_sculpt_job))
    if not (folder/'run-state.json').is_file():
        raise ValueError('このジョブには再開記録がありません。再開は0.12.0以降に開始したジョブで利用できます')
    record = json.loads((folder/'run-state.json').read_text(encoding='utf-8'))
    if record.get('phase') == 'completed':
        raise ValueError('このジョブは完了済みです。追加キーを操作して確認してください')
    native_sculpt.validate_resume(context,manifest,record)
    old = state.session()
    session = old if old['id'] == record['session_id'] else conversations.load(record['session_id'])
    if not session.get('codex_thread') and record.get('codex_thread'):
        session['codex_thread']=record['codex_thread']
    if not session.get('codex_thread'):
        # A quota/auth rejection can precede thread creation. The untouched initial
        # request can safely be tried again in this same Loopcut session.
        stats,hashes=native_sculpt.geometry(manifest,scene)
        if manifest.get('initial_key_hashes'):
            untouched=hashes==manifest['initial_key_hashes']
        elif (manifest.get('revision') or {}).get('mode')=='edit':
            # Older revision jobs saved source hashes before initial-key hashes existed.
            revision=manifest['revision'];untouched=True
            for name,digest in hashes.items():
                source=next((r for r in revision['shapes'].get(name,[]) if r['key']==revision['source_key']),None)
                untouched=untouched and (digest==source['coordinates_sha256'] if source else stats[name]['moved_vertices']==0)
        else:untouched=not any(row['moved_vertices'] for row in stats.values())
        if not untouched:
            raise ValueError('形状は編集されていますがCodex会話IDがありません。ログを確認してください')
    if record.get('codex_thread') and record['codex_thread'] != session['codex_thread']:
        raise ValueError('再開元の会話IDが一致しません')
    context.window.scene = scene
    continuation = ('Facial Forgeの中断した造形を現在のキー形状から継続してください。'
                    'バックアップやキーの作り直し・初期化・完了済み処理の反復は行わず、未完了の作業だけを続けます。'
                    '比較レンダーは不要です。参照設定と追加指示は以前の依頼を引き継いでください。')
    if manifest.get('symmetry_transfer') or manifest.get('quality_review'):continuation+='\n'+native_sculpt.make_prompt(folder,manifest)
    images=None
    if not session.get('codex_thread'):
        continuation=(folder/'prompt.md').read_text(encoding='utf-8')
        images=[]
        for angle,view in manifest.get('attachment_views',manifest['reference_profile']['views']).items():
            if not view['enabled']:continue
            image=folder/('reference_'+angle+'.png')
            if not image.is_file():image=Path(view['image'])
            if weights_core.sha(image)!=view['image_sha256']:raise ValueError('再開用の参照画像が変更されています: '+angle)
            images.append(str(image))
    return dispatch(context,p,folder,manifest['source_state'],continuation,record['model'],record['effort'],
                    sculpt=manifest,resume_session=session,images=images)


def log_evidence(session):
    from loopcut import workspace
    ws = workspace.ensure(session)
    files = sorted((ws / workspace.OWN / 'codex').glob('turn-*.jsonl'))
    messages = []
    for file in files:
        for line in file.read_text(encoding='utf-8').splitlines():
            try:
                entry = json.loads(line)
                msg = json.loads(entry['raw'])
                messages.append((entry.get('dir'), msg))
            except (ValueError, KeyError, TypeError):
                continue
    tools, thread_settings, turn_settings, prohibited_items = [], [], [], []
    tool_requests, tool_results = {}, []
    requests = {}
    for direction, msg in messages:
        if direction == 'out' and msg.get('method') in ('thread/start', 'thread/resume', 'turn/start'):
            requests[str(msg.get('id'))] = msg['method']
            if msg['method'] == 'turn/start':
                params = msg.get('params', {})
                turn_settings.append({'request_id': str(msg.get('id')), 'model': params.get('model'),
                                      'effort': params.get('effort'), 'accepted': False})
        if direction == 'in' and str(msg.get('id')) in requests and 'result' in msg:
            r = msg['result']
            if requests[str(msg['id'])] == 'turn/start':
                for setting in turn_settings:
                    if setting['request_id'] == str(msg['id']):
                        setting['accepted'] = True
            else:
                thread_settings.append({k: r.get(k) for k in ('model', 'reasoningEffort')})
        if direction == 'in' and msg.get('method') == 'item/tool/call':
            tools.append(msg.get('params', {}).get('tool'))
            tool_requests[str(msg.get('id'))] = msg.get('params', {}).get('tool')
        if direction == 'out' and str(msg.get('id')) in tool_requests and 'result' in msg:
            result = msg['result']
            content = result.get('contentItems', [])
            scene_read = False
            for item in content:
                try:
                    data = json.loads(item.get('text', ''))
                    if isinstance(data, dict) and isinstance(data.get('objects'), list):
                        scene_read = True
                except (ValueError, TypeError):
                    pass
            tool_results.append({'tool': tool_requests[str(msg['id'])],
                                 'success': result.get('success') is True, 'scene_data_returned': scene_read})
        if direction == 'in' and msg.get('method') == 'item/started':
            kind = msg.get('params', {}).get('item', {}).get('type')
            if kind in ('commandExecution', 'fileChange', 'imageGeneration', 'mcpToolCall', 'webSearch'):
                prohibited_items.append(kind)
    return {'logs': [str(f) for f in files], 'tool_calls': tools, 'thread_settings': thread_settings,
            'turn_settings': turn_settings, 'prohibited_items': prohibited_items, 'tool_results': tool_results}


def poll():
    global _job
    if _job is None:
        return None
    job = _job
    session = job['session']
    p = bpy.context.window_manager.loopcut_image_probe
    if session.get('busy'):
        if time.monotonic()-job.get('last_usage',0)>60:
            from . import usage_status
            usage_status.refresh(p)
            job['last_usage']=time.monotonic()
        if time.monotonic() - job.get('last_export', 0) > 2:
            try:
                p.native_chat_export = export_chat(job['folder'], session, True)
                save_checkpoint(job,'running')
                job['last_export'] = time.monotonic()
            except (OSError, TypeError, ValueError):
                pass  # Retry at completion; do not abort a sculpt on a live-log write failure.
        if time.monotonic() - job['started'] > (1800 if job.get('sculpt') else 600):
            from loopcut import agent, state
            if state.session() is session:
                stop_steering()
                agent.stop()
            p.native_status = '時間上限に到達。Loopcutの停止完了を待っています'
        return 0.5
    try:
        if job.get('sculpt'):
            from . import native_sculpt
            previous_ids={id(i) for i in job.get('prior_errors',[])}
            current_errors=[i for i in session.get('items',[]) if i.get('kind')=='error' and id(i) not in previous_ids]
            if job['sculpt'].get('operation')=='joint_skinning':
                from . import joint_skinning
                result=joint_skinning.finish(bpy.context,job['sculpt'],job['folder'],session.get('turn_outcome')=='completed',quota=auto_recovery.quota_error(current_errors))
            else:result = native_sculpt.finish(bpy.context, p, job)
            result['quota_exhausted']=auto_recovery.quota_error(current_errors) or auto_recovery.quota_error(session.get('turn_outcome'))
            core.write_json(job['folder']/'result.json', result)
            save_checkpoint(job,'completed' if result['status'] in ('shape_keys_ready_for_manual_review','completed','unchanged') else 'interrupted',result)
            p.native_status = job['sculpt']['reference_profile']['pose_id']+'造形: ' + result['status']
            return None
        after = model_handoff.current_state(bpy.context, p)
        evidence = log_evidence(session)
        replies = [m.get('content') for m in session.get('messages', [])
                   if m.get('role') == 'assistant' and m.get('content')]
        reply = '\n'.join(c if isinstance(c, str) else json.dumps(c, ensure_ascii=False) for c in replies)
        checks = {'source_unchanged': after == job['before'],
                  'native_scene_tool_once': evidence['tool_calls'] == ['get_scene_info'],
                  'native_scene_tool_result': evidence['tool_results'] == [
                      {'tool': 'get_scene_info', 'success': True, 'scene_data_returned': True}],
                  # Native Loopcut sets effort on turn/start, overriding the thread default.
                  'server_model_and_accepted_turn_effort': (
                      any(s['model'] == job['model'] for s in evidence['thread_settings']) and
                      bool(evidence['turn_settings']) and all(
                          s['model'] == job['model'] and s['effort'] == job['effort'] and s['accepted']
                          for s in evidence['turn_settings'])),
                  'no_prohibited_items': not evidence['prohibited_items'],
                  'completion_marker': 'FF_NATIVE_READONLY_OK' in reply,
                  'native_turn_completed': session.get('turn_outcome') == 'completed'}
        result = {'status': 'passed' if all(checks.values()) else 'needs_review', 'checks': checks,
                  'configured': job['configured'], 'evidence': evidence, 'session_id': session['id'],
                  'previous_session_id': job['previous_session_id'], 'usage': session.get('usage'),
                  'turn_outcome': session.get('turn_outcome'), 'assistant_response': reply,
                  'errors': [i.get('text') for i in session.get('items', []) if i.get('kind') == 'error'],
                  'after_state': after, 'anatomy_assessment': 'not_assessed — read-only plan only',
                  'scope': 'Native dispatch/tool roundtrip only; no face sculpt or token-savings claim.'}
        core.write_json(job['folder']/'result.json', result)
        (job['folder']/'response.md').write_text(reply, encoding='utf-8')
        p.native_status = '標準経路テスト: ' + result['status']
    except Exception as exc:
        replies = [m.get('content') for m in session.get('messages', [])
                   if m.get('role') == 'assistant' and m.get('content')]
        response = '\n'.join(c if isinstance(c, str) else json.dumps(c, ensure_ascii=False) for c in replies)
        (job['folder']/'response.md').write_text(response, encoding='utf-8')
        core.write_json(job['folder']/'result.json', {'status': 'error', 'error': str(exc),
                         'quota_exhausted':auto_recovery.quota_error(str(exc)) or auto_recovery.quota_error([i for i in session.get('items',[]) if i.get('kind')=='error' and id(i) not in {id(old) for old in job.get('prior_errors',[])}]), 'session_id': session['id'], 'turn_outcome': session.get('turn_outcome'),
                         'usage': session.get('usage'), 'assistant_response': response,
                         'sculpt_manifest': str(job['folder']/'sculpt.json') if job.get('sculpt') else None,
                         'user_approved': False})
        save_checkpoint(job,'interrupted',{'status':'error'})
        p.native_status = '標準経路テスト失敗: ' + str(exc)
    finally:
        try:
            p.native_chat_export = export_chat(job['folder'], session, False)
        finally:
            session['auto_run'] = False
            job['environment'].__exit__(None, None, None)
            _job = None
            from . import usage_status
            usage_status.refresh(p)
    return None


class FF_OT_native_readonly(bpy.types.Operator):
    bl_idname = 'image_probe.native_readonly'
    bl_label = 'Loopcut標準経路で読取テスト（造形しません）'

    def execute(self, context):
        try:
            start(context, context.window_manager.loopcut_image_probe)
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


class FF_OT_native_stop(bpy.types.Operator):
    bl_idname = 'image_probe.native_stop'
    bl_label = '標準テストを停止'

    def execute(self, context):
        from loopcut import agent, state
        if _job and state.session() is _job['session']:
            stop_steering()
            agent.stop()
        return {'FINISHED'}


class FF_OT_native_resume(bpy.types.Operator):
    bl_idname = 'image_probe.native_resume'
    bl_label = '中断した造形を再開'
    def execute(self,context):
        try:
            resume_sculpt(context,context.window_manager.loopcut_image_probe)
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'},str(exc))
            return {'CANCELLED'}


class FF_OT_native_report(bpy.types.Operator):
    bl_idname = 'image_probe.native_report'
    bl_label = '標準経路テスト結果を開く'

    def execute(self, context):
        path = context.window_manager.loopcut_image_probe.native_report
        if not Path(path).is_file():
            self.report({'ERROR'}, '結果はまだ保存されていません')
            return {'CANCELLED'}
        text = bpy.data.texts.load(path)
        if context.area:
            context.area.type = 'TEXT_EDITOR'
            context.area.spaces.active.text = text
        return {'FINISHED'}


class FF_OT_export_chat(bpy.types.Operator):
    bl_idname = 'image_probe.export_chat'
    bl_label = '現在のLoopcut会話をTXT・JSONに出力'

    def execute(self, context):
        try:
            from loopcut import state
            p = context.window_manager.loopcut_image_probe
            session = state.session()
            folder = _job['folder'] if _job and _job['session'] is session else model_handoff.output_folder(p, 'chat-exports')
            p.native_chat_export = export_chat(folder, session, session.get('busy', False))
            self.report({'INFO'}, 'チャットを書き出しました: ' + str(folder))
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


CLASSES = (FF_OT_native_readonly, FF_OT_native_stop, FF_OT_native_resume, FF_OT_native_report, FF_OT_export_chat)


def attach_properties(cls):
    cls.__annotations__.update(native_report=bpy.props.StringProperty(subtype='FILE_PATH'),
                               native_status=bpy.props.StringProperty(),
                               native_chat_export=bpy.props.StringProperty(name='会話ログ保存先', subtype='DIR_PATH'))
