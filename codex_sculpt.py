"""Codex modelling via its configured Blender MCP, with per-call instance guards.
No bpy access on the worker thread. Native Loopcut transport is not used.
"""
import ast
import json
import os
from pathlib import Path
import re
import subprocess
import threading
import time
import tomllib
from uuid import uuid4

from . import core, weights_core, anatomy_contract, shape_revisions, auto_recovery, model_symmetry, blender_skills, modeling_tools

MARKER = '_facial_forge_codex_instance'
TOOL = 'facial_forge_blender'
MAX_TOOL_OUTPUT = 8000
_job = None


def configured_servers():
    path=Path(os.environ.get('CODEX_HOME',str(Path.home()/'.codex')))/'config.toml'
    config=tomllib.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
    return config.get('mcp_servers',{})


def server_name():
    names=[name for name,row in configured_servers().items() if row.get('enabled',True) and
           ('blender' in name.lower() or 'blender' in Path(row.get('command','')).name.lower())]
    if len(names)!=1:
        raise ValueError('Codex設定に有効なBlenderMCPを1つ登録してください。候補: '+', '.join(names))
    if not re.fullmatch(r'[A-Za-z0-9_-]+',names[0]):
        raise ValueError('BlenderMCPサーバー名に未対応の文字があります')
    return names[0]


def command(binary, selected=None):
    # Same login/settings as the existing Codex connection; never modify config.toml.
    args=core.command(binary)
    overrides={'features.image_generation':False,'features.code_mode':False}
    if selected:
        overrides['mcp_servers.'+selected+'.enabled']=True
    for key,value in overrides.items():args.extend(['-c',key+'='+json.dumps(value)])
    return args


def launch(client, args):
    client.folder.mkdir(parents=True,exist_ok=True)
    client.stderr=(client.folder/'stderr.log').open('w',encoding='utf-8')
    client.process=subprocess.Popen(args,cwd=client.folder,env=core.clean_environment(),
        stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=client.stderr,text=True,
        encoding='utf-8',errors='replace',bufsize=1,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
    threading.Thread(target=client._read_stdout,daemon=True).start()
    client.rpc('initialize',{'clientInfo':{'name':'facial_forge_sculpt','version':core.VERSION},'capabilities':{'experimentalApi':True}})
    client._write({'jsonrpc':'2.0','method':'initialized'})
    account=client.rpc('account/read',{'refreshToken':False}).get('account') or {}
    if account.get('type')!='chatgpt':raise ValueError('ChatGPTログイン済みのCodexを指定してください')


def close(client):
    if client.process:
        if client.process.poll() is None:
            client.process.terminate()
            try:client.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                client.process.kill();client.process.wait(timeout=5)
        for stream in (client.process.stdin,client.process.stdout):
            if stream:stream.close()
    if getattr(client,'stderr',None):client.stderr.close()


def probe_code():
    # Does not include the expected nonce: echoing source cannot fake a match.
    return 'import bpy,json\nprint("FF_TARGET_PROBE:"+json.dumps({"nonce":bpy.context.scene.get('+repr(MARKER)+'),"scene":bpy.context.scene.name}))'


def guarded_code(code, manifest):
    return ('import bpy\nif bpy.context.scene.name!='+repr(manifest['source_scene'])+
            ' or bpy.context.scene.get('+repr(MARKER)+')!='+repr(manifest['codex_nonce'])+
            ': raise RuntimeError("Facial Forge: BlenderMCPの接続先またはシーンが違います")\n'+
            'exec(compile('+repr(code)+',"<Facial Forge modelling>","exec"))')


def target_matches(result, manifest):
    if result.get('isError'):return False
    def texts(value,depth=0):
        if depth>8:return
        if isinstance(value,dict):
            for item in value.values():yield from texts(item,depth+1)
        elif isinstance(value,list):
            for item in value:yield from texts(item,depth+1)
        elif isinstance(value,str):
            yield value
            try:parsed=json.loads(value)
            except (ValueError,TypeError):return
            if parsed!=value:yield from texts(parsed,depth+1)
    for text in texts(result):
        for line in text.splitlines():
            if line.startswith('FF_TARGET_PROBE:'):
                try:value=json.loads(line[len('FF_TARGET_PROBE:'):])
                except ValueError:continue
                if value==dict(nonce=manifest['codex_nonce'],scene=manifest['source_scene']):return True
    return False


def tool_output(response):
    """Extract Blender's payload once, including its execution status."""
    payload = response.get('structuredContent')
    blocks = [item['text'] for item in response.get('content', [])
              if item.get('type') == 'text' and isinstance(item.get('text'), str)]
    if not isinstance(payload, dict) and len(blocks) == 1:
        try:
            payload = json.loads(blocks[0])
        except ValueError:
            pass
    failed = bool(response.get('isError'))
    if isinstance(payload, dict):
        failed = failed or payload.get('status') == 'error'
        parts = []
        if payload.get('message'):
            parts.append(str(payload['message']))
        if payload.get('result') not in (None, {}, ''):
            parts.append(json.dumps(payload['result'], ensure_ascii=False, separators=(',', ':')))
        for stream in ('stdout', 'stderr'):
            if payload.get(stream):
                parts.append(str(payload[stream]))
        if not parts and not {'status', 'result', 'stdout', 'stderr', 'message'}.intersection(payload):
            parts.append(json.dumps(payload, ensure_ascii=False, separators=(',', ':')))
        output = '\n'.join(parts)
        if failed and not output:
            output = '\n'.join(blocks)
    else:
        output = '\n'.join(blocks)
    return not failed, output or ('Blender execution failed.' if failed else 'OK')


def limit_tool_output(output, limit=MAX_TOOL_OUTPUT):
    if len(output) <= limit:
        return output
    marker = '\n[Output shortened. Request a smaller selection or a summary.]\n'
    tail = min(1000,limit//3)
    return output[:limit - len(marker) - tail] + marker + output[-tail:]


TEXTURE_HINT = ('通常は形状から解析。画像の直接pixelsアクセスは禁止。必要時だけ '
                'from FacialForge import modeling_tools as ff を使い ff.texture_rgb(folder,画像名,面コーナーID配列) '
                'でアクティブUVの縮小RGBを一括取得。未対応なら形状で続行。')


def direct_pixels(code):
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return False
    return any(isinstance(n, ast.Attribute) and n.attr=='pixels' for n in ast.walk(tree))


def prompt(manifest,resuming=False,folder=None):
    if manifest.get('quality_review'):
        from . import quality_review
        return quality_review.prompt(manifest)+('\n中断した同じキーと確認作業を継続する。座標を初期化しない。' if resuming else '')
    if manifest.get('operation')=='joint_skinning':
        from . import joint_skinning
        return joint_skinning.prompt(manifest,route='CODEX / BlenderMCP',resuming=resuming)
    if manifest['reference_profile'].get('modeling_symmetry'):
        return model_symmetry.prompt(manifest['reference_profile']['modeling_symmetry'],manifest['source_scene'],manifest['deformation_targets'],manifest['shape_key'],'CODEX / BlenderMCP',transfer=manifest.get('symmetry_transfer'),job_folder=manifest.get('symmetry_job_folder'))+f'\n専用ツール{TOOL}で指定BlenderMCPを使用する。'+('\n中断した現在のキーを維持して未完了の作業だけを再開する。' if resuming else '')+'\n撮影の向き・範囲: '+json.dumps(manifest['framing'],ensure_ascii=False)
    return f"""Facial Forge: {manifest['reference_profile']['pose_id']}のShape Keyを制作する。
経路はCODEXからBlenderMCP。利用できる専用ツール{TOOL}は、Codexの設定済みBlenderMCPへPythonを渡す。
接続先照合はToolが実施する。作業シーン {manifest['source_scene']}。
編集対象: {json.dumps(manifest['deformation_targets'],ensure_ascii=False)}
主変形メッシュ: {manifest['source_state']['deformation_primary']}
編集用キーは既に追加済み: {manifest['shape_key']}。新規キーやバックアップを追加しない。
バックアップシーン {manifest['backup_scene']} は編集禁止。
{'再開。現在のキー座標から未完了作業を続ける。キーを初期化せず、完了部分を反復しない。' if resuming else ('指定キーのdata[i].coだけを局所修正する。複製済みの現在形状をBasisへ初期化しない。' if (manifest.get('revision') or {}).get('mode')=='edit' else '指定キーのdata[i].coだけを編集する。各更新はBasisを基準に計算する。')}
Basis、既存キー、mesh.vertices、トポロジー、変換、リグ、モディファイア、材質を保持する。
無関係な部位はNeutralを維持。左右はキャラクター自身を基準にする。補助メッシュも追加指示に沿って追従させる。
表情ID、参照画像、優先度・厳密さ、メモ、解剖学を解釈して自然な局所変形を作る。
実行はこの造形ジョブのユーザー指示により自動承認済み。逐次承認は求めない。
新たな対象不足・作業中の意図しないBasis変更・指示衝突を発見したときは編集を止め、問題を報告する。
シェル、外部API、画像生成、レンダー、ファイル上書き、Loopcut専用API・ヘルパーの使用は禁止。
完了時は追加したキーの値を0へ戻す。既存キーの値を保持する。ユーザーがBlender上でレビューする。
最後に変更点、重みの解釈、未確認事項を簡潔に報告する。保存・検証・会話出力はToolが行う。
この担当は造形までを担当し、造形後の5方向キャプチャによる局所破綻の確認修正はToolが新しいAstraの会話へ引き継ぐ。
{modeling_tools.prompt_section(folder)}

{weights_core.prompt_section(manifest['reference_profile'])}
{anatomy_contract.job_prompt(manifest)}
{shape_revisions.prompt_section(manifest)}

## ユーザー追加指示（原文）
{manifest['additional_instructions']}
{blender_skills.expression_section(manifest,'modelling')}
"""


def discover_execute(client,thread_id,server,cancel):
    deadline=time.monotonic()+60
    while time.monotonic()<deadline:
        if cancel.is_set():raise InterruptedError('Stopped')
        page=client.rpc('mcpServerStatus/list',dict(threadId=thread_id,serverName=server,detail='toolsAndAuthOnly'))
        for row in page.get('data',[]):
            if row.get('name')!=server:continue
            for name,tool in row.get('tools',{}).items():
                if name!='execute_blender_code':continue
                schema=tool.get('inputSchema') or {}
                if (schema.get('properties',{}).get('code') or {}).get('type')!='string':continue
                if any(k!='code' for k in schema.get('required',[])):continue
                return name
            if row.get('runtimeStatus') in ('failed','disabled','authenticationRequired'):
                raise ValueError('BlenderMCPが利用できません: '+str(row.get('toolsError') or row['runtimeStatus']))
        cancel.wait(.2)
    raise ValueError('BlenderMCPのexecute_blender_codeを検出できませんでした')


class Worker(core.Probe):
    def __init__(self,binary,folder,manifest,model,effort,resuming=False):
        super().__init__(binary,folder,model=model,effort=effort,timeout=1800,mode='sculpt')
        self.folder=Path(folder)
        self.manifest=manifest
        self.prompt=prompt(manifest,resuming,self.folder)
        self.control=core.Probe(binary,self.folder,mode='metadata')
        self.control.folder=self.folder/'mcp-transport'
        self.report=dict(status='starting',route='codex_blender_mcp',model=model,effort=effort,
                         pose_id=manifest['reference_profile']['pose_id'],tool_calls=0,successful_tool_calls=0,
                         target_verified=False,usage=None,
                         tool_output=dict(raw_chars=0,sent_chars=0,truncated_calls=0))
        self.model_thread=None
        self.finished=False
        self.items=[]
        self.thread=None

    def update(self,status,**values):
        self.report.update(status=status,**values)
        core.write_json(self.folder/'codex-report.json',self.report)
        core.write_json(self.folder/'chat.json',dict(running=status not in ('completed','error','cancelled'),
            items=self.items,route='codex_blender_mcp',usage=self.report['usage']))
        self.updates.put(dict(self.report))

    def mcp_call(self,code):
        method='mcpServer/tool/call'
        try:
            return self.control.rpc(method,dict(threadId=self.control_thread,server=self.server,tool=self.execute_tool,arguments={'code':code}))
        except TimeoutError:
            # One outstanding control request. A late Blender write may already have succeeded.
            request_id=self.control.counter
            self.update('modelling',late_reply_id=request_id)
            try:
                return self.control.wait_reply(request_id,method,60)
            except InterruptedError:
                raise
            except (RuntimeError, OSError) as exc:
                raise InterruptedError('BlenderMCPの実行結果が不明です。再送せず中断しました。') from exc

    def discover(self):
        self.execute_tool=discover_execute(self.control,self.control_thread,self.server,self.cancel)

    def handle(self,msg):
        method,params=msg.get('method',''),msg.get('params') or {}
        if method=='item/tool/call' and 'id' in msg:
            try:
                if params.get('threadId')!=self.model_thread or params.get('tool')!=TOOL:
                    raise ValueError('Unexpected dynamic tool')
                args=params.get('arguments') or {}
                if isinstance(args,str):args=json.loads(args)
                code=args.get('code')
                if not isinstance(code,str) or not code.strip() or len(code)>500000:raise ValueError('Invalid Blender Python')
                if self.cancel.is_set():raise InterruptedError('Stopped')
                self.report['tool_calls']+=1
                try:
                    if self.manifest.get('operation')=='live_expression_sculpt' and direct_pixels(code):
                        raise ValueError(TEXTURE_HINT)
                    output=self.mcp_call(guarded_code(code,self.manifest))
                    success, extracted = tool_output(output)
                    self.report['tool_output']['raw_chars'] += len(json.dumps(output,ensure_ascii=False))
                except InterruptedError:
                    raise
                except (RuntimeError, ValueError, OSError) as exc:
                    success, extracted = False, str(exc)
                if not success and re.search(r'(?i)timed out|timeout', extracted):
                    raise InterruptedError('BlenderMCPのタイムアウト。結果が不明のため再送せず中断しました。')
                text = limit_tool_output(extracted, 2400 if self.manifest.get('quality_review') else MAX_TOOL_OUTPUT)
                stats = self.report['tool_output']
                stats['sent_chars'] += len(text)
                stats['truncated_calls'] += len(extracted) > len(text)
                self.report['successful_tool_calls'] += success
                self.items.append(dict(kind='tool',name='BlenderMCP',code=code,output=text,status='completed' if success else 'failed'))
                result={'success':success,'contentItems':[{'type':'inputText','text':text}]}
                self.update('modelling')
            except InterruptedError:
                raise
            except Exception as exc:
                result={'success':False,'contentItems':[{'type':'inputText','text':str(exc)}]}
            self._write({'jsonrpc':'2.0','id':msg['id'],'result':result});return
        if method == 'thread/tokenUsage/updated':
            if params.get('threadId') == self.model_thread:
                usage = params.get('tokenUsage') or {}
                total = usage.get('total') or {}
                keys = {'inputTokens':'input', 'cachedInputTokens':'cached', 'outputTokens':'output',
                        'reasoningOutputTokens':'reasoning', 'totalTokens':'total'}
                counts = {name: total[key] for key, name in keys.items() if type(total.get(key)) is int}
                if counts:
                    context = usage.get('modelContextWindow')
                    if type(context) is int:
                        counts['context_window'] = context
                    self.report['usage'] = counts
            return
        if method in ('item/started','item/completed'):
            item=params.get('item') or {}
            if item.get('type')=='agentMessage' and method=='item/completed':
                text=item.get('text') or ''
                self.items.append(dict(kind='assistant',text=text))
                with (self.folder/'response.txt').open('a',encoding='utf-8') as stream:stream.write(text+'\n')
                self.update('modelling')
            return
        if method=='turn/completed':
            turn=params.get('turn') or {}
            self.report['turn_status']=turn.get('status')
            if turn.get('error'):
                self.report['error_details']=turn['error']
                self.report['error']=turn['error'].get('message',str(turn['error']))
            self.finished=True;return
        if method=='error':
            self.report['error_details']=params.get('error') or {}
            self.report['error']=str((params.get('error') or {}).get('message','Codex error'));return
        if 'id' in msg and method:super().handle(msg)

    def run(self):
        try:
            self.server=server_name()
            self.update('connecting',server=self.server)
            launch(self.control,command(self.binary,self.server))
            self.control_thread=self.control.rpc('thread/start',dict(cwd=str(self.folder),approvalPolicy='never',sandbox='workspace-write',ephemeral=True))['thread']['id']
            self.discover()
            probe = self.mcp_call(probe_code())
            if not tool_output(probe)[0] or not target_matches(probe,self.manifest):
                raise ValueError('BlenderMCPがFacial Forgeとは別のBlender／シーンに接続しています。接続先を確認してください。AI造形は開始していません。')
            self.update('target_verified',target_verified=True)
            launch(self,command(self.binary))
            args=dict(cwd=str(self.folder),model=self.model,approvalPolicy='never',sandbox='read-only',ephemeral=True,
                      config={'model_reasoning_effort':self.effort},developerInstructions='Use only '+TOOL+' for this scoped modelling request. No shell, file writes, external tools or rendering.',
                      dynamicTools=[dict(type='function',name=TOOL,description='Execute Python via the verified target Blender MCP. Return compact summaries; large outputs are shortened. '+('Inspect/repair the requested joints and skinning; preserve mesh geometry and existing Shape Keys.' if self.manifest.get('operation')=='joint_skinning' else 'Only edit the prepared expression Shape Key.'),inputSchema={'type':'object','properties':{'code':{'type':'string'}},'required':['code'],'additionalProperties':False})])
            if self.manifest.get('operation')=='live_expression_sculpt':
                args['developerInstructions']+=' '+TEXTURE_HINT+' MCPのresult変数は辞書専用。出力はprintを使う。'
            if self.manifest.get('quality_review'):
                args['developerInstructions']+=' Exception: the supplied quality_review.record_review helper is explicitly authorized to write the local validation receipt through the verified Blender tool. No other file writes.'
            started=self.rpc('thread/start',args)
            if started.get('model')!=self.model:raise ValueError('Requested Codex model was not selected')
            if started.get('reasoningEffort') not in (None, self.effort):
                raise ValueError('Requested Codex reasoning effort was not selected')
            self.model_thread=started['thread']['id']
            inventory=self.rpc('mcpServerStatus/list',dict(threadId=self.model_thread,detail='toolsAndAuthOnly'))
            if any(row.get('tools') and row.get('runtimeStatus')!='disabled' for row in inventory.get('data',[])):
                raise ValueError('モデル接続に直接呼び出せるMCPが残っています。接続先保護のため開始しません')
            inputs=[dict(type='text',text=self.prompt)]
            for angle,view in self.manifest.get('attachment_views',self.manifest['reference_profile']['views']).items():
                if not view['enabled']:continue
                source=Path(view['image'])
                if weights_core.sha(source)!=view['image_sha256']:raise ValueError('参照画像が変更されています: '+angle)
                target=self.folder/('reference_'+angle+'.png');target.write_bytes(source.read_bytes())
                inputs.extend([dict(type='text',text=angle),dict(type='localImage',path=str(target))])
            (self.folder/'prompt.md').write_text(self.prompt,encoding='utf-8')
            self.update('modelling',thread_id=self.model_thread)
            self.rpc('turn/start',dict(threadId=self.model_thread,model=self.model,effort=self.effort,input=inputs))
            deadline=time.monotonic()+self.timeout
            while not self.finished:self.handle(self.next_message(deadline))
            self.update('completed' if self.report.get('turn_status')=='completed' else 'error')
        except InterruptedError as exc:
            self.items.append(dict(kind='error',text=str(exc)))
            self.update('cancelled',error=str(exc))
        except Exception as exc:
            self.items.append(dict(kind='error',text=str(exc)))
            self.update('error',error=str(exc))
        finally:
            close(self);close(self.control)


def active():return _job is not None


def stop():
    if _job:_job['worker'].stop()


def start(context,p,acknowledged='',revision=None):
    import bpy
    from . import native_sculpt
    if active():raise ValueError('CODEX造形が実行中です')
    server_name()  # Reject missing/ambiguous configuration before creating any keys.
    folder,manifest=native_sculpt.prepare(context,p,acknowledged,revision)
    manifest.update(execution_route='codex_blender_mcp',codex_nonce=uuid4().hex)
    context.scene[MARKER]=manifest['codex_nonce']
    core.write_json(folder/'sculpt.json',manifest)
    if manifest.get('symmetry_transfer'):return native_sculpt.finish_transfer(context,p,folder,manifest)
    return dispatch(p,folder,manifest)


def dispatch(p,folder,manifest,resuming=False):
    global _job
    if manifest.get('reference_profile',{}).get('modeling_symmetry'):raise ValueError('ミラー造形は固定Python処理のみです。AIには送信しません')
    if resuming:
        checkpoint=json.loads((Path(folder)/'run-state.json').read_text(encoding='utf-8'))
        model,effort=checkpoint['model'],checkpoint['effort']
    elif manifest.get('quality_review') or manifest.get('operation')=='joint_skinning':
        model,effort=manifest['requested_model'],manifest['requested_effort']
    else:
        model,effort=core.choose_model(p.model_mode,'MODEL_EDIT',p.manual_model,p.manual_effort)
    worker=Worker(p.codex_binary or core.locate_codex(),folder,manifest,model,effort,resuming)
    worker.thread=threading.Thread(target=worker.run,name='FacialForge-CodexSculpt',daemon=True)
    _job=dict(worker=worker,folder=Path(folder),manifest=manifest)
    if manifest.get('operation')=='joint_skinning':p.rig_job=str(folder)
    else:p.native_sculpt_job=str(folder)
    p.native_status='CODEX / BlenderMCP造形を開始'
    p.native_report=str(Path(folder)/'result.json')
    p.native_chat_export=str(folder)
    try:worker.thread.start()
    except Exception:
        _job=None
        raise
    return Path(folder)


def poll(context,p):
    global _job
    if not _job:return
    worker=_job['worker']
    p.native_status='CODEX / BlenderMCP: '+worker.report['status']
    if worker.thread.is_alive():return
    import bpy
    from . import native_sculpt
    folder,manifest=_job['folder'],_job['manifest']
    report = worker.report
    used_mcp = report.get('successful_tool_calls', report.get('tool_calls', 0)) > 0
    metrics = {key: report[key] for key in ('usage', 'tool_calls', 'successful_tool_calls', 'tool_output') if key in report}
    try:
        if manifest.get('operation')=='joint_skinning':
            from . import joint_skinning
            result = joint_skinning.finish(context,manifest,folder,report['status']=='completed' and report.get('target_verified',False) and used_mcp,
                error=worker.report.get('error'),quota=auto_recovery.quota_error(worker.report.get('error_details') or worker.report.get('error')))
            core.write_json(folder/'result.json',dict(result, model=worker.model, effort=worker.effort, **metrics))
            record=json.loads((folder/'run-state.json').read_text(encoding='utf-8'))
            record.update(model=worker.model,effort=worker.effort);core.write_json(folder/'run-state.json',record)
            return
        scene=bpy.data.scenes[manifest['source_scene']]
        native_sculpt.restore_key_display(scene,manifest)
        for name in manifest['deformation_targets']:
            obj=scene.objects.get(name)
            if obj and obj.data.shape_keys and manifest['shape_key'] in obj.data.shape_keys.key_blocks:obj.data.shape_keys.key_blocks[manifest['shape_key']].value=0
        scene.view_layers[0].update()
        with context.temp_override(scene=scene,view_layer=scene.view_layers[0]):
            preserved=native_sculpt.same_guard(native_sculpt.source_guard(context,manifest['ignored_new_keys']),manifest['source_guard'])
        backup=bpy.data.scenes.get(manifest['backup_scene'])
        unchanged=False
        if backup:
            with context.temp_override(scene=backup,view_layer=backup.view_layers[0]):
                unchanged=native_sculpt.same_guard(native_sculpt.source_guard(context),manifest['backup_guard'])
        checks=dict(original_neutral_and_existing_keys_unchanged=preserved,backup_unchanged=unchanged,
                    codex_completed=worker.report['status']=='completed',target_verified=worker.report.get('target_verified',False),
                    mcp_used=used_mcp)
        with context.temp_override(scene=scene,view_layer=scene.view_layers[0]):
            cleanup,finish=native_sculpt.finish_candidate(context,manifest,folder,all(checks.values()))
        rows,hashes=native_sculpt.geometry(manifest,scene)
        checks['any_target_deformed']=any(row['moved_vertices']>0 for row in rows.values())
        if manifest.get('quality_review'):
            from . import quality_review
            checks['quality_protected_state']=quality_review.protected_ok(context,manifest)
            checks['independent_visual_review']=quality_review.passed(folder,manifest)
        status='shape_keys_ready_for_manual_review' if all(checks.values()) else 'needs_review'
        bpy.ops.wm.save_as_mainfile(filepath=str(folder/('candidate.blend' if all(checks.values()) else 'paused.blend')),copy=True,check_existing=False)
        core.write_json(folder/'result.json',dict(status=status,checks=checks,geometry=rows,shape_key=manifest['shape_key'],
            route='codex_blender_mcp',error=worker.report.get('error'),spike_cleanup=cleanup,normal_finish=finish,model=worker.model,effort=worker.effort,**metrics,
            quota_exhausted=auto_recovery.quota_error(worker.report.get('error_details') or worker.report.get('error')),source_file_overwritten=False))
        core.write_json(folder/'run-state.json',dict(phase='completed' if all(checks.values()) else 'interrupted',
            execution_route='codex_blender_mcp',geometry_hashes=hashes,model=worker.model,effort=worker.effort))
    except Exception as exc:core.write_json(folder/'result.json',dict(status='error',error=str(exc),route='codex_blender_mcp',model=worker.model,effort=worker.effort,**metrics))
    finally:_job=None


def resume(context,p):
    import bpy
    from . import native_sculpt
    if active():raise ValueError('CODEX造形の完了を待ってください')
    folder,manifest,scene=native_sculpt.load_job(bpy.path.abspath(p.native_sculpt_job))
    record=json.loads((folder/'run-state.json').read_text(encoding='utf-8'))
    if manifest.get('execution_route')!='codex_blender_mcp' or record.get('phase')=='completed':raise ValueError('再開可能なCODEX造形ではありません')
    native_sculpt.validate_resume(context,manifest,record)
    if scene.get(MARKER)!=manifest['codex_nonce']:raise ValueError('CODEX造形の対象識別情報が変わっています')
    return dispatch(p,folder,manifest,True)
