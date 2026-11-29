"""Per-user last project pointer; never stores API keys or project assets."""
import json
import os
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


def write_project(folder):
    from . import core
    core.write_json(folder / 'project.json', dict(
        schema_version=1, name=folder.name, dataset='ARKit-FacialReferenceSet',
        outputs='outputs', workspace='outputs/web-workspace/workspace.json'))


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
