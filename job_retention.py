"""Keep resumable job data until the result is saved in a working blend."""
import json
import re
import shutil
import stat
from pathlib import Path

import bpy

from . import core, joint_skinning, shape_revisions

JOB_NAME = re.compile(r'\d{8}_\d{6}_[0-9a-f]{8}')
RIG_NAME = re.compile(r'[0-9a-f]{32}')
RIG_LABELS = {'eyes': '目', 'jaw': '顎'}
ROUND_NAME = re.compile(r'round_\d+_[0-9a-f]{8}')
BLEND_COPY = re.compile(r'(input|candidate|paused)\.blend\d*')
RIG_BLEND_COPY = re.compile(r'(before-rig|rig-result|rig-paused)\.blend\d*')
RIG_ATTACHMENT = re.compile(r'eyes_[a-z0-9_]+_Up_Down_In_Out__Left_Right\.png')
TRANSIENT_DIRS = {'viewport-checks', 'quality-inputs', 'images', 'mcp-transport'}
TRANSIENT_FILES = {
    'prompt.md', 'additional_instructions.txt', 'chat.json', 'chat.txt', 'response.md',
    'response.txt', 'run-state.json', 'quality-captures.json', 'codex-report.json',
    'restore.json',
}
BACKUP_OWNER = '_facial_forge_backup_job'
EXTERNAL_SYMMETRY = 'external_python_symmetry'


def read(path):
    if linked(path):
        raise ValueError(f'ジョブ記録がリンクです: {path.name}')
    data = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data, dict):
        raise ValueError(f'ジョブ記録の形式が不正です: {path.name}')
    return data


def write_result(path, result):
    temporary = path.with_suffix('.json.tmp')
    try:
        if linked(temporary):
            raise ValueError('造形結果の一時ファイルがリンクです')
    except FileNotFoundError:
        pass
    core.write_json(path, result)


def linked(path):
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0))


def production_path(root, job):
    """Only accept Facial Forge's own direct job and review directories."""
    base = Path(root).resolve() / 'native-sculpt'
    path = Path(job)
    relative = path.relative_to(base)
    parts = relative.parts
    if not parts or not JOB_NAME.fullmatch(parts[0]):
        raise ValueError('管理対象の造形ジョブではありません')
    if len(parts) != 1 and (len(parts) != 3 or parts[1] != 'quality-reviews' or not ROUND_NAME.fullmatch(parts[2])):
        raise ValueError('管理対象の造形ジョブではありません')
    for item in (base, *(base.joinpath(*parts[:i]) for i in range(1, len(parts)+1))):
        if linked(item) or not item.is_dir():
            raise ValueError('造形ジョブの保存先が変更されています')
    return base / parts[0]


def rig_path(root, job):
    base = Path(root).resolve()/'joint-skinning'
    folder = Path(job)
    if folder.parent != base or not RIG_NAME.fullmatch(folder.name):
        raise ValueError('管理対象のジョイント処理ではありません')
    if any(linked(path) or not path.is_dir() for path in (base, folder)):
        raise ValueError('ジョイント処理の保存先が変更されています')
    return folder


def key_hashes(scene, names, key_name):
    values = {}
    for name in names:
        obj = scene.objects.get(name)
        keys = obj.data.shape_keys if obj and obj.type == 'MESH' else None
        key = keys.key_blocks.get(key_name) if keys else None
        if not key or key == keys.reference_key:
            raise ValueError(f'保存を確認する候補キーが見つかりません: {name}')
        values[name] = shape_revisions.coordinate_hash(key)
    return values


def mark_complete(root, job, manifest, scene):
    folder = production_path(root, job)
    if Path(manifest.get('production_job', job)) != folder or scene.name != manifest['source_scene']:
        raise ValueError('造形と品質確認の対応が一致しません')
    path = folder / 'result.json'
    result = read(path)
    result['retention'] = {
        'status': 'pending_save',
        'final_job': str(job),
        'hashes': key_hashes(scene, manifest['deformation_targets'], manifest['shape_key']),
    }
    write_result(path, result)
    return str(folder)


def archived(root, job):
    try:
        folder = production_path(root, job)
        return read(folder/'result.json').get('retention', {}).get('status') in ('saved', 'cleaned')
    except (OSError, ValueError, TypeError):
        return False


def job_folders(folder):
    yield folder
    reviews = folder/'quality-reviews'
    if reviews.exists() and not linked(reviews):
        for path in reviews.iterdir():
            if ROUND_NAME.fullmatch(path.name) and not linked(path) and path.is_dir():
                yield path


def check_tree(path):
    if linked(path):
        raise ValueError(f'リンクを含むジョブデータは整理できません: {path.name}')
    if path.is_dir():
        for entry in path.iterdir():
            check_tree(entry)


def remove_backup_scenes(folder):
    in_use = {window.scene for wm in bpy.data.window_managers for window in wm.windows}
    for scene in list(bpy.data.scenes):
        if (scene not in in_use and scene.get(BACKUP_OWNER) == str(folder)
                and scene.name.startswith(('FF_Backup_', 'FF_BeforeRestore_', 'FF_BeforeUndoRestore_'))):
            bpy.data.scenes.remove(scene)


def remove_archived_backup_scenes(root):
    owners = {str(scene[BACKUP_OWNER]) for scene in bpy.data.scenes if scene.get(BACKUP_OWNER)}
    for owner in owners:
        try:
            if Path(owner).parent == Path(root).resolve()/'joint-skinning':
                folder = rig_path(root, owner)
                if read(folder/'result.json').get('retention', {}).get('status') in ('saved', 'cleaned'):
                    remove_backup_scenes(owner)
            elif archived(root, owner):
                remove_backup_scenes(owner)
        except (OSError, ValueError, TypeError):
            continue


def transient(entry):
    return (entry.name in TRANSIENT_DIRS or entry.name in TRANSIENT_FILES
            or BLEND_COPY.fullmatch(entry.name)
            or (entry.name.startswith('reference_') and entry.suffix.lower() == '.png'))


def remove_transients(paths):
    for entry in paths:
        check_tree(entry)
    for entry in paths:
        if entry.is_dir():
            shutil.rmtree(entry)
        else:
            entry.unlink()


def saved_keys_match(folder, manifest, record):
    scene = bpy.data.scenes.get(manifest['source_scene'])
    if not scene:
        return False
    row = next((item for item in shape_revisions.records(scene)
                if item['job'] == str(folder) and item['status'] in ('ready', 'applied')), None)
    if not row or not record['hashes'] or set(row['objects']) != set(record['hashes']):
        return False
    try:
        return key_hashes(scene, row['objects'], row['key']) == record['hashes']
    except ValueError:
        return False


def finish_external_symmetry_saves(blend=None):
    """External jobs are discoverable from their tagged scenes without the web runtime."""
    owners = {Path(scene[BACKUP_OWNER]) for scene in bpy.data.scenes
              if scene.name.startswith('FF_Backup_Mirror_') and scene.get(BACKUP_OWNER)}
    for folder in owners:
        base = folder.parent
        if base.name != 'symmetry-external' or not RIG_NAME.fullmatch(folder.name):
            continue
        try:
            if folder != folder.resolve() or any(linked(path) or not path.is_dir() for path in (base, folder)):
                continue
            path = folder/'result.json'
            result = read(path)
            if result.get('status') != 'shape_keys_ready_for_manual_review':
                continue
            record = result.get('retention', {})
            if record.get('status') not in ('pending_save', 'saved', 'cleaned'):
                continue
            manifest = read(folder/'sculpt.json')
            if (manifest.get('operation') != EXTERNAL_SYMMETRY
                    or Path(manifest['symmetry_job_folder']) != folder):
                continue
            if record.get('status') == 'cleaned':
                remove_backup_scenes(folder)
                continue
            if blend is None or any(blend.is_relative_to(base.parent/name)
                                    for name in ('symmetry-external', 'joint-skinning', 'native-sculpt')):
                continue
            if record['status'] == 'pending_save':
                if not saved_keys_match(folder, manifest, record):
                    continue
                record.update(status='saved', blend=str(blend))
                write_result(path, result)
            remove_transients([entry for entry in folder.iterdir() if transient(entry)])
            record['status'] = 'cleaned'
            write_result(path, result)
            remove_backup_scenes(folder)
        except FileNotFoundError:
            continue
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print('Facial Forge: 左右転写ジョブの整理を保留:', exc)


def clean_saved(root, folder, blend):
    folder = production_path(root, folder)
    if blend.is_relative_to(Path(root).resolve()/'native-sculpt'):
        return False
    path = folder/'result.json'
    result = read(path)
    record = result.get('retention', {})
    if record.get('status') == 'pending_save':
        manifest = read(folder/'sculpt.json')
        if not saved_keys_match(folder, manifest, record):
            return False
        record.update(status='saved', blend=str(blend))
        write_result(path, result)
    if record.get('status') != 'saved':
        return record.get('status') == 'cleaned'
    remove_transients([entry for job in job_folders(folder) for entry in job.iterdir() if transient(entry)])
    remove_backup_scenes(folder)
    record['status'] = 'cleaned'
    write_result(path, result)
    return True


def clean_saved_rig(root, folder, blend):
    folder = rig_path(root, folder)
    root = Path(root).resolve()
    if any(blend.is_relative_to(root/name) for name in ('joint-skinning', 'native-sculpt')):
        return False
    path = folder/'result.json'
    result = read(path)
    if result.get('operation') != joint_skinning.OPERATION or result.get('status') not in ('completed', 'unchanged'):
        return False
    record = result.get('retention', {})
    if record.get('status') == 'pending_save':
        manifest = read(folder/'rig.json')
        if (manifest.get('operation') != joint_skinning.OPERATION or manifest.get('kind') != result.get('kind')
                or Path(manifest['job_folder']) != folder or read(folder/'run-state.json').get('phase') != 'completed'):
            return False
        scene = bpy.data.scenes.get(manifest['source_scene'])
        backup = bpy.data.scenes.get(manifest['backup_scene'])
        if not scene or not backup or backup.get(BACKUP_OWNER) != str(folder):
            return False
        skinning = joint_skinning.skinning_contract(scene, manifest)
        if (not skinning['hierarchy'] or not skinning['weights']
                or joint_skinning.result_hash(joint_skinning.snapshot(scene), manifest) != record['result_hash']):
            return False
        record.update(status='saved', blend=str(blend))
        write_result(path, result)
    if record.get('status') != 'saved':
        return record.get('status') == 'cleaned'
    remove_transients([entry for entry in folder.iterdir()
                       if transient(entry) or RIG_BLEND_COPY.fullmatch(entry.name)
                       or RIG_ATTACHMENT.fullmatch(entry.name) or entry.name in ('request.json', 'sculpt.json')])
    remove_backup_scenes(folder)
    record['status'] = 'cleaned'
    write_result(path, result)
    return True


SAVE_CLEANUP = (
    ('sculptCleanupPending', clean_saved, '造形'),
    ('rigCleanupPending', clean_saved_rig, 'ジョイント処理'),
)


def interrupted(root, jobs, current, remembered=()):
    """List interrupted sculpt chains and individual joint jobs."""
    latest = {}
    for job in jobs:
        if job.get('operation') in ('sculpt', 'rig'):
            latest.pop(job['id'], None)
            latest[job['id']] = job
    for path in (*remembered, current):
        if path and path not in latest:
            operation = 'rig' if Path(path).parent == Path(root)/'joint-skinning' else 'sculpt'
            latest[path] = {'operation': operation, 'phase': 'unknown'}
    rig_base = Path(root)/'joint-skinning'
    try:
        if rig_base.is_dir() and not linked(rig_base):
            for folder in rig_base.iterdir():
                if RIG_NAME.fullmatch(folder.name) and str(folder) not in latest:
                    latest[str(folder)] = {'operation': 'rig', 'phase': 'unknown'}
    except OSError:
        pass
    options = {}
    for job_id, job in reversed(list(latest.items())):
        if job['phase'] not in ('interrupted', 'unknown'):
            continue
        try:
            if job['operation'] == 'rig':
                folder = rig_path(root, job_id)
                manifest = read(folder/'rig.json')
                if (manifest.get('operation') != 'joint_skinning'
                        or Path(manifest.get('job_folder', '')) != folder):
                    continue
                if (folder/'result.json').is_file() and read(folder/'result.json').get('status') in ('completed','unchanged'):
                    continue
                if job['phase'] == 'unknown' and read(folder/'run-state.json').get('phase') != 'interrupted':
                    continue
                options[str(folder)] = dict(id=job_id, folder=str(folder), operation='rig',
                                            pose=RIG_LABELS[manifest['kind']], stage='ジョイント処理')
                continue
            folder = production_path(root, job_id)
            if latest.get(str(folder), {}).get('phase') == 'completed' or str(folder) in options or archived(root, job_id):
                continue
            manifest = read(Path(job_id)/'sculpt.json')
            if manifest.get('schema_version') != 3 or Path(manifest.get('production_job', folder)) != folder:
                continue
            if job['phase'] == 'unknown' and read(Path(job_id)/'run-state.json').get('phase') != 'interrupted':
                continue
            options[str(folder)] = dict(id=job_id, folder=str(folder), operation='sculpt',
                                        pose=manifest['reference_profile']['pose_id'],
                                        stage='品質チェック' if manifest.get('quality_review') else '造形')
        except (OSError, ValueError, TypeError, KeyError):
            continue
    if current:
        # Put the current production first even when it stopped in a review subfolder.
        current_path = Path(current)
        return sorted(options.values(), key=lambda option: not current_path.is_relative_to(option['folder']))
    return list(options.values())


def prepare_discard(root, option):
    folder = (rig_path if option['operation']=='rig' else production_path)(root, option['id'])
    if bpy.data.filepath and Path(bpy.data.filepath).resolve().is_relative_to(folder):
        raise ValueError('開いているジョブの .blend を別の場所へ保存してから破棄してください')
    check_tree(folder)
    pending = folder.with_name('.discard-' + folder.name)
    if pending.exists() or pending.is_symlink():
        raise ValueError('このジョブの削除が既に保留されています')
    return folder, pending


def finish_discard(root, value):
    pending = Path(value)
    base = pending.parent
    pattern = {'native-sculpt': JOB_NAME, 'joint-skinning': RIG_NAME}.get(base.name)
    if (base.parent != Path(root).resolve() or not pattern
            or not pending.name.startswith('.discard-') or not pattern.fullmatch(pending.name[9:])):
        raise ValueError('管理対象の削除データではありません')
    if pending.exists():
        if linked(base):
            raise ValueError('造形ジョブの保存先が変更されています')
        check_tree(pending)
        shutil.rmtree(pending)


def discard_keys(option):
    """Only remove a matching checkpoint's un-applied key when nothing depends on it."""
    folder = Path(option['folder'])
    manifest = read(folder/'sculpt.json')
    scene = bpy.data.scenes.get(manifest['source_scene'])
    if not scene:
        return None, [], []
    records = shape_revisions.records(scene)
    row = next((item for item in records if item['job'] == str(folder)), None)
    if not row or row['status'] not in ('working', 'needs_review'):
        return scene, [], records
    try:
        checkpoint = read(Path(option['id'])/'run-state.json')
        hashes = checkpoint.get('geometry_hashes') or manifest.get('initial_key_hashes')
    except FileNotFoundError:
        hashes = manifest.get('initial_key_hashes')
    if not hashes or row['key'] != manifest['shape_key'] or set(row['objects']) != set(hashes):
        return scene, [], records
    keys_to_remove = []
    for name in row['objects']:
        obj = scene.objects.get(name)
        keys = obj.data.shape_keys if obj and obj.type == 'MESH' else None
        key = keys.key_blocks.get(row['key']) if keys else None
        if not key:
            continue
        if (key == keys.reference_key or obj.mode != 'OBJECT' or not obj.is_editable
                or not obj.data.is_editable or obj.data.users != 1
                or any(item is not row and item['key'] == row['key'] and name in item['objects']
                       and item['status'] != 'superseded' for item in records)
                or shape_revisions.coordinate_hash(key) != hashes[name]
                or any(other != key and other.relative_key == key for other in keys.key_blocks)):
            return scene, [], records
        prefix = key.path_from_id()
        if any(getattr(owner, field) == prefix or getattr(owner, field).startswith(prefix + '.')
               for owner, field in shape_revisions.animated_paths(keys, excluding_finish_for=obj)):
            return scene, [], records
        keys_to_remove.append((obj, key))
    return scene, keys_to_remove, [item for item in records if item is not row]
