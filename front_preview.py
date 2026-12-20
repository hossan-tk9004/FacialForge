"""Native front camera preview for Neutral capture."""
import sys

import bpy

from . import capture
if sys.platform == 'win32':
    from . import preview_window_win32
else:
    preview_window_win32 = None


_active = None
# Pending native closes also survive a disable/enable reload before the timer runs.
if '_closing' not in globals():
    _closing = {}
_fields = ('preview_scale', 'preview_offset_x', 'preview_offset_z')


def windows():
    return {window.as_pointer(): window for wm in bpy.data.window_managers for window in wm.windows}


class Preview:
    def __init__(self, context, props, runtime):
        self.runtime = runtime
        self.owner = context.window.as_pointer()
        self.source_scene = context.scene
        self.window = None
        self.workspace = None
        self.area = None
        self.panel_initialized = False
        self.error = ''
        self.appearance_valid = True
        objects = capture.targets(context, props)
        self.base = capture.plan(context, props, objects)
        for field, key in zip(_fields, ('scale_multiplier', 'offset_x', 'offset_z')):
            setattr(props, field, self.base[key])
        props.preview_textures = props.capture_textures
        props.preview_lighting = props.capture_lighting
        self.resources = capture.capture_scene(context, objects, self.base, 'FF_Neutral_Preview_Temporary')
        self.scene, self.camera, self.appearance = self.resources.__enter__()

    def framing(self, props):
        return capture.adjust_framing(self.base, *(getattr(props, field) for field in _fields))

    def update(self, props):
        framing = self.framing(props)
        capture.place_camera(self.camera, framing, 'front')
        if self.area:
            space = self.area.spaces.active
            space.clip_start = self.camera.data.clip_start
            space.clip_end = self.camera.data.clip_end
            space.region_3d.view_perspective = 'CAMERA'
            self.area.tag_redraw()

    def show(self, props):
        before = windows()
        native_before = preview_window_win32.visible_windows() if preview_window_win32 else None
        owner = before[self.owner]
        follows_owner = any(window.parent == owner and not window.screen.is_temporary
                            for window in before.values() if window.screen)
        if not (owner.parent or owner.screen.show_fullscreen or owner.screen.is_temporary or follows_owner):
            # Give the new window disposable layouts without changing the working workspace.
            self.workspace = owner.workspace.copy()
            self.workspace.name = '.Facial Forge Neutral Preview'
            self.workspace.use_pin_scene = False
            screen = self.workspace.screens[0]
            with bpy.context.temp_override(window=owner, screen=screen):
                result = bpy.ops.wm.window_new_main()
        else:
            result = bpy.ops.wm.window_new_main()
        created = set(windows()) - set(before)
        if len(created) == 1:
            self.window = created.pop()
        if result != {'FINISHED'} or self.window is None:
            raise RuntimeError('Blenderのプレビューウィンドウを開けませんでした')
        window = windows()[self.window]
        if window.screen == owner.screen:
            raise RuntimeError('プレビュー専用の画面を作成できませんでした')
        if native_before:
            preview_window_win32.size_new_window(native_before)
        for obj in self.scene.objects:
            obj.hide_select = True
        window.scene = self.scene
        area = max(window.screen.areas, key=lambda item: item.width * item.height)
        area.type = 'VIEW_3D'
        # Focus Mode fills this window with one editor and hides the global bars.
        with bpy.context.temp_override(window=window, area=area):
            result = bpy.ops.screen.screen_full_area(use_hide_panels=True)
        if result != {'FINISHED'} or not window.screen.show_fullscreen or len(window.screen.areas) != 1:
            raise RuntimeError('正面プレビューを専用レイアウトに切り替えられませんでした')
        self.area = window.screen.areas[0]
        space = self.area.spaces.active
        space.use_local_camera = True
        space.camera = self.camera
        space.lock_camera = False
        space.overlay.show_overlays = False
        space.show_gizmo = False
        space.show_region_ui = True
        space.show_region_toolbar = False
        space.show_region_header = False
        space.show_region_tool_header = False
        space.region_3d.view_camera_offset = (0, 0)
        space.region_3d.view_camera_zoom = 0
        if self.workspace is not None:
            with bpy.context.temp_override(window=window, area=self.area):
                for name in [entry.name for entry in self.workspace.owner_ids if entry.name != __package__]:
                    bpy.ops.wm.owner_disable(owner_id=name)
                if __package__ not in {entry.name for entry in self.workspace.owner_ids}:
                    bpy.ops.wm.owner_enable(owner_id=__package__)
                self.workspace.use_filter_by_owner = True
        self.update_shading()
        self.update(props)

    def update_shading(self):
        space = self.area.spaces.active
        look = self.base['appearance_settings']
        if look['lighting'] == 'SCENE':
            space.shading.type = 'RENDERED'
        else:
            space.shading.type = 'SOLID'
            capture.apply_shading(space.shading, look)
        self.area.tag_redraw()

    def update_appearance(self, props):
        owner = windows().get(self.owner)
        self.appearance_valid = False
        if owner is None or owner.scene != self.source_scene:
            raise ValueError('元のシーンが変わりました。正面プレビューを開き直してください')
        updated = capture.with_appearance(self.base, self.source_scene, props.preview_textures, props.preview_lighting)
        with bpy.context.temp_override(window=owner):
            try:
                self.appearance.apply(bpy.context, updated['appearance_settings'])
            except (RuntimeError, ValueError, TypeError):
                self.appearance.apply(bpy.context, self.base['appearance_settings'])
                raise
        self.base = updated
        self.update_shading()
        self.appearance_valid = True
        self.error = ''


def select_panel(window, area):
    region = next((region for region in area.regions if region.type == 'UI'), None)
    if region is None or not hasattr(region, 'active_panel_category'):
        return False
    with bpy.context.temp_override(window=window, area=area, region=region):
        try:
            region.active_panel_category = 'Neutral Preview'
        except (AttributeError, RuntimeError, TypeError, ValueError):
            return False  # Blender populates the categories on the first redraw.
    region.tag_redraw()
    return True


def close_pending(exclude=None):
    for pointer, (screen, workspace) in tuple(_closing.items()):
        if pointer == exclude:
            continue
        current = windows()
        window = current.get(pointer)
        if len(current) > 1 and window is not None and window.screen and window.screen.as_pointer() == screen:
            with bpy.context.temp_override(window=window):
                bpy.ops.wm.window_close()
        _closing.pop(pointer, None)
        remove_workspace(workspace)


def watch():
    close_pending()
    current = windows()
    if _active is not None:
        window = current.get(_active.window)
        if window is None or _active.owner not in current or window.scene != _active.scene:
            close()
        elif _active.area not in list(window.screen.areas) or _active.area.type != 'VIEW_3D':
            close()
        elif not _active.panel_initialized:
            _active.panel_initialized = select_panel(window, _active.area)
    return .2 if _active is not None or _closing else None


def ensure_watch():
    if not bpy.app.timers.is_registered(watch):
        bpy.app.timers.register(watch, first_interval=.1)


def remove_workspace(workspace):
    if workspace is None or not any(item == workspace for item in bpy.data.workspaces):
        return
    if not any(window.workspace == workspace for window in windows().values()):
        bpy.data.batch_remove(ids=(workspace, *workspace.screens))


def open(context, props, runtime):
    global _active
    if bpy.app.background or context.window is None:
        raise ValueError('Blenderのウィンドウから正面プレビューを開いてください')
    if _active is not None:
        raise ValueError('すでに開いている正面プレビューで構図を調整してください')
    preview = Preview(context, props, runtime)
    _active = preview
    try:
        preview.show(props)
        ensure_watch()
    except Exception:
        close()
        raise


def close(runtime=None):
    global _active
    preview = _active
    if preview is None or (runtime is not None and runtime is not preview.runtime):
        return
    _active = None
    current = windows()
    window = current.get(preview.window)
    owner = current.get(preview.owner)
    # Detach while the scene is still valid, including when called from save_pre.
    for item in current.values():
        if item.scene == preview.scene:
            if item == window:
                for area in item.screen.areas:
                    for space in area.spaces:
                        if space.type == 'VIEW_3D' and space.camera == preview.camera:
                            space.camera = None
                            space.use_local_camera = False
                            space.region_3d.view_perspective = 'PERSP'
            item.scene = owner.scene if owner is not None else preview.source_scene
    preview.resources.__exit__(None, None, None)
    if owner is not None and window is not None and window.screen:
        _closing[preview.window] = (window.screen.as_pointer(), preview.workspace)
    else:
        remove_workspace(preview.workspace)
    if _closing:
        ensure_watch()


@bpy.app.handlers.persistent
def before_save_or_load(_filepath):
    close()
    window = bpy.context.window
    close_pending(exclude=window.as_pointer() if window else None)


def is_open(runtime):
    return _active is not None and _active.runtime is runtime


def belongs_to(context):
    return (_active is not None and context.window is not None
            and context.window.as_pointer() == _active.window and context.scene == _active.scene)


def change_framing(props, context):
    if belongs_to(context):
        _active.update(props)


def change_appearance(props, context):
    if belongs_to(context):
        try:
            _active.update_appearance(props)
        except (RuntimeError, ValueError, TypeError) as exc:
            _active.error = str(exc)
            _active.area.tag_redraw()


class FF_OT_use_preview_framing(bpy.types.Operator):
    bl_idname = 'image_probe.use_preview_framing'
    bl_label = 'この構図を使う'

    @classmethod
    def poll(cls, context):
        return belongs_to(context)

    def execute(self, context):
        preview = _active
        owner = windows().get(preview.owner)
        try:
            if not preview.appearance_valid:
                raise ValueError(preview.error)
            if owner is None or owner.scene != preview.source_scene:
                raise ValueError('元のシーンが変わりました。正面プレビューを開き直してください')
            framing = preview.framing(context.window_manager.loopcut_image_probe)
            with bpy.context.temp_override(window=owner):
                preview.runtime.confirm_capture_preview(bpy.context, framing)
        except (OSError, RuntimeError, ValueError) as exc:
            preview.error = str(exc)
            self.report({'ERROR'}, preview.error)
            return {'CANCELLED'}
        close()
        return {'FINISHED'}


class FF_OT_cancel_front_preview(bpy.types.Operator):
    bl_idname = 'image_probe.cancel_front_preview'
    bl_label = 'キャンセル'

    @classmethod
    def poll(cls, context):
        return belongs_to(context)

    def execute(self, context):
        close()
        return {'FINISHED'}


class FF_PT_front_preview(bpy.types.Panel):
    bl_label = 'Neutral 正面プレビュー'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Neutral Preview'
    bl_owner_id = __package__

    @classmethod
    def poll(cls, context):
        return belongs_to(context)

    def draw(self, context):
        p = context.window_manager.loopcut_image_probe
        for field in _fields:
            self.layout.prop(p, field, slider=True)
        self.layout.prop(p, 'preview_textures')
        self.layout.prop(p, 'preview_lighting')
        self.layout.operator(FF_OT_use_preview_framing.bl_idname)
        self.layout.operator(FF_OT_cancel_front_preview.bl_idname)
        if _active.error:
            self.layout.label(text=_active.error, icon='ERROR')


CLASSES = (FF_OT_use_preview_framing, FF_OT_cancel_front_preview, FF_PT_front_preview)


def attach_properties(cls):
    cls.__annotations__.update({
        'preview_scale': bpy.props.FloatProperty(name='撮影範囲', min=.1, max=10, soft_min=.2, soft_max=2.5,
            default=1, options={'SKIP_SAVE'}, update=change_framing),
        'preview_offset_x': bpy.props.FloatProperty(name='左右オフセット', min=-2, max=2, soft_min=-1, soft_max=1,
            options={'SKIP_SAVE'}, update=change_framing),
        'preview_offset_z': bpy.props.FloatProperty(name='上下オフセット', min=-2, max=2, soft_min=-1, soft_max=1,
            options={'SKIP_SAVE'}, update=change_framing),
        'preview_textures': bpy.props.BoolProperty(name='テクスチャ表示', default=True,
            options={'SKIP_SAVE'}, update=change_appearance),
        'preview_lighting': bpy.props.EnumProperty(name='ライティング', items=capture.LIGHTING_ITEMS,
            default='FLAT', options={'SKIP_SAVE'}, update=change_appearance),
    })
