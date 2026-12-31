# SPDX-FileCopyrightText: 2026 giken-hos
# SPDX-License-Identifier: GPL-3.0-or-later

bl_info = {
    "name": "FacialForge",
    "author": "Facial Reference Project",
    "version": (0, 37, 0),
    "blender": (4, 2, 0),
    "location": "3D View > Sidebar > Facial Forge",
    "description": "Loopcut HTML workspace for facial references, review and weighted Shape Keys",
    "category": "Animation",
}

import importlib
import importlib.util
import hashlib
import json
from pathlib import Path
import queue
import sys
import threading

import bpy
import bpy.utils.previews
from . import core
from . import capture, front_preview
from . import symmetry_core, symmetry_ui
from . import weights_core, weights_ui
from . import model_handoff
from . import sculpt_ui, native_loopcut, anatomy_contract, native_sculpt, usage_status, reference_view
from . import web_state, tile_images, auto_recovery, shape_revisions, model_symmetry, codex_sculpt, history_transport, project_memory, desktop_integration, joint_skinning, symmetry_transfer, quality_review, blender_skills, pose_preview, spike_cleanup, web_workspace
from . import job_retention, normal_finish

_probe = None
_thread = None
_previews = None
_image = None
_last = {}
_models = []
_model_enum_cache = []


def model_items(self, context):
    global _model_enum_cache
    rows = [
        {"model": "gpt-6.2-sol", "displayName": "GPT-6.2 Sol"},
        {"model": "gpt-6.2-astra", "displayName": "GPT-6.2 Astra"},
        {"model": "gpt-6.1-sol", "displayName": "GPT-6.1 Sol"},
        {"model": "gpt-6-astra", "displayName": "GPT-6 Astra"},
    ]
    rows = {m['model']:m for m in [*rows, *_models, *core.model_catalogs.get('codex', ()), *core.model_catalogs.get('loopcut', ())] if m.get('model')}.values()
    _model_enum_cache = [(m["model"], m.get("displayName") or m["model"], m["model"],
                          int.from_bytes(hashlib.sha256(m["model"].encode()).digest()[:4], "big") & 0x7fffffff)
                         for m in rows if m.get("model")]
    return _model_enum_cache


def selected_model(props):
    return core.choose_model(props.model_mode, props.stage, props.manual_model or "gpt-6.2-sol", props.manual_effort)

def redraw():
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            area.tag_redraw()


def settings():
    return bpy.context.window_manager.loopcut_image_probe


def show_image(path):
    global _image
    _image = bpy.data.images.load(str(path), check_existing=True)
    if min(_image.size) < 1:
        raise ValueError("Blender could not decode the generated image")
    if "generated" in _previews:
        del _previews["generated"]
    _previews.load("generated", str(path), "IMAGE")
    # Reuse an Image Editor if present; otherwise use a dedicated secondary window.
    area = next((a for w in bpy.context.window_manager.windows for a in w.screen.areas if a.type == "IMAGE_EDITOR"), None)
    if area:
        area.spaces.active.image = _image
    elif not bpy.app.background:
        try:
            before = {w.as_pointer() for w in bpy.context.window_manager.windows}
            bpy.ops.wm.window_new()
            window = next(w for w in bpy.context.window_manager.windows if w.as_pointer() not in before)
            area = max(window.screen.areas, key=lambda a: a.width * a.height)
            area.type = "IMAGE_EDITOR"
            area.spaces.active.image = _image
        except Exception:
            pass  # The sidebar preview still displays it without replacing the user's 3D View.
    return list(_image.size)


def poll():
    global _last, _thread, _models
    if _probe is None:
        return None
    while True:
        try:
            _last = _probe.updates.get_nowait()
        except queue.Empty:
            break
    props = settings()
    props.status = _last.get("status", "idle")
    props.report_path = str(_probe.folder / "report.json")
    if _last.get("available_models"):
        _models = _last["available_models"]
    if props.status == "ready_to_display":
        try:
            dimensions = show_image(_last["image_path"])
            props.regeneration_source_report = str(_probe.folder / "report.json")
            if _last.get("regeneration"):
                props.comparison_parent_report = _last["regeneration"]["parent_report"]
                props.comparison_new_report = str(_probe.folder / "report.json")
            _probe.update("loaded_headless" if bpy.app.background else "passed",
                          blender_loaded=True, blender_displayed=not bpy.app.background, decoded_dimensions=dimensions,
                          display_check="Decoded image assigned to Image Editor or sidebar preview; user confirms visual quality")
        except Exception as exc:
            _probe.update("display_error", error=str(exc))
        return 0.2
    if _thread and not _thread.is_alive():
        props.running = False
        _thread = None
        redraw()
        return None
    redraw()
    return 0.5


class ProbeSettings(bpy.types.PropertyGroup):
    codex_binary: bpy.props.StringProperty(name="Codex実行ファイル", subtype="FILE_PATH")
    output_root: bpy.props.StringProperty(name="結果保存先", subtype="DIR_PATH")
    model_mode: bpy.props.EnumProperty(name="モデル選択", items=[("AUTO", "自動（工程別）", "工程に割り当てたモデルを指定"), ("MANUAL", "手動", "プルダウンで明示指定")], default="AUTO")
    stage: bpy.props.EnumProperty(name="工程", items=[("REFERENCE_IMAGE", "参照画像生成", "Sol 6.1・中"), ("MODEL_EDIT", "造形", "Astra・高。造形は専用パネルから実行")], default="REFERENCE_IMAGE")
    manual_model: bpy.props.EnumProperty(name="AIモデル", items=model_items,
        default=int.from_bytes(hashlib.sha256(b"gpt-6.2-sol").digest()[:4], "big") & 0x7fffffff)
    manual_effort: bpy.props.EnumProperty(name="推論", items=[(level, level, "") for level in core.MODEL_EFFORTS], default="medium")
    use_references: bpy.props.BoolProperty(name="参照画像付き生成", default=True)
    reference_root: bpy.props.StringProperty(name="元の表情セット", subtype="DIR_PATH")
    target_neutral_dir: bpy.props.StringProperty(name="対象キャラNeutralフォルダ", subtype="DIR_PATH", description="front.pngなど5方向のNeutral画像があるフォルダ")
    pose_id: bpy.props.StringProperty(name="表情ID", default="eyeBlinkLeft")
    angle: bpy.props.EnumProperty(name="アングル", items=[(a, a, "被写体基準") for a in ("front", "left_45", "right_45", "left_90", "right_90")], default="front")
    note: bpy.props.StringProperty(name="補足メモ")
    feedback: bpy.props.StringProperty(name="今回の修正指示", description="再生成で変更したい箇所。継続条件の補足メモとは別です")
    regeneration_source_report: bpy.props.StringProperty(name="再生成元の記録", subtype="FILE_PATH")
    comparison_parent_report: bpy.props.StringProperty(subtype="FILE_PATH")
    comparison_new_report: bpy.props.StringProperty(subtype="FILE_PATH")
    prompt: bpy.props.StringProperty(name="テスト指示", default=core.PROMPT)
    status: bpy.props.StringProperty(default="idle")
    report_path: bpy.props.StringProperty(subtype="FILE_PATH")
    running: bpy.props.BoolProperty(default=False)
    diagnosis: bpy.props.StringProperty()


class PROBE_OT_diagnose(bpy.types.Operator):
    bl_idname = "image_probe.diagnose"
    bl_label = "1. 環境を確認（生成しません）"

    def execute(self, context):
        props = settings()
        if not props.codex_binary:
            props.codex_binary = core.locate_codex()
        if not props.output_root:
            props.output_root = str(project_memory.selected_output_root())
        if not props.reference_root:
            folder = project_memory.load()
            dataset = (Path(folder) if folder else project_memory.default_workspace()) / "ARKit-FacialReferenceSet"
            if dataset.is_dir():
                props.reference_root = str(dataset)
        spec = importlib.util.find_spec("loopcut")
        details = {"blender_version": bpy.app.version_string, "loopcut_found": spec is not None,
                   "loopcut_module": spec.origin if spec else None,
                   "codex_binary": props.codex_binary, "codex_exists": Path(props.codex_binary).is_file() if props.codex_binary else False}
        # Inspect only non-secret provider labels; do not read or export tokens/API keys.
        addon = context.preferences.addons.get("loopcut")
        if addon:
            prefs = addon.preferences
            details["loopcut_provider"] = getattr(prefs, "provider", "unknown")
            details["loopcut_model"] = getattr(prefs, "model", "")
        props.diagnosis = json.dumps(details, ensure_ascii=False)
        write_path = Path(bpy.path.abspath(props.output_root)).resolve() / "environment.json"
        core.write_json(write_path, details)
        self.report({"INFO"}, "環境情報を保存しました。画像生成とLoopcut標準読取は各テスト欄から実行します")
        return {"FINISHED"}


class PROBE_OT_force_reload(bpy.types.Operator):
    bl_idname = "image_probe.force_reload"
    bl_label = "Reload Facial Forge"

    def execute(self, context):
        if _thread and _thread.is_alive():
            self.report({"ERROR"}, "生成中です。停止後、処理が終了するまでお待ちください")
            return {"CANCELLED"}
        script = Path(__file__).resolve().with_name("reload_addon.py")
        def reload_after_operator_returns():
            import runpy
            runpy.run_path(str(script), run_name="__main__")
            return None
        bpy.app.timers.register(reload_after_operator_returns, first_interval=0.1)
        return {"FINISHED"}


class PROBE_OT_start(bpy.types.Operator):
    bl_idname = "image_probe.start"
    bl_label = "2. 画像生成 → 自動表示をテスト"
    operation: bpy.props.StringProperty(default="generate")

    def execute(self, context):
        global _probe, _thread, _last
        props = settings()
        if props.running or native_loopcut.active():
            return {"CANCELLED"}
        binary = Path(bpy.path.abspath(props.codex_binary))
        if not binary.is_file() or binary.suffix.lower() != ".exe":
            self.report({"ERROR"}, "先に環境確認を実行し、codex.exeを指定してください")
            return {"CANCELLED"}
        if not props.output_root:
            self.report({"ERROR"}, "結果保存先を指定してください")
            return {"CANCELLED"}
        if self.operation == "generate" and props.stage != "REFERENCE_IMAGE":
            self.report({"ERROR"}, "造形工程は接続確認のみです。参照画像生成へ切り替えてください")
            return {"CANCELLED"}
        model, effort = selected_model(props)
        references, prompt = [], props.prompt
        if self.operation == "generate" and props.use_references:
            if not props.target_neutral_dir:
                self.report({"ERROR"}, "対象キャラクターのNeutralフォルダを指定してください")
                return {"CANCELLED"}
            try:
                references, prompt = core.reference_request(bpy.path.abspath(props.reference_root),
                    bpy.path.abspath(props.target_neutral_dir), props.pose_id, props.angle, props.note)
            except Exception as exc:
                self.report({"ERROR"}, str(exc))
                return {"CANCELLED"}
        if _previews and "generated" in _previews:
            del _previews["generated"]
        _probe = core.Probe(binary, bpy.path.abspath(props.output_root), model, prompt,
            effort=effort, mode=self.operation, references=references,
            context={"selection_mode": props.model_mode, "stage": props.stage,
                     "pose_id": props.pose_id if references else None, "angle": props.angle if references else None})
        _last = {"status": "connecting"}
        props.running = True
        props.status = "connecting"
        props.report_path = str(_probe.folder / "report.json")
        _thread = threading.Thread(target=_probe.run, name="image-probe", daemon=True)
        _thread.start()
        if not bpy.app.timers.is_registered(poll):
            bpy.app.timers.register(poll, first_interval=0.2)
        return {"FINISHED"}


class PROBE_OT_regenerate(bpy.types.Operator):
    bl_idname = "image_probe.regenerate"
    bl_label = "この1枚だけ修正して再生成"

    def execute(self, context):
        global _probe, _thread, _last
        props = settings()
        if props.running or native_loopcut.active():
            return {"CANCELLED"}
        try:
            if props.stage != "REFERENCE_IMAGE":
                raise ValueError("参照画像生成の工程を選んでください")
            binary = Path(bpy.path.abspath(props.codex_binary))
            if not binary.is_file() or binary.suffix.lower() != ".exe" or not props.output_root:
                raise ValueError("先に環境確認を実行してください")
            if not props.regeneration_source_report:
                raise ValueError("先に修正したい保存画像を表示してください")
            refs, prompt, lineage, parent_context = core.regeneration_request(
                bpy.path.abspath(props.regeneration_source_report), props.feedback)
            if parent_context.get("pose_id") != props.pose_id or parent_context.get("angle") != props.angle:
                raise ValueError("再生成元と選択中の表情・アングルが一致しません。対象画像を表示し直してください")
            model, effort = selected_model(props)
            output = Path(bpy.path.abspath(props.output_root)) / "regenerations"
            _probe = core.Probe(binary, output, model, prompt, effort=effort,
                references=refs, regeneration=lineage,
                context={**parent_context, "selection_mode": props.model_mode, "stage": "REFERENCE_IMAGE"})
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        _last = {"status": "connecting"}
        props.running = True
        props.status = "connecting"
        props.report_path = str(_probe.folder / "report.json")
        _thread = threading.Thread(target=_probe.run, name="image-probe-regenerate", daemon=True)
        _thread.start()
        if not bpy.app.timers.is_registered(poll):
            bpy.app.timers.register(poll, first_interval=0.2)
        return {"FINISHED"}


class PROBE_OT_stop(bpy.types.Operator):
    bl_idname = "image_probe.stop"
    bl_label = "テストを停止"

    def execute(self, context):
        if _probe:
            _probe.stop()
        return {"FINISHED"}


class PROBE_OT_open_report(bpy.types.Operator):
    bl_idname = "image_probe.open_report"
    bl_label = "結果フォルダを開く"

    def execute(self, context):
        report = settings().report_path
        if report and Path(report).parent.is_dir():
            bpy.ops.wm.path_open(filepath=str(Path(report).parent))
        return {"FINISHED"}


class PROBE_OT_load_latest(bpy.types.Operator):
    bl_idname = "image_probe.load_latest"
    bl_label = "保存済みの最新画像を表示（生成しません）"
    only_selected_angle: bpy.props.BoolProperty(default=False)

    def execute(self, context):
        global _last
        props = settings()
        if props.running or not props.output_root:
            self.report({"ERROR"}, "環境確認を実行し、テスト終了後に表示してください")
            return {"CANCELLED"}
        root = Path(bpy.path.abspath(props.output_root)).resolve()
        try:
            for report_path, report in core.saved_image_reports(root):
                if self.only_selected_angle:
                    ctx = report.get("context") or {}
                    if ctx.get("angle") != props.angle or ctx.get("pose_id") != props.pose_id:
                        continue
                image_path = Path(report["image_path"]).resolve()
                if image_path.parent != report_path.parent.resolve():
                    raise ValueError("保存先が実行結果フォルダと一致しません")
                digest = hashlib.sha256(image_path.read_bytes()).hexdigest()
                if digest != report.get("image_sha256"):
                    raise ValueError("保存画像のハッシュが一致しません")
                dimensions = show_image(image_path)
                report.update(status="passed" if not bpy.app.background else "loaded_headless",
                    blender_loaded=True, blender_displayed=not bpy.app.background, decoded_dimensions=dimensions,
                    display_check="Headless decode only; GUI display pending" if bpy.app.background else "Image Editor or sidebar preview assigned; user confirms appearance")
                # Viewing an old version must not rewrite its immutable generation record.
                core.write_json(report_path.parent / "last_display.json", {
                    "blender_displayed": not bpy.app.background, "decoded_dimensions": dimensions})
                props.report_path = str(report_path)
                props.regeneration_source_report = str(report_path)
                if report.get("regeneration"):
                    props.comparison_parent_report = report["regeneration"]["parent_report"]
                    props.comparison_new_report = str(report_path)
                props.status = report["status"]
                _last = report
                redraw()
                return {"FINISHED"}
            self.report({"WARNING"}, "生成済み画像がまだありません")
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
        return {"CANCELLED"}


class PROBE_OT_compare_revision(bpy.types.Operator):
    bl_idname = "image_probe.compare_revision"
    bl_label = "保存版を表示"
    previous: bpy.props.BoolProperty(default=False)

    def execute(self, context):
        global _last
        props = settings()
        if props.running or native_loopcut.active():
            return {"CANCELLED"}
        path = props.comparison_parent_report if self.previous else props.comparison_new_report
        try:
            if not path:
                raise ValueError("まだ再生成の比較対象がありません")
            report_path = Path(path).resolve(strict=True)
            report = json.loads(report_path.read_text(encoding="utf-8"))
            image_path = Path(report["image_path"]).resolve(strict=True)
            if image_path.parent != report_path.parent or hashlib.sha256(image_path.read_bytes()).hexdigest() != report["image_sha256"]:
                raise ValueError("保存画像のハッシュが一致しません")
            show_image(image_path)
            props.report_path = str(report_path)
            props.regeneration_source_report = str(report_path)
            props.status = "loaded_headless" if bpy.app.background else "passed"
            _last = report
            redraw()
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class PROBE_PT_panel(bpy.types.Panel):
    bl_label = "Facial Forge"
    bl_idname = "PROBE_PT_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Facial Forge"

    @classmethod
    def poll(cls, context):
        return not front_preview.belongs_to(context)

    def draw(self, context):
        layout = self.layout
        version = ".".join(map(str, bl_info["version"]))
        layout.label(text=f"Version {version}")
        layout.operator("image_probe.workspace", icon="WINDOW")
        layout.operator("image_probe.force_reload", icon="FILE_REFRESH")


BASE_CLASSES = (ProbeSettings, PROBE_OT_diagnose, PROBE_OT_force_reload, PROBE_OT_start, PROBE_OT_regenerate, PROBE_OT_stop,
           PROBE_OT_open_report, PROBE_OT_load_latest, PROBE_OT_compare_revision, PROBE_PT_panel)
CLASSES = (capture.CaptureObject, weights_ui.WeightAngle) + BASE_CLASSES + capture.CLASSES[1:] + symmetry_ui.CLASSES + model_handoff.CLASSES + weights_ui.CLASSES + native_loopcut.CLASSES + native_sculpt.CLASSES + usage_status.CLASSES + reference_view.CLASSES
capture.attach_properties(ProbeSettings)
symmetry_ui.attach_properties(ProbeSettings)
model_handoff.attach_properties(ProbeSettings)
weights_ui.attach_properties(ProbeSettings)
sculpt_ui.attach_properties(ProbeSettings)
native_loopcut.attach_properties(ProbeSettings)
native_sculpt.attach_properties(ProbeSettings)
usage_status.attach_properties(ProbeSettings)
reference_view.attach_properties(ProbeSettings)


@bpy.app.handlers.persistent
def restore_job_hint(*unused):
    scene = getattr(bpy.context, 'scene', None)
    p = getattr(bpy.context.window_manager, 'loopcut_image_probe', None)
    if scene is not None and p is not None and scene.get('facial_forge_last_job'):
        p.native_sculpt_job = scene['facial_forge_last_job']
    runtime = web_workspace._runtime
    if unused and runtime is not None:
        runtime.mesh_snapshot = None
        runtime.character_scene = None
    if runtime is not None and not runtime.store.read_only:
        job_retention.remove_archived_backup_scenes(runtime.store.root)
    job_retention.finish_external_symmetry_saves()
    return None


@bpy.app.handlers.persistent
def finish_saved_jobs(filepath):
    if not filepath or not bpy.data.filepath:
        return
    saved = Path(filepath).resolve()
    # A "Save Copy" operation leaves bpy.data.filepath pointing at the working file.
    if saved != Path(bpy.data.filepath).resolve() or saved.suffix.lower() != '.blend' or not saved.is_file():
        return
    job_retention.finish_external_symmetry_saves(saved)
    runtime = web_workspace._runtime
    folder = runtime.config.get('workFolder') if runtime else project_memory.load()
    if runtime is not None:
        runtime.saved_blend(saved)
    if not folder:
        return
    project = Path(folder).resolve()
    roots = set()
    try:
        roots.add(project_memory.output_root(project, project_memory.last_character(project)))
    except (OSError, ValueError):
        pass
    for scene in bpy.data.scenes:
        for prop in ('facial_forge_last_job', job_retention.BACKUP_OWNER):
            job = scene.get(prop)
            if not isinstance(job, str) or not job:
                continue
            for parent in Path(job).parents:
                if parent.name in ('native-sculpt', 'joint-skinning') and parent.parent.name == 'outputs':
                    root = parent.parent
                    name = 'default' if root.parent == project else root.parent.name
                    try:
                        if project_memory.output_root(project, name) == root:
                            roots.add(root)
                    except (OSError, ValueError):
                        pass
                    break
    if runtime:
        roots.discard(runtime.store.root)
    for root in roots:
        try:
            workspace = job_retention.read(root/'web-workspace/workspace.json')
        except FileNotFoundError:
            continue
        except (OSError, ValueError) as exc:
            print('Facial Forge: ジョブの整理を保留:', exc)
            continue
        changed = False
        for key, clean, label in job_retention.SAVE_CLEANUP:
            pending = workspace.get(key, [])
            for job in list(pending):
                try:
                    if clean(root, job, saved):
                        pending.remove(job)
                        changed = True
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    print('Facial Forge: '+label+'ジョブの整理を保留:', exc)
        if changed:
            try:
                core.write_json(root/'web-workspace/workspace.json', workspace)
            except OSError as exc:
                print('Facial Forge: ジョブの整理状態を保存できません:', exc)


def register():
    global _previews, core, capture, front_preview, symmetry_core, symmetry_ui, weights_core, weights_ui, model_handoff, sculpt_ui, native_loopcut, anatomy_contract, native_sculpt, usage_status, reference_view, CLASSES
    global web_state, tile_images, auto_recovery, shape_revisions, model_symmetry, codex_sculpt, history_transport, project_memory, desktop_integration, joint_skinning, symmetry_transfer, quality_review, blender_skills, pose_preview, spike_cleanup, job_retention, normal_finish, web_workspace
    if web_workspace.active():
        raise RuntimeError('Facial Forgeの処理完了後に再読み込みしてください')
    web_workspace.stop_server()
    if codex_sculpt.active():
        raise RuntimeError('CODEX造形完了後に再読み込みしてください')
    if native_loopcut.active():
        raise RuntimeError('Loopcut標準テスト完了後に再読み込みしてください')
    if sculpt_ui._process and sculpt_ui._process.poll() is None:
        raise RuntimeError('造形テストの実行中は再読み込みできません。停止・完了後に実行してください')
    if _thread and _thread.is_alive():
        raise RuntimeError("Facial Forgeの処理が終了してから再読み込みしてください")
    # Blender reloads the package when it changes, but retains imported submodules.
    # Run this even when only disable/enable is used and package mtime is unchanged.
    importlib.invalidate_caches()
    core = importlib.reload(core)
    # Rebuild scene-capture RNA classes too; disable/enable retains submodules.
    capture = importlib.reload(capture)
    capture.attach_properties(ProbeSettings)
    front_preview = importlib.reload(front_preview)
    front_preview.attach_properties(ProbeSettings)
    symmetry_core = importlib.reload(symmetry_core)
    symmetry_ui = importlib.reload(symmetry_ui)
    symmetry_ui.attach_properties(ProbeSettings)
    weights_core = importlib.reload(weights_core)
    weights_ui = importlib.reload(weights_ui)
    weights_ui.attach_properties(ProbeSettings)
    model_handoff = importlib.reload(model_handoff)
    model_handoff.attach_properties(ProbeSettings)
    anatomy_contract = importlib.reload(anatomy_contract)
    usage_status = importlib.reload(usage_status)
    usage_status.attach_properties(ProbeSettings)
    reference_view = importlib.reload(reference_view)
    reference_view.attach_properties(ProbeSettings)
    native_loopcut = importlib.reload(native_loopcut)
    native_loopcut.attach_properties(ProbeSettings)
    native_sculpt = importlib.reload(native_sculpt)
    native_sculpt.attach_properties(ProbeSettings)
    sculpt_ui = importlib.reload(sculpt_ui)
    sculpt_ui.attach_properties(ProbeSettings)
    web_state = importlib.reload(web_state)
    tile_images = importlib.reload(tile_images)
    auto_recovery = importlib.reload(auto_recovery)
    shape_revisions = importlib.reload(shape_revisions)
    model_symmetry = importlib.reload(model_symmetry)
    codex_sculpt = importlib.reload(codex_sculpt)
    importlib.reload(codex_sculpt.modeling_tools)
    history_transport = importlib.reload(history_transport)
    project_memory = importlib.reload(project_memory)
    desktop_integration = importlib.reload(desktop_integration)
    joint_skinning = importlib.reload(joint_skinning)
    symmetry_transfer = importlib.reload(symmetry_transfer)
    quality_review = importlib.reload(quality_review)
    blender_skills = importlib.reload(blender_skills)
    pose_preview = importlib.reload(pose_preview)
    spike_cleanup = importlib.reload(spike_cleanup)
    normal_finish = importlib.reload(normal_finish)
    job_retention = importlib.reload(job_retention)
    web_workspace = importlib.reload(web_workspace)
    CLASSES = (capture.CaptureObject, weights_ui.WeightAngle) + BASE_CLASSES + capture.CLASSES[1:] + front_preview.CLASSES + symmetry_ui.CLASSES + model_handoff.CLASSES + weights_ui.CLASSES + native_loopcut.CLASSES + native_sculpt.CLASSES + usage_status.CLASSES + reference_view.CLASSES + web_workspace.CLASSES
    required = ("choose_model", "regeneration_request", "saved_image_reports")
    if any(not hasattr(core, name) for name in required):
        raise RuntimeError("Facial Forge内部モジュールが不一致です。強制更新スクリプトを実行してください")
    registered = []
    try:
        for cls in CLASSES:
            bpy.utils.register_class(cls)
            registered.append(cls)
        bpy.types.WindowManager.loopcut_image_probe = bpy.props.PointerProperty(type=ProbeSettings)
        bpy.context.window_manager.loopcut_image_probe.sculpt_running = False
        bpy.app.handlers.load_post.append(restore_job_hint)
        bpy.app.handlers.load_pre.append(front_preview.before_save_or_load)
        bpy.app.handlers.save_pre.append(front_preview.before_save_or_load)
        bpy.app.handlers.save_post.append(finish_saved_jobs)
        bpy.app.timers.register(restore_job_hint,first_interval=.1)
        _previews = bpy.utils.previews.new()
        # Stored prompts and resumed conversations can still import the old package.
        for name, module in tuple(sys.modules.items()):
            if name == __name__ or name.startswith(__name__ + "."):
                sys.modules.setdefault("loopcut_image_probe" + name[len(__name__):], module)
    except Exception:
        if hasattr(bpy.types.WindowManager, "loopcut_image_probe"):
            del bpy.types.WindowManager.loopcut_image_probe
        for cls in reversed(registered):
            bpy.utils.unregister_class(cls)
        raise


def unregister():
    global _previews
    if codex_sculpt.active():
        raise RuntimeError('CODEX造形完了後にアドオンを無効にしてください')
    web_workspace.stop_server()
    front_preview.close()
    if native_loopcut.active():
        raise RuntimeError('Loopcut標準テスト完了後に再読み込みしてください')
    if restore_job_hint in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(restore_job_hint)
    if finish_saved_jobs in bpy.app.handlers.save_post:
        bpy.app.handlers.save_post.remove(finish_saved_jobs)
    for handlers in (bpy.app.handlers.load_pre, bpy.app.handlers.save_pre):
        if front_preview.before_save_or_load in handlers:
            handlers.remove(front_preview.before_save_or_load)
    if bpy.app.timers.is_registered(restore_job_hint):
        bpy.app.timers.unregister(restore_job_hint)
    if sculpt_ui._process and sculpt_ui._process.poll() is None:
        raise RuntimeError('造形テスト実行中です。停止・完了後にアドオンを無効にしてください')
    if bpy.app.timers.is_registered(sculpt_ui.poll_sculpt):
        bpy.app.timers.unregister(sculpt_ui.poll_sculpt)
    if sculpt_ui._log:
        sculpt_ui._log.close()
        sculpt_ui._log = None
    if bpy.app.timers.is_registered(usage_status.poll):
        bpy.app.timers.unregister(usage_status.poll)
    if _probe:
        _probe.stop()
    if bpy.app.timers.is_registered(poll):
        bpy.app.timers.unregister(poll)
    if _previews is not None:
        bpy.utils.previews.remove(_previews)
        _previews = None
    if hasattr(bpy.types.WindowManager, "loopcut_image_probe"):
        del bpy.types.WindowManager.loopcut_image_probe
    for cls in reversed(CLASSES):
        if getattr(cls, "is_registered", False):
            bpy.utils.unregister_class(cls)
    for name, module in tuple(sys.modules.items()):
        if name == __name__ or name.startswith(__name__ + "."):
            legacy = "loopcut_image_probe" + name[len(__name__):]
            if sys.modules.get(legacy) is module:
                del sys.modules[legacy]
