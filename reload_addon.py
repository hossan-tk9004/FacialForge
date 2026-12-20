"""Run inside Blender. Refresh this add-on only, without touching the user's scene."""
import importlib
import importlib.util
import json
from pathlib import Path
import sys

import addon_utils
import bpy

NAME = "FacialForge"
LEGACY_NAME = "loopcut_image_probe"
SETTINGS_PROPERTY = "loopcut_image_probe"
SOURCE = Path(__file__).resolve().parent
PRESERVE = (
    "codex_binary", "output_root", "model_mode", "stage", "manual_model", "manual_effort",
    "use_references", "reference_root", "target_neutral_dir", "pose_id", "angle", "note",
    "feedback", "prompt", "report_path", "regeneration_source_report",
    "comparison_parent_report", "comparison_new_report",
    "capture_primary", "capture_forward", "capture_textures", "capture_lighting", "capture_scale", "capture_offset_x", "capture_offset_z",
    "capture_resolution", "capture_preview_framing", "capture_last_report", "capture_view_angle",
    "symmetry_enabled", "symmetry_anchor", "symmetry_report", "symmetry_angle",
    "deform_primary", "deform_instructions",
    "handoff_target", "handoff_prompt",
    "weight_approval", "weight_profile", "weight_expression_memo", "weight_view_angle", "weight_handoff",
    "native_report", "native_status", "native_chat_export", "reference_view_angle", "usage_snapshot", "usage_status", "native_sculpt_job", "rig_job", "use_blender_skill", "native_sculpt_strength",
    "sculpt_job", "sculpt_view_angle", "sculpt_status",
)


def reload_addon():
    migrate = LEGACY_NAME in bpy.context.preferences.addons
    persist = migrate or NAME not in bpy.context.preferences.addons
    spec = importlib.util.find_spec(NAME)
    if spec is None or not spec.origin or Path(spec.origin).resolve() != SOURCE / "__init__.py":
        raise RuntimeError("このプロジェクトのFacialForgeがLoopcutにインストールされていません")
    current_name = LEGACY_NAME if migrate else NAME
    old = sys.modules.get(current_name)
    workspace = getattr(old, 'web_workspace', None)
    if workspace and workspace.active():
        raise RuntimeError('Facial Forgeの処理完了後に再読み込みしてください')
    codex_worker = getattr(old, 'codex_sculpt', None)
    if codex_worker and codex_worker.active():
        raise RuntimeError('CODEX造形完了後に再読み込みしてください')
    native = getattr(old, 'native_loopcut', None)
    if native and native.active():
        raise RuntimeError('Loopcut標準テスト完了後に再読み込みしてください')
    worker = getattr(getattr(old, 'sculpt_ui', None), '_process', None)
    if worker is not None and worker.poll() is None:
        raise RuntimeError('造形テスト実行中は強制再読み込みできません。停止・完了後に実行してください。')
    thread = getattr(old, "_thread", None)
    if thread is not None and thread.is_alive():
        raise RuntimeError("Facial Forgeで生成処理が実行中です。停止後、処理が終了してから再実行してください。")
    values = {}
    props = getattr(bpy.context.window_manager, SETTINGS_PROPERTY, None)
    if props is not None:
        for field in PRESERVE:
            try:
                values[field] = getattr(props, field)
            except (AttributeError, TypeError, ValueError):
                pass
    def unique_rows(rows):
        selected = {}
        for row in rows:
            selected[row.name] = selected.get(row.name, False) or row.include
        return list(selected.items())
    # Repair any duplicate rows retained from earlier reload versions, preserving
    # the effective selected set (an object was included if any row was checked).
    capture_objects = unique_rows(getattr(props, 'capture_objects', []))
    deform_objects = unique_rows(getattr(props, 'deform_objects', []))
    weight_rows = [{key: getattr(row, key) for key in ('name', 'priority', 'shape_strictness', 'memo')}
                   for row in getattr(props, 'weight_angles', [])]
    classes = tuple(getattr(old, "CLASSES", ()))
    old_poll = getattr(old, "poll", None)
    if old is not None and getattr(old, "__addon_enabled__", False):
        addon_utils.disable(current_name, default_set=migrate)
    elif migrate:
        bpy.context.preferences.addons.remove(bpy.context.preferences.addons[LEGACY_NAME])
    leftover_previews = getattr(old, "_previews", None)
    if leftover_previews is not None:
        bpy.utils.previews.remove(leftover_previews)
        old._previews = None
    # Also clean a partially disabled registration, restricted to this add-on's classes.
    if old_poll is not None and bpy.app.timers.is_registered(old_poll):
        bpy.app.timers.unregister(old_poll)
    if hasattr(bpy.types.WindowManager, SETTINGS_PROPERTY):
        delattr(bpy.types.WindowManager, SETTINGS_PROPERTY)
    for cls in reversed(classes):
        if getattr(cls, "is_registered", False):
            bpy.utils.unregister_class(cls)
    removed = [name for name in sys.modules if any(name == key or name.startswith(key + ".") for key in (NAME, LEGACY_NAME))]
    for name in removed:
        del sys.modules[name]
    importlib.invalidate_caches()
    module = addon_utils.enable(NAME, default_set=persist)
    if module is None:
        raise RuntimeError("Facial Forgeの読み込みに失敗しました。Blenderのシステムコンソールを確認してください。")
    if Path(module.__file__).resolve() != SOURCE / "__init__.py":
        raise RuntimeError(f"別のインストール先が読み込まれました: {module.__file__}")
    if module.core.VERSION != '.'.join(map(str, module.bl_info['version'])) or not hasattr(module.core, "choose_model"):
        raise RuntimeError("Facial Forgeの画面と内部モジュールが一致しません")
    props = module.settings()
    # Restore the actual discovered model choices before restoring an EnumProperty value.
    old_models = getattr(old, "_models", None)
    if old_models:
        module._models = old_models
    for field, value in values.items():
        try:
            setattr(props, field, value)
        except (AttributeError, TypeError, ValueError):
            pass
    # WindowManager ID-properties can survive RNA unregister/re-register.
    # Clear retained collections before restoring, or reload duplicates rows.
    props.capture_objects.clear()
    props.deform_objects.clear()
    for name, included in capture_objects:
        row = props.capture_objects.add()
        row.name, row.include = name, included
    for name, included in deform_objects:
        row = props.deform_objects.add()
        row.name, row.include = name, included
    props.weight_angles.clear()
    for item in weight_rows:
        row = props.weight_angles.add()
        for key, value in item.items():
            setattr(row, key, value)
    module.selected_model(props)
    module.redraw()
    if persist and bpy.ops.wm.save_userpref() != {'FINISHED'}:
        raise RuntimeError("Facial Forgeの有効化を保存できませんでした")
    result = {
        "status": "passed", "addon_version": list(module.bl_info["version"]),
        "core_version": module.core.VERSION, "source": str(Path(module.__file__).resolve()),
        "removed_module_names": removed, "settings_restored": sorted(values),
        "generation_started": False, "scene_saved_or_replaced": False,
    }
    print("FACIAL_FORGE_RELOADED", json.dumps(result, ensure_ascii=False), flush=True)
    return result


if __name__ == "__main__":
    reload_addon()
