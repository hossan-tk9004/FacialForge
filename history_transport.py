"""History cleanup through native Loopcut tools or Codex's MCP transport; no model turn."""
import json
import threading
from pathlib import Path

from . import core, codex_sculpt

PREFIX='FF_HISTORY_CLEAR:'


def code(payload):
    request=json.dumps(payload,ensure_ascii=False)
    if payload.get('_action')=='refresh':
        return ('import bpy,json\nfrom FacialForge import shape_revisions,core\n'+
            '_ff_request=json.loads('+repr(request)+')\n'+
            '_ff_result=shape_revisions.refresh(bpy.context.scene,_ff_request["pose"],_ff_request["targets"],_ff_request.get("preferred",""))\n'+
            '_ff_result.update(status="refreshed",pose=_ff_request["pose"],token=_ff_request["token"])\n'+
            'core.write_json(__import__("pathlib").Path(_ff_request["output"])/"refresh.json",_ff_result)\n'+
            'print('+repr(PREFIX)+'+json.dumps(_ff_result,ensure_ascii=False))')
    return ('import bpy,json\nfrom FacialForge import shape_revisions\n'+
            '_ff_request=json.loads('+repr(request)+')\n'+
            '_ff_current=shape_revisions.refresh(bpy.context.scene,_ff_request["pose"],[o.name for o in bpy.context.scene.objects if o.type=="MESH"])\n'+
            '_ff_request["expected"]=_ff_current["history"]\n'+
            '_ff_result=shape_revisions.clear_history(bpy.context,**_ff_request)\n'+
            'print('+repr(PREFIX)+'+json.dumps({k:_ff_result.get(k) for k in ("status","pose","token","removed_count")},ensure_ascii=False))')


def receipt(result,token):
    def strings(value,depth=0):
        if depth>8:return
        if isinstance(value,dict):
            for child in value.values():yield from strings(child,depth+1)
        elif isinstance(value,list):
            for child in value:yield from strings(child,depth+1)
        elif isinstance(value,str):
            yield value
            try:parsed=json.loads(value)
            except ValueError:return
            if parsed!=value:yield from strings(parsed,depth+1)
    for text in strings(result):
        for line in text.splitlines():
            if not line.startswith(PREFIX):continue
            try:value=json.loads(line[len(PREFIX):])
            except ValueError:continue
            if value.get('token')==token and value.get('status') in ('cleared','noop','refreshed'):return value
    raise ValueError('履歴削除の完了結果を確認できません: '+str(result)[:1500])


def native(payload,manifest):
    from loopcut import tools
    result=tools.run_python(codex_sculpt.guarded_code(code(payload),manifest),summary='Facial Forge: '+payload['pose']+('のシェイプ一覧を再取得' if payload.get('_action')=='refresh' else 'の修正履歴をクリア'))
    if not result.ok:raise RuntimeError(result.text)
    return receipt(result.text,payload['token'])


class McpCleanup(core.Probe):
    def __init__(self,binary,folder,payload,manifest):
        super().__init__(binary,folder,mode='history_cleanup')
        self.folder=Path(folder)
        self.payload=payload;self.manifest=manifest;self.result=None;self.error=''
        self.thread=threading.Thread(target=self.run,name='FacialForge-McpHistoryClear',daemon=True)

    def run(self):
        try:
            server=codex_sculpt.server_name()
            codex_sculpt.launch(self,codex_sculpt.command(self.binary,server))
            thread=self.rpc('thread/start',dict(cwd=str(self.folder),approvalPolicy='never',sandbox='workspace-write',ephemeral=True))['thread']['id']
            tool=codex_sculpt.discover_execute(self,thread,server,self.cancel)
            def call(python):return self.rpc('mcpServer/tool/call',dict(threadId=thread,server=server,tool=tool,arguments={'code':python}))
            if not codex_sculpt.target_matches(call(codex_sculpt.probe_code()),self.manifest):
                raise ValueError('BlenderMCPの接続先がFacial Forgeとは別のBlender／シーンです。削除は行っていません')
            output=call(codex_sculpt.guarded_code(code(self.payload),self.manifest))
            if output.get('isError'):raise ValueError(str(output)[:2000])
            self.result=receipt(output,self.payload['token'])
        except Exception as exc:self.error=str(exc)
        finally:
            codex_sculpt.close(self)
            core.write_json(self.folder/'transport.json',dict(route='blender_mcp',result=self.result,error=self.error,ai_turns=0))
