"""Copy the image workspace without carrying Blender job ownership across characters."""
import json
import shutil
from pathlib import Path

from . import core, job_retention, project_memory


ASSET_DIRS = tuple(map(Path, ('captures', 'web-generation', 'web-workspace/approvals', 'facial-jawOpen')))
ASSET_RECORDS = {'capture.json', 'pose.json', 'report.json', 'approval.json', 'symmetry.json'}
WORKSPACE_FIELDS = ('schema_version', 'selected', 'batch', 'config', 'poses', 'reviews',
                    'approvals', 'weight_ui_version', 'legacy_imported')
TEXT_FIELDS = {'memo', 'feedback', 'note', 'prompt', 'instructions', 'revisionPrompt', 'overallMemo', 'generationNote'}


def reserve_name(project, requested):
    base = project_memory.character_name(requested)
    used = {'default', *(path.name.casefold() for path in project.iterdir())}
    name, number = base, 0
    while name.casefold() in used:
        number += 1
        suffix = str(number)
        name = base[:80-len(suffix)].rstrip(' .') + suffix
    folder = project / name
    folder.mkdir()
    return folder


def rebase(value, source, target):
    if isinstance(value, dict):
        return {key: item if key in TEXT_FIELDS else rebase(item, source, target) for key, item in value.items()}
    if isinstance(value, list):
        return [rebase(item, source, target) for item in value]
    if isinstance(value, str):
        prefix = 'folder:' if value.startswith('folder:') else ''
        path = Path(value[len(prefix):])
        if path.is_absolute() and path.is_relative_to(source):
            relative = path.relative_to(source)
            if '..' not in relative.parts and any(relative.is_relative_to(directory) for directory in ASSET_DIRS):
                return prefix + str(target / relative)
    return value


def copy_assets(source, target, directory):
    if job_retention.linked(directory):
        raise ValueError('リンクされたキャラデータは複製できません: ' + directory.name)
    for path in directory.iterdir():
        if job_retention.linked(path):
            raise ValueError('リンクされたキャラデータは複製できません: ' + path.name)
        if path.is_dir():
            copy_assets(source, target, path)
        elif path.is_file() and (path.suffix.lower() == '.png' or path.name in ASSET_RECORDS):
            output = target / path.relative_to(source)
            if path.name in ASSET_RECORDS:
                data = json.loads(path.read_text(encoding='utf-8'))
                core.write_json(output, rebase(data, source, target))
            else:
                output.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, output)


def write(store, folder):
    target = folder / 'outputs'
    for relative in ASSET_DIRS:
        directory = store.root / relative
        if directory.exists():
            if directory.resolve() != directory:
                raise ValueError('リンクされたキャラデータは複製できません: ' + directory.name)
            copy_assets(store.root, target, directory)
    data = rebase({key: store.data[key] for key in WORKSPACE_FIELDS if key in store.data}, store.root, target)
    data['config'].update(characterName=folder.name, outputRoot=str(target), sculptJob='', rigJob='',
                          activeOperation='sculpt', autoResumeAfterCredits=False, baseline='', baselineSha='')
    for profile in data['reviews'].values():
        profile.pop('revisionSource', None)
    core.write_json(target/'web-workspace/workspace.json', data)
