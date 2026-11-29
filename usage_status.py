"""Read-only Codex account limits, without a model turn or paid API fallback."""
import json
import math
from pathlib import Path
import queue
from tempfile import TemporaryDirectory
import threading
import time
from datetime import datetime, timedelta, timezone

import bpy
from . import core, project_memory

_worker = None
_results = queue.Queue()


def normalize(raw):
    buckets = raw.get('rateLimitsByLimitId')
    if not isinstance(buckets, dict) or not buckets:
        legacy = raw.get('rateLimits')
        buckets = {legacy.get('limitId') or 'codex':legacy} if isinstance(legacy, dict) else {}
    rows = []
    for bucket_id, bucket in buckets.items():
        if not isinstance(bucket, dict):
            continue
        for key in ('primary','secondary'):
            window = bucket.get(key)
            if not isinstance(window, dict):
                continue
            used = window.get('usedPercent')
            if isinstance(used, bool) or not isinstance(used, (int,float)) or not math.isfinite(used):
                continue
            rows.append({'bucket':bucket_id, 'label':bucket.get('limitName') or bucket_id,
                         'window':key, 'minutes':window.get('windowDurationMins'),
                         'remaining_percent':max(0,min(100,100-used)), 'resets_at':window.get('resetsAt')})
    return {'source':'Codex / ChatGPT account limits', 'fetched_at':time.time(), 'windows':rows,
            'credits':[{'bucket':k,'details':b.get('credits')} for k,b in buckets.items()
                       if isinstance(b,dict) and b.get('credits') is not None]}


def _read(binary, folder, target, route='loopcut'):
    server = None
    reader = None
    log_directory = None
    try:
        try:
            if route=='codex':raise ImportError('Use the dedicated Codex account')
            from loopcut import codex_app, config
        except ImportError:
            from . import codex_sculpt
            reader=core.Probe(binary,folder,mode='metadata')
            reader.folder=folder
            codex_sculpt.launch(reader,codex_sculpt.command(binary))
            raw=reader.rpc('account/rateLimits/read',{})
            result=normalize(raw);result['route']=route
            core.write_json(folder/'limits.json',result)
            target.put(('ok',result))
            return
        home = codex_app.codex_home()
        app = config.CodexApp(binary=binary)
        # Loopcut appends to both paths. Use a private pair for this request and
        # replace the published logs after the server has closed its handles.
        log_directory = TemporaryDirectory(prefix='account-rpc-', dir=folder)
        log = Path(log_directory.name)/'account-rpc.jsonl'
        stderr = log.with_suffix('.stderr.txt')
        log.touch()
        stderr.touch()
        server = codex_app.Server(codex_app.command(app,home),folder,
                                 codex_app.environment(folder,home),log)
        def call(method, params):
            ident = server.request(method,params)
            deadline = time.monotonic()+20
            while time.monotonic()<deadline:
                try:
                    msg = server.inbox.get(timeout=.2)
                except queue.Empty:
                    continue
                if msg is None:
                    raise RuntimeError('Codex metadata connection closed')
                if msg.get('id') == ident and 'method' not in msg:
                    if 'error' in msg:
                        raise RuntimeError(msg['error'].get('message','Rate limits unavailable'))
                    return msg.get('result') or {}
                if 'id' in msg and msg.get('method'):
                    server.refuse(msg['id'],'Account status reader does not execute tools')
            raise TimeoutError('Account status request timed out')
        call('initialize',{'clientInfo':{'name':'facial_forge_usage','version':core.VERSION},
                           'capabilities':{'experimentalApi':True}})
        server.notify('initialized')
        raw = call('account/rateLimits/read',{})
        result = normalize(raw);result['route']=route
        core.write_json(folder/'limits.json',result)
        target.put(('ok',result))
    except Exception as exc:
        target.put(('error',str(exc)))
    finally:
        try:
            if server:
                server.close()
            if reader:
                from . import codex_sculpt
                codex_sculpt.close(reader)
            if log_directory is not None:
                for entry in (log, stderr):
                    entry.replace(folder/entry.name)
        except OSError as exc:
            print('Facial Forge: 利用枠ログの整理に失敗:', exc)
        finally:
            if log_directory is not None:
                try:
                    log_directory.cleanup()
                except OSError as exc:
                    print('Facial Forge: 利用枠の一時ログを削除できません:', exc)


def refresh(p, route='loopcut'):
    global _worker
    if _worker and _worker.is_alive():
        return
    binary = bpy.path.abspath(p.codex_binary or core.locate_codex())
    if not Path(binary).is_file():
        p.usage_status = '取得不可: Codex実行ファイルがありません'
        return
    root = Path(bpy.path.abspath(p.output_root)) if p.output_root else (
        Path(bpy.path.abspath(p.native_sculpt_job)).parent.parent if p.native_sculpt_job else (project_memory.default_workspace() / 'outputs'))
    folder = root/'account-status'
    folder.mkdir(parents=True, exist_ok=True)
    p.usage_status = '利用枠を取得中'
    _worker = threading.Thread(target=_read,args=(binary,folder,_results,route),daemon=True)
    _worker.start()
    if not bpy.app.background and not bpy.app.timers.is_registered(poll):
        bpy.app.timers.register(poll,first_interval=.5)


def poll():
    p = getattr(bpy.context.window_manager,'loopcut_image_probe',None)
    if p is None:
        return None
    while not _results.empty():
        state,value = _results.get_nowait()
        if state == 'ok':
            p.usage_snapshot = json.dumps(value)
            p.usage_status = '取得済み' if value['windows'] else '残量％は提供されていません'
        else:
            p.usage_status = '取得不可（前回値があれば保持）: ' + value
        for window in bpy.context.window_manager.windows:
            for area in window.screen.areas:
                if area.type=='VIEW_3D':
                    area.tag_redraw()
    return .5 if _worker and _worker.is_alive() else None


class FF_OT_usage_refresh(bpy.types.Operator):
    bl_idname = 'image_probe.usage_refresh'
    bl_label = '利用枠を更新（AI実行なし）'
    def execute(self,context):
        refresh(context.window_manager.loopcut_image_probe)
        return {'FINISHED'}


CLASSES = (FF_OT_usage_refresh,)


def attach_properties(cls):
    cls.__annotations__.update(usage_snapshot=bpy.props.StringProperty(),usage_status=bpy.props.StringProperty())
