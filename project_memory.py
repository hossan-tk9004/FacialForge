"""Per-user last project pointer; never stores API keys or project assets."""
import json
import os
import re
from pathlib import Path


def default_workspace():
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        from .folder_picker import GUID

        shell = ctypes.WinDLL('shell32')
        ole = ctypes.WinDLL('ole32')
        lookup = shell.SHGetKnownFolderPath
        lookup.argtypes = [ctypes.POINTER(GUID), wintypes.DWORD, wintypes.HANDLE,
                           ctypes.POINTER(ctypes.c_void_p)]
        lookup.restype = ctypes.c_long
        ole.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        documents = ctypes.c_void_p()
        result = lookup(ctypes.byref(GUID('FDD39AD0-238F-46AF-ADB4-6C85480369C7')),
                        0, None, ctypes.byref(documents))
        try:
            if result < 0 or not documents:
                raise OSError(f'Windows のドキュメントフォルダを取得できません (0x{result & 0xffffffff:08X})')
            directory = Path(ctypes.wstring_at(documents))
        finally:
            if documents:
                ole.CoTaskMemFree(documents)
    else:
        directory = Path.home() / 'Documents'
    return directory / 'FacialForge' / 'default-workspace'


def character_name(value):
    if not isinstance(value, str):
        raise ValueError('キャラ名を入力してください')
    name = value.strip()
    if (not name or len(name) > 80 or name.startswith('.') or name.endswith('.')
            or any(ord(c) < 32 or c in '<>:"/\\|?*' for c in name)
            or name.casefold() in {'outputs', 'arkit-facialreferenceset', 'test-results', 'project.json'}
            or re.fullmatch(r'(?i:con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])', name.split('.')[0].rstrip())):
        raise ValueError('フォルダに使用できるキャラ名を入力してください')
    return 'default' if name.casefold() == 'default' else name


def output_root(folder, name):
    folder = Path(folder).resolve()
    name = character_name(name)
    target = folder / name / 'outputs'
    if name == 'default' and (folder/'outputs/web-workspace/workspace.json').is_file():
        if (target/'web-workspace/workspace.json').is_file():
            raise ValueError('旧 outputs と default/outputs の両方にデータがあります。保存先を確認してください')
        target = folder / 'outputs'
    if target.resolve() != target:
        raise ValueError('リンク先のフォルダはキャラの保存先に指定できません')
    return target


def characters(folder):
    folder = Path(folder).resolve()
    names = []
    for item in folder.iterdir():
        try:
            if (item.name.casefold() != 'default' and item.is_dir()
                    and (output_root(folder, item.name)/'web-workspace/workspace.json').is_file()):
                names.append(item.name)
        except (OSError, ValueError):
            continue
    return ['default', *sorted(names, key=str.casefold)]


def last_character(folder):
    try:
        name = character_name(json.loads((Path(folder)/'project.json').read_text(encoding='utf-8')).get('last_character'))
        if name in characters(folder):
            return name
    except (OSError, ValueError, AttributeError):
        pass
    return 'default'


def write_project(folder, character='default'):
    from . import core
    path = folder/'project.json'
    data = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
    if not isinstance(data, dict):
        raise ValueError('project.json の形式が不正です')
    root = output_root(folder, character).relative_to(folder.resolve())
    data.update(schema_version=1, name=folder.name, dataset='ARKit-FacialReferenceSet',
                outputs=root.as_posix(), workspace=(root/'web-workspace/workspace.json').as_posix(),
                last_character=character)
    core.write_json(path, data)


def settings_path():
    override=os.environ.get('FACIAL_FORGE_SETTINGS_DIR')
    if override:return Path(override)/'last-project.json'
    import bpy
    return Path(bpy.utils.user_resource('CONFIG'))/'facial_forge'/'last-project.json'


def load():
    try:
        record=json.loads(settings_path().read_text(encoding='utf-8'))
        if not isinstance(record, dict):return ''
        value=record.get('work_folder','')
        return value if record.get('schema_version')==1 and isinstance(value,str) and Path(value).is_absolute() else ''
    except (OSError,ValueError,TypeError):return ''


def save(folder):
    from . import core
    core.write_json(settings_path(),dict(schema_version=1,work_folder=str(folder)))


def selected_output_root():
    folder = Path(load() or default_workspace())
    return output_root(folder, last_character(folder))
