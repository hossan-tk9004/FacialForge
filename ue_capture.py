"""Connect to Unreal only for an explicit MetaHuman capture request."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import shutil
import struct
import threading
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4

from . import codex_sculpt, core, web_state


PYTHON = 'editor_toolset.toolsets.python_scripting.PythonScriptingTools'
CHANNELS = tuple("""
eyeBlinkLeft eyeLookDownLeft eyeLookInLeft eyeLookOutLeft eyeLookUpLeft eyeSquintLeft eyeWideLeft
eyeBlinkRight eyeLookDownRight eyeLookInRight eyeLookOutRight eyeLookUpRight eyeSquintRight eyeWideRight
jawForward jawLeft jawRight jawOpen mouthFunnel mouthPucker mouthLeft mouthRight
mouthSmileLeft mouthSmileRight mouthFrownLeft mouthFrownRight mouthDimpleLeft mouthDimpleRight
mouthStretchLeft mouthStretchRight mouthRollLower mouthRollUpper mouthShrugLower mouthShrugUpper
mouthPressLeft mouthPressRight mouthLowerDownLeft mouthLowerDownRight mouthUpperUpLeft mouthUpperUpRight
browDownLeft browDownRight browInnerUp browOuterUpLeft browOuterUpRight cheekPuff cheekSquintLeft
cheekSquintRight noseSneerLeft noseSneerRight tongueOut mouthClose
""".split())
POSES = ('Neutral', *CHANNELS, 'jawOpen_mouthClose')
SMOKE = ('Neutral', 'jawOpen', 'jawOpen_mouthClose')
_STATE = '_facialforge_studio_capture'


class ConnectionError(RuntimeError):
    pass


@contextmanager
def cleanup_after(cleanup, label):
    original = None
    try:
        yield
    except Exception as exc:
        original = exc
        raise
    finally:
        try:
            cleanup()
        except Exception as exc:
            message = f'{label}: {str(exc) or type(exc).__name__}'
            if original is not None:
                message = f'{str(original) or type(original).__name__}\n{message}'
            raise RuntimeError(message) from exc


class Client:
    def __init__(self, url):
        self.url = url
        self.headers = {'Content-Type':'application/json','Accept':'application/json, text/event-stream'}
        self.request_id = 0
        try:
            response = self.request('initialize', dict(protocolVersion='2025-11-25', capabilities={},
                clientInfo=dict(name='FacialForge',version=core.VERSION)))
            self.headers['MCP-Protocol-Version'] = response['protocolVersion']
            self.request('notifications/initialized', notification=True)
        except (OSError,ValueError,KeyError,RuntimeError) as exc:
            raise ConnectionError('Unreal Engineと接続できません') from exc

    def request(self, method, params=None, notification=False, timeout=15):
        message = dict(jsonrpc='2.0',method=method,params=params or {})
        self.request_id += 1
        if not notification:
            message['id'] = self.request_id
        with urlopen(Request(self.url,json.dumps(message).encode(),self.headers),timeout=timeout) as response:
            if session:=response.headers.get('MCP-Session-Id'):
                self.headers['Mcp-Session-Id'] = session
            if notification:
                return None
            if response.headers.get_content_type()=='text/event-stream':
                for line in response:
                    if line.startswith(b'data:'):
                        message=json.loads(line[5:])
                        if message.get('id')==self.request_id:
                            break
                else:
                    raise RuntimeError('Unreal MCPから結果が返りません')
            else:
                message=json.load(response)
        if 'error' in message:
            raise RuntimeError(str(message['error'].get('message','Unreal MCP error')))
        return message['result']

    def python(self, content):
        args = dict(toolset_name=PYTHON, tool_name='execute_python',
                    arguments=dict(script=dict(language='Python', content=content)))
        response = self.request('tools/call', dict(name='call_tool', arguments=args), timeout=90)
        content = '\n'.join(item.get('text', '') for item in response.get('content', []))
        if response.get('isError'):
            raise RuntimeError(content or 'Unreal MCPのPythonを実行できません')
        result = response.get('structuredContent') or json.loads(content)
        result = result['returnValue']
        return json.loads(result) if isinstance(result, str) else result

def connect():
    try:
        config=codex_sculpt.configured_servers()['unreal-mcp']
        url=config['url']
        endpoint=urlsplit(url)
        if not config.get('enabled',True) or endpoint.scheme!='http' or endpoint.hostname not in ('localhost','127.0.0.1','::1'):
            raise ValueError('A local Unreal MCP HTTP endpoint is required')
    except (KeyError,ValueError,OSError) as exc:
        raise ConnectionError('Unreal Engineと接続できません。unreal-mcpの設定を確認してください') from exc
    return Client(url)


def build_manifest(root, poses):
    if {p.name for p in (root/'poses').iterdir()} != set(poses):
        raise ValueError('UE撮影の表情IDが一致しません')
    angles = web_state.ANGLES
    entries = []
    for pose in poses:
        folder = root/'poses'/pose
        coefficients = ({} if pose == 'Neutral' else {'jawOpen': 1.0, 'mouthClose': 1.0}
                        if pose == 'jawOpen_mouthClose' else {pose: 1.0})
        if {p.name for p in folder.iterdir()} != {a+'.png' for a in angles}:
            raise ValueError(pose + ' の5方向の画像が揃っていません')
        images = []
        for angle in angles:
            path = folder/(angle+'.png')
            data = path.read_bytes()
            if (len(data) < 24 or data[:16] != b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR'
                    or struct.unpack('>II', data[16:24]) != (1024, 1024)):
                raise ValueError('UE撮影画像が1024×1024 PNGではありません: '+str(path))
            images.append(dict(angle=angle, path=path.relative_to(root).as_posix(),
                               sha256=hashlib.sha256(data).hexdigest()))
        record = folder/'pose.json'
        core.write_json(record, dict(pose_id=pose, arkit_coefficients=coefficients, images=images))
        entries.append(dict(pose_id=pose, record=record.relative_to(root).as_posix()))
    core.write_json(root/'manifest.json', dict(schema_version=2, dataset_name='MetaHuman ARKit Facial Reference Set',
        angle_order=list(angles), poses=entries, pose_count=len(entries), image_count=len(entries)*5, resolution=[1024,1024]))


class Job:
    def __init__(self, project, smoke=False):
        self.project = Path(project)
        self.poses = SMOKE if smoke else POSES
        self.token = uuid4().hex
        self.progress = dict(id=self.token, status='connecting', completed=0, total=len(self.poses))
        self.folder = None
        self.error = ''
        self.metrics = {}
        self.ue_project = None
        self.selected = None
        self.thread = threading.Thread(target=self.run, daemon=True, name='FacialForge-Unreal')

    @staticmethod
    def studio_script():
        script = Path(__file__).with_name('facial_forge_ue_toolset.py').read_text(encoding='utf-8-sig')
        return f"namespace = {{}}\nexec(compile({script!r}, '<FacialForge studio>', 'exec'), namespace)\n"

    def select(self, candidate_id):
        if self.progress['status'] != 'awaiting_selection':
            raise ValueError('MetaHumanの選択待ちの撮影がありません')
        candidate = next((item for item in self.progress['candidates'] if item['id'] == candidate_id), None)
        if candidate is None:
            raise ValueError('一覧から撮影対象を選んでください')
        self.selected = candidate
        self.progress = {**self.progress, 'status': 'connecting', 'candidates': []}
        self.thread = threading.Thread(target=self.run, daemon=True, name='FacialForge-Unreal')
        self.thread.start()

    def capture(self, client, scratch):
        guard = f'import builtins\nactive=getattr(builtins,{_STATE!r},None)\n'
        match = f'active is not None and active[0]=={self.token!r}'
        cleanup = guard + f"""
if {match}:
    try:
        active[1].close()
    finally:
        delattr(builtins, {_STATE!r})
True
"""
        with cleanup_after(lambda: client.python(cleanup), 'UE撮影の後片付け'):
            client.python(guard + f"""
if active is not None:
    raise RuntimeError('別のFacialForge撮影が実行中です')
""" + self.studio_script() + f"""
stage = namespace['Studio']({str(scratch)!r}, {CHANNELS!r}, {self.selected!r}, {self.ue_project!r})
setattr(builtins, {_STATE!r}, ({self.token!r}, stage))
await stage.setup()
True
""")
            for completed, pose in enumerate(self.poses, 1):
                self.progress = {**self.progress, 'status': 'running', 'pose': pose}
                self.metrics[pose] = client.python(guard + f"""
if not ({match}):
    raise RuntimeError('撮影セッションが見つかりません')
await active[1].shoot(call_tool, {pose!r})
""")
                self.progress = {**self.progress, 'completed': completed}

    def run(self):
        scratch = self.project/('.facial-forge-ue-'+self.token)
        try:
            client = connect()
            if self.selected is None:
                discovery = client.python(self.studio_script() + "namespace['discover_metahumans']()")
                self.ue_project = discovery['project']
                candidates = discovery['candidates']
                if not candidates:
                    raise ValueError('撮影できるMetaHumanが見つかりません')
                if len(candidates) > 1:
                    self.progress = {**self.progress, 'status': 'awaiting_selection', 'candidates': candidates}
                    return
                self.selected = candidates[0]
            scratch.mkdir()
            with cleanup_after(lambda: shutil.rmtree(scratch) if scratch.exists() else None, '撮影用ファイルの削除'):
                self.capture(client, scratch)
                self.progress = {**self.progress, 'status': 'validating'}
                build_manifest(scratch, self.poses)
                folder = self.project/'ARKit-FacialReferenceSet'
                if folder.exists():
                    folder = self.project/('ARKit-FacialReferenceSet-'+self.token[:8])
                if folder.exists():
                    raise FileExistsError(str(folder))
                scratch.rename(folder)
                self.folder = folder
            self.progress = {**self.progress, 'status': 'completed'}
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__
            self.progress = {**self.progress, 'status': 'failed', 'error': self.error}
