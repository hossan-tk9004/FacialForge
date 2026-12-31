"""Persistent workspace and loopback-only transport. No bpy or AI requests here."""
import copy
import hashlib
import json
import mimetypes
import queue
import secrets
import threading
import time
import unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from . import core, weights_core, symmetry_core

ANGLES = weights_core.ANGLES
BUSY = {'queued', 'running', 'stopping'}


def batch_selection(poses, batch_ids='', all_batches=False, symmetry=False):
    """Resolve one-based batches in entered order; reject the entire invalid request."""
    count = (len(poses) + 4) // 5
    if all_batches is True:
        numbers = list(range(1, count + 1))
    else:
        if not isinstance(batch_ids, str) or len(batch_ids) > 1000:
            raise ValueError('バッチ番号をカンマ区切りで入力してください（例：1,3,5）')
        fields = unicodedata.normalize('NFKC', batch_ids).split(',')
        if not fields or any(not f.strip().isascii() or not f.strip().isdigit() for f in fields):
            raise ValueError('バッチ番号をカンマ区切りで入力してください（例：1,3,5）')
        numbers = list(dict.fromkeys(int(f.strip()) for f in fields))
        if any(n < 1 or n > count for n in numbers):
            raise ValueError(f'バッチ番号は1～{count}で指定してください')
    selected = [p for n in numbers for p in poses[(n-1)*5:n*5]]
    if symmetry:
        selected = [p for p in selected if not (p.endswith('Right') and p[:-5]+'Left' in poses)]
    return selected, numbers


def view_defaults(angle):
    priority, strictness = weights_core.DEFAULTS[angle]
    return dict(status='pending', feedback='', memo='', weight=priority, priority=priority,
                strictness=strictness, selected='', versions=[])


def legacy_weight(angle,priority,strictness):
    old={'front':(100,90),'left_45':(30,30),'right_45':(30,30),'left_90':(15,20),'right_90':(15,20)}
    return weights_core.DEFAULTS[angle][0] if (priority,strictness)==old.get(angle) else priority


class Workspace:
    def __init__(self, root, initial=None, read_only=False):
        self.read_only=read_only
        self.root = Path(root).absolute() if read_only else Path(root).resolve()
        self.path = self.root / 'web-workspace' / 'workspace.json'
        if not read_only:self.path.parent.mkdir(parents=True, exist_ok=True)
        self.assets = {}
        self.data = dict(schema_version=1, selected='Neutral', batch=0, config=initial or {},
                         poses=[], reviews={}, logs=[], jobs=[], approvals={}, profiles={})
        if not read_only and self.path.exists():
            loaded = json.loads(self.path.read_text(encoding='utf-8'))
            if not isinstance(loaded, dict) or loaded.get('schema_version') != 1:
                raise ValueError('未対応のworkspace形式です。元ファイルを保持して確認してください')
            if not isinstance(loaded.get('config'), dict):
                raise ValueError('workspace の設定形式が不正です。元ファイルを保持して確認してください')
            self.data.update(loaded)
        config = self.data['config']
        config.pop('codexPath', None)
        for image, shared, default in (
            ('imageModelMode', 'modelMode', 'AUTO'),
            ('imageManualModel', 'manualModel', core.AUTO_MODELS['REFERENCE_IMAGE'][0]),
            ('imageManualEffort', 'manualEffort', core.AUTO_MODELS['REFERENCE_IMAGE'][1]),
        ):
            config.setdefault(image, config.get(shared, default))
        # Migrate shared image settings before filling missing editing preferences.
        config.setdefault('modelMode', 'AUTO')
        config.setdefault('manualModel', core.AUTO_MODELS['MODEL_EDIT'][0])
        config.setdefault('manualEffort', core.AUTO_MODELS['MODEL_EDIT'][1])
        # A generation thread cannot survive a Blender restart. Do not silently retry it.
        for job in self.data['jobs']:
            if job.get('phase') in BUSY:
                job['phase'] = 'interrupted'
                job['error'] = '前回の処理が終了していません。造形は保存状態を確認して再開してください。'
        progress=self.data.get('generationProgress')
        if progress and progress.get('status') in BUSY and not progress.get('dot_run'):
            progress.update(status='interrupted',current=None)
        batch=self.data.get('sculptBatch')
        if batch and batch.get('status') in ('running','stopping'):
            batch['status']='interrupted'
        self.dirty = False
        self.unify_weights()

    def unify_weights(self):
        if self.data.get('weight_ui_version')==2:return
        for profile in self.data['reviews'].values():
            for angle,row in profile.get('views',{}).items():
                value=legacy_weight(angle,row.get('priority',weights_core.DEFAULTS[angle][0]),row.get('strictness'))
                row.update(weight=value,priority=value,strictness=value)
        self.data['profiles']={}
        self.data['weight_ui_version']=2
        self.dirty=True

    def profile(self, pose):
        if pose == 'Neutral' or pose not in self.data['poses']:
            raise ValueError('生成対象の表情を選んでください')
        return self.data['reviews'].setdefault(pose, dict(feedback='', memo='',
                views={a: view_defaults(a) for a in ANGLES}))

    def log(self, message, attention=False):
        line = time.strftime('%H:%M:%S') + '  ' + str(message)
        self.data['logs'].insert(0, line)
        del self.data['logs'][160:]
        if attention:
            lines = self.data.setdefault('attentionLogs', [])
            lines.insert(0, line)
            del lines[160:]
        self.dirty = True

    def copy_opposite_settings(self, pose):
        other = pose[:-4]+'Right' if pose.endswith('Left') else pose[:-5]+'Left' if pose.endswith('Right') else ''
        if pose not in self.data['poses'] or other not in self.data['poses']:
            raise ValueError('左右に対のある表情を選んでください')
        origin = self.data['reviews'].get(other) or dict(memo='',views={a:view_defaults(a) for a in ANGLES})
        target = self.profile(pose)
        target['memo'] = origin['memo']
        for angle, source in symmetry_core.VIEW_MAP.items():
            for key in ('priority','strictness','memo'):
                target['views'][angle][key] = origin['views'][source][key]
            value=target['views'][angle]['priority']
            target['views'][angle].update(weight=value,strictness=value)
        # Image reviews are unchanged; previously exported modelling instructions are now outdated.
        self.data['profiles'].pop(pose,None)
        for key in ('weightsExport','handoffPrompt','handoffPath'):
            self.data.pop(key,None)
        self.log(other+' → '+pose+' の造形設定をコピー（左右アングルを交換・文章は原文のまま）')
        return other

    def save(self):
        if self.read_only:return
        core.write_json(self.path, self.data)
        self.dirty = False

    def asset(self, path):
        path = Path(path).resolve()
        if not path.is_file():
            return ''
        key = hashlib.sha256(str(path).encode()).hexdigest()[:32]
        self.assets[key] = path
        return 'asset/' + key

    def invalidate(self, pose):
        self.data['approvals'].pop(pose, None)
        self.data['profiles'].pop(pose, None)

    def add_version(self, pose, angle, version, select=True):
        row = self.profile(pose)['views'][angle]
        if not any(v['id'] == version['id'] for v in row['versions']):
            row['versions'].append(version)
        if select:
            if row['selected'] != version['id']:
                row.pop('approval_inheritance',None);row.pop('approval_previous_status',None)
                self.invalidate(pose)
                row['status'] = 'pending'
                # Mirrored approvals depend on the exact chosen source revision.
                for other_pose, profile in self.data['reviews'].items():
                    for other in profile['views'].values():
                        derived = next((v for v in other['versions'] if v['id'] == other['selected']), None)
                        if (derived and derived.get('source_pose') == pose and derived.get('source_angle') == angle
                                and derived.get('source_version') != version['id']):
                            derived['stale'] = True
                            other['status'] = 'pending'
                            self.invalidate(other_pose)
            row['selected'] = version['id']
            self.export_pose(pose)
        self.dirty = True

    def export_pose(self, pose):
        """Readable, reusable current selection; immutable history remains authoritative."""
        folder = self.root / 'web-generation' / pose
        folder.mkdir(parents=True, exist_ok=True)
        images = {}
        for angle in ANGLES:
            version = self.selected(pose, angle)
            if not version:
                continue
            source = Path(version['image'])
            if not source.is_file():
                continue
            target = folder / (angle + '.png')
            if source.resolve() != target.resolve():
                target.write_bytes(source.read_bytes())
            images[angle] = dict(file=target.name, history=version['image'],
                                 sha256=version['sha256'], status=self.profile(pose)['views'][angle]['status'])
        core.write_json(folder / 'pose.json', dict(schema_version=1, pose_id=pose,
                        angle_order=list(ANGLES), images=images,
                        note='Current selected revisions; approval is recorded separately.'))

    def selected(self, pose, angle):
        row = self.profile(pose)['views'][angle]
        return next((v for v in row['versions'] if v['id'] == row['selected']), None)

    def approve(self, pose, angles, capture_report):
        profile = self.profile(pose)
        # Validate the whole request before changing any statuses.
        for angle in angles:
            version = self.selected(pose, angle)
            if not version or version.get('stale') or weights_core.sha(version['image']) != version['sha256']:
                raise ValueError('画像がないか変更されています: ' + angle)
        for angle in angles:
            profile['views'][angle].pop('approval_inheritance',None)
            profile['views'][angle].pop('approval_previous_status',None)
            profile['views'][angle]['status'] = 'approved'
        self.invalidate(pose)
        if all(profile['views'][a]['status'] == 'approved' for a in ANGLES):
            self.record_approval(pose)
        self.export_pose(pose)
        self.dirty = True
        self.sync_mirror_approvals()

    def record_approval(self,pose,inherited=False):
        selected = {a: self.selected(pose, a) for a in ANGLES}
        # The retained versions carry the capture binding from generation time.
        captures = {v.get('capture_report', '') for v in selected.values()}
        identities = {v.get('neutral_dir', '') for v in selected.values()}
        if len(captures) != 1 or len(identities) != 1:
            for row in self.profile(pose)['views'].values():row['status']='pending'
            raise ValueError('異なるNeutralの画像が混在しています。採用する版を確認してください')
        folder = self.path.parent / 'approvals' / (pose + '_' + secrets.token_hex(6))
        folder.mkdir(parents=True)
        record = dict(schema_version=1, pose_id=pose, review_state='approved',
                      approved_by='user_via_symmetry' if inherited else 'user', recorded_at_utc=core.datetime.now(core.timezone.utc).isoformat(),
                      approval_evidence='Inherited from user-approved mirrored source revisions' if inherited else 'Facial Forge Web workspace: explicit approve button',
                      inherited_views={a:row['approval_inheritance'] for a,row in self.profile(pose)['views'].items() if row.get('approval_inheritance')},
                      target_capture_report=next(iter(captures)),
                      views={a: dict(image=v['image'], report=v.get('report', ''), sha256=v['sha256'])
                             for a, v in selected.items()})
        path = folder / 'approval.json'
        core.write_json(path, record)
        self.data['approvals'][pose] = str(path)

    def sync_mirror_approvals(self):
        """Inherit only exact selected mirror revisions; independent images require review."""
        rows={(pose,a):row for pose,p in self.data['reviews'].items() if pose in self.data['poses'] for a,row in p['views'].items()}
        base={key:(row.get('approval_previous_status','pending') if row.get('approval_inheritance') and row['status']=='approved' else row['status']) for key,row in rows.items()}
        statuses=dict(base);proofs={}
        if self.data['config'].get('symmetry'):
            for _ in range(len(rows)+1):
                changed=False
                for (pose,a),row in rows.items():
                    if base[(pose,a)] in ('approved','feedback'):continue
                    version=self.selected(pose,a)
                    if not version or version.get('stale') or not (version.get('mirrored') or version.get('operation')=='opposite_angle_flip'):continue
                    source=(version.get('source_pose'),version.get('source_angle'))
                    if source==(pose,a) or statuses.get(source)!='approved':continue
                    origin=self.selected(*source)
                    if not origin or origin.get('stale') or version.get('source_version')!=origin['id']:continue
                    if any(version.get(k,'')!=origin.get(k,'') for k in ('neutral_dir','capture_report')):continue
                    proof=dict(source_pose=source[0],source_angle=source[1],source_version=origin['id'],target_version=version['id'])
                    if row.get('approval_inheritance')!=proof:
                        try:
                            if weights_core.sha(version['image'])!=version['sha256'] or weights_core.sha(origin['image'])!=origin['sha256']:continue
                        except (OSError,KeyError):continue
                    if statuses[(pose,a)]!='approved':changed=True
                    statuses[(pose,a)]='approved';proofs[(pose,a)]=proof
                if not changed:break
        touched=set()
        for key,row in rows.items():
            before=(row['status'],row.get('approval_inheritance'))
            if key in proofs:
                row.update(status='approved',approval_inheritance=proofs[key],approval_previous_status=base[key])
            else:
                row['status']=base[key];row.pop('approval_inheritance',None);row.pop('approval_previous_status',None)
            if before!=(row['status'],row.get('approval_inheritance')):touched.add(key[0])
        for pose in touched:
            self.invalidate(pose)
            if all(row['status']=='approved' for row in self.profile(pose)['views'].values()):self.record_approval(pose,inherited=True)
            self.export_pose(pose)
        if touched:self.dirty=True

    def weights(self, pose):
        approval = self.data['approvals'].get(pose)
        if not approval:
            raise ValueError('先に5方向すべてを承認してください')
        profile = self.profile(pose)
        rows = {a: dict(priority=profile['views'][a]['priority'],
                        shape_strictness=profile['views'][a]['strictness'], memo=profile['views'][a]['memo'])
                for a in ANGLES}
        return weights_core.make_profile(approval, rows, profile['memo'])

    def public(self):
        result = copy.deepcopy(self.data)
        for profile in result['reviews'].values():
            for row in profile['views'].values():
                for version in row['versions']:
                    version['url'] = self.asset(version['image'])
        return result


class Transport:
    """HTTP threads only handle bytes/snapshots; all commands run on Blender's timer."""
    def __init__(self, static_root):
        self.static_root = Path(static_root).resolve()
        self.commands = queue.Queue(maxsize=128)
        self.lock = threading.Lock()
        self.snapshot = {}
        self.assets = {}
        self.token = secrets.token_urlsafe(32)
        self.server = None

    def publish(self, state, assets):
        with self.lock:
            self.snapshot = copy.deepcopy(state)
            self.assets = dict(assets)

    def start(self):
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, status, body, content_type='application/json; charset=utf-8'):
                if not isinstance(body, bytes):
                    body = json.dumps(body, ensure_ascii=False).encode()
                self.send_response(status)
                self.send_header('Content-Type', content_type)
                self.send_header('Content-Length', str(len(body)))
                self.send_header('Cache-Control', 'no-store')
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.send_header('Referrer-Policy', 'no-referrer')
                self.send_header('X-Frame-Options', 'DENY')
                self.end_headers()
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def route(self):
                prefix = '/t/' + owner.token + '/'
                if self.headers.get('Host') != owner.authority:
                    return None
                path = urlsplit(self.path).path
                return path[len(prefix):] if path.startswith(prefix) else None

            def do_GET(self):
                route = self.route()
                if route is None:
                    return self.reply(403, {'error': 'Forbidden'})
                if route == 'api/state':
                    with owner.lock:
                        result = copy.deepcopy(owner.snapshot)
                    return self.reply(200, result)
                if route.startswith('asset/'):
                    with owner.lock:
                        path = owner.assets.get(route[6:])
                else:
                    # No client supplied filesystem path can escape the static root.
                    path = (owner.static_root / (route or 'index.html')).resolve()
                    if not path.is_relative_to(owner.static_root):
                        path = None
                try:
                    if path is None or not path.is_file():
                        return self.reply(404, {'error': 'Not found'})
                    return self.reply(200, path.read_bytes(), mimetypes.guess_type(path.name)[0] or 'application/octet-stream')
                except OSError:
                    return self.reply(404, {'error': 'Asset unavailable'})

            def do_POST(self):
                if (self.route() != 'api/command' or self.headers.get('Origin') != 'http://' + owner.authority
                        or self.headers.get('Content-Type', '').split(';')[0] != 'application/json'):
                    return self.reply(403, {'error': 'Forbidden'})
                try:
                    size = int(self.headers.get('Content-Length', 0))
                    if not 0 < size <= 2_000_000:
                        raise ValueError('Request size')
                    command = json.loads(self.rfile.read(size))
                    if not isinstance(command, dict) or not isinstance(command.get('action'), str):
                        raise ValueError('Invalid command')
                    command['id'] = secrets.token_hex(8)
                    owner.commands.put_nowait(command)
                    self.reply(202, {'command_id': command['id']})
                except (ValueError, queue.Full):
                    self.reply(400, {'error': 'Invalid request or queue full'})

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        self.authority = '127.0.0.1:' + str(self.server.server_port)
        self.url = 'http://' + self.authority + '/t/' + self.token + '/'
        threading.Thread(target=self.server.serve_forever, name='FacialForge-HTTP', daemon=True).start()
        return self.url

    def close(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
