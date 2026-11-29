"""Local, non-AI capture probe. Source objects/render settings are read only."""
import hashlib
import json
import math
import struct
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import bpy
from mathutils import Vector

ANGLES = {"front": 0, "left_45": 45, "right_45": -45,
          "left_90": 90, "right_90": -90}
FORWARDS = {"NEG_Y": (0, -1, 0), "POS_Y": (0, 1, 0),
            "NEG_X": (-1, 0, 0), "POS_X": (1, 0, 0)}
LIGHTING_ITEMS = [('FLAT', 'フラットライト', ''), ('SCENE', 'シーンライト', ''),
                  ('STUDIO', 'スタジオライト', 'テクスチャ表示をオフにするとグレーのクレイ表示')]
LIGHTING_LABELS = {mode: label for mode, label, _ in LIGHTING_ITEMS}
SHADING_ATTRIBUTES = ('light', 'color_type', 'studio_light', 'single_color', 'use_world_space_lighting',
                      'show_shadows', 'show_cavity', 'show_specular_highlight', 'background_type')


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def digest_mesh(mesh):
    h = hashlib.sha256()
    h.update(struct.pack('<II', len(mesh.vertices), len(mesh.polygons)))
    for v in mesh.vertices:
        h.update(struct.pack('<3f', *v.co))
    for p in mesh.polygons:
        h.update(struct.pack('<I', len(p.vertices)))
        for index in p.vertices:
            h.update(struct.pack('<I', index))
    return h.hexdigest()


def targets(context, props):
    objects = []
    for row in props.capture_objects:
        if not row.include:
            continue
        obj = context.scene.objects.get(row.name)
        if obj is None or obj.type != 'MESH':
            raise ValueError("対象メッシュが見つかりません。一覧を再読み込みしてください: " + row.name)
        if obj.mode != 'OBJECT':
            raise ValueError("撮影対象をオブジェクトモードにしてください: " + obj.name)
        objects.append(obj)
    if not objects:
        raise ValueError("撮影対象のチェックを1つ以上ONにしてください（目・歯なども選択）")
    return objects


def source_record(context, objects):
    depsgraph = context.evaluated_depsgraph_get()
    records = []
    for obj in objects:
        evaluated = obj.evaluated_get(depsgraph)
        mesh = evaluated.to_mesh()
        try:
            records.append({"name": obj.name, "data": obj.data.name,
                "matrix_world": [list(row) for row in evaluated.matrix_world],
                "basis_geometry_sha256": digest_mesh(obj.data),
                "evaluated_geometry_sha256": digest_mesh(mesh),
                "shape_keys": {key.name: key.value for key in obj.data.shape_keys.key_blocks}
                    if obj.data.shape_keys else {},
                "reference_key": obj.data.shape_keys.reference_key.name if obj.data.shape_keys else None,
                "modifiers": [{"name": m.name, "type": m.type, "show_viewport": m.show_viewport,
                               "show_render": m.show_render} for m in obj.modifiers]})
        finally:
            evaluated.to_mesh_clear()
    return {"binary": bpy.app.binary_path, "version": bpy.app.version_string,
            "blend_file": bpy.data.filepath, "scene": context.scene.name,
            "frame": context.scene.frame_current, "objects": records}


def plan(context, props, objects):
    depsgraph = context.evaluated_depsgraph_get()
    world_corners = [evaluated.matrix_world @ Vector(p)
                     for obj in objects for evaluated in [obj.evaluated_get(depsgraph)]
                     for p in evaluated.bound_box]
    low = Vector(tuple(min(p[i] for p in world_corners) for i in range(3)))
    high = Vector(tuple(max(p[i] for p in world_corners) for i in range(3)))
    framing = {"primary": None, "framing_mode": "selected_meshes_union",
            "bounds_objects": sorted(o.name for o in objects), "bounds_min": list(low), "bounds_max": list(high),
            "forward_axis": props.capture_forward, "resolution": props.capture_resolution,
            "angle_convention": "Subject anatomical left/right. Camera orbits toward subject left for left views."}
    framing = with_appearance(framing, context.scene, props.capture_textures, props.capture_lighting)
    return adjust_framing(framing, props.capture_scale, props.capture_offset_x, props.capture_offset_z)


def with_appearance(framing, scene, textures, lighting):
    label = 'Textures' if textures else 'Material colors'
    return dict(framing, appearance=label+' / '+lighting,
                appearance_settings=appearance_settings(scene, textures, lighting))


def adjust_framing(framing, scale, offset_x, offset_z):
    low, high = Vector(framing['bounds_min']), Vector(framing['bounds_max'])
    corners = [Vector((x,y,z)) for x in (low.x,high.x) for y in (low.y,high.y) for z in (low.z,high.z)]
    f = Vector(FORWARDS[framing['forward_axis']])
    up = Vector((0, 0, 1))
    left = up.cross(f)  # Subject's left, appearing on the right in the front image.
    center = (low + high) * .5
    spans = []
    for degrees in ANGLES.values():
        theta = math.radians(degrees)
        direction = f * math.cos(theta) + left * math.sin(theta)
        horizontal = up.cross(direction)
        for axis in (horizontal, up):
            coordinates = [(p - center).dot(axis) for p in corners]
            spans.append(max(coordinates) - min(coordinates))
    size = max(spans) * 1.15 * scale
    if size <= 1e-8:
        raise ValueError("撮影対象全体の大きさが0です")
    center += left * (offset_x * size) + up * (offset_z * size)
    radius = max((p - center).length for p in corners)
    distance = max(radius * 4, size * 3)
    return dict(framing, subject_left_world=list(left), center=list(center), ortho_scale=size,
                distance=distance, scale_multiplier=scale, offset_x=offset_x, offset_z=offset_z)


def appearance_settings(scene,textures,lighting):
    scene_light=lighting=='SCENE'
    look = dict(type='MATERIAL' if scene_light else 'SOLID',color_type='TEXTURE' if textures else 'MATERIAL',
        light='FLAT',show_shadows=False,show_cavity=False,show_specular_highlight=False,background_type='WORLD',
        use_scene_lights=scene_light,use_scene_world=scene_light,textures=bool(textures),lighting=lighting,
        render_engine='BLENDER_EEVEE' if scene_light else 'BLENDER_WORKBENCH',
        view_transform=scene.view_settings.view_transform if scene_light else 'Standard',
        view_look=scene.view_settings.look if scene_light else 'None',
        exposure=scene.view_settings.exposure if scene_light else 0.0,gamma=scene.view_settings.gamma if scene_light else 1.0,
        world_color=list(scene.world.color) if scene_light and scene.world else [.18,.18,.18],
        source_world=scene.world.name if scene_light and scene.world else None,
        scene_lights=[o.name for o in scene.objects if o.type=='LIGHT' and not o.hide_render] if scene_light else [])
    if lighting == 'STUDIO':
        look.update(light='STUDIO', studio_light='paint.sl', use_world_space_lighting=False)
        if not textures:
            look.update(color_type='SINGLE', single_color=[.55, .55, .55])
    return look


def apply_shading(shading, look):
    for name in SHADING_ATTRIBUTES:
        if name in look:
            setattr(shading, name, look[name])


def plain_material(original=None):
    material=bpy.data.materials.new('FF_Capture_MaterialColor')
    material.diffuse_color=original.diffuse_color[:] if original else (.8,.8,.8,1)
    material.use_nodes=True
    shader=next(n for n in material.node_tree.nodes if n.type=='BSDF_PRINCIPLED')
    shader.inputs['Base Color'].default_value=material.diffuse_color
    shader.inputs['Roughness'].default_value=original.roughness if original else .5
    return material


def texture_material(original):
    material=original.copy()
    if material.use_nodes:
        images=[node for node in material.node_tree.nodes if node.type=='TEX_IMAGE' and node.image]
        direct=[link.from_node for node in material.node_tree.nodes if node.type=='BSDF_PRINCIPLED' for link in node.inputs['Base Color'].links if link.from_node in images]
        if images:material.node_tree.nodes.active=direct[0] if direct else images[0]
    return material


def signature(source, framing):
    return hashlib.sha256(json.dumps({"source": source, "framing": framing}, sort_keys=True).encode()).hexdigest()


class CaptureAppearance:
    def __init__(self, scene, meshes):
        self.scene = scene
        self.slots = [(mesh, tuple(mesh.materials)) for mesh in meshes]
        self.materials = []
        self.lights = []
        self.world = None

    def clear(self):
        for mesh, slots in self.slots:
            while len(mesh.materials) > len(slots):
                mesh.materials.pop(index=len(mesh.materials)-1)
            for index, material in enumerate(slots):
                mesh.materials[index] = material
        for material in self.materials:
            bpy.data.materials.remove(material)
        self.materials.clear()
        for light, data in self.lights:
            bpy.data.objects.remove(light, do_unlink=True)
            bpy.data.lights.remove(data)
        self.lights.clear()
        if self.world is not None:
            self.scene.world = None
            bpy.data.worlds.remove(self.world)
            self.world = None

    def apply(self, context, look):
        self.clear()
        temporary = self.scene
        source = context.scene
        lit = look.get('lighting') == 'SCENE'
        textures = look.get('textures')
        for mesh, slots in self.slots:
            if lit and not textures:
                for index, material in enumerate(slots or (None,)):
                    clone = plain_material(material)
                    self.materials.append(clone)
                    if slots:
                        mesh.materials[index] = clone
                    else:
                        mesh.materials.append(clone)
            elif not lit and textures:
                for index, material in enumerate(slots):
                    if material:
                        clone = texture_material(material)
                        self.materials.append(clone)
                        mesh.materials[index] = clone
        temporary.render.engine = 'BLENDER_EEVEE' if lit else 'BLENDER_WORKBENCH'
        if lit:
            depsgraph = context.evaluated_depsgraph_get()
            for original in source.objects:
                if original.type != 'LIGHT' or original.hide_render:
                    continue
                data = original.data.copy()
                light = bpy.data.objects.new('FF_'+original.name, data)
                self.lights.append((light, data))
                temporary.collection.objects.link(light)
                light.matrix_world = original.evaluated_get(depsgraph).matrix_world.copy()
        temporary.view_settings.view_transform = look.get('view_transform', 'Standard')
        if look.get('view_look'):
            temporary.view_settings.look = look['view_look']
        temporary.view_settings.exposure = look.get('exposure', 0)
        temporary.view_settings.gamma = look.get('gamma', 1)
        settings = dict(light='STUDIO', color_type='MATERIAL', show_shadows=True, show_cavity=False,
                        show_specular_highlight=True, background_type='WORLD')
        settings.update(look)
        apply_shading(temporary.display.shading, settings)
        self.world = source.world.copy() if lit and source.world else bpy.data.worlds.new('FF_Capture_World')
        temporary.world = self.world
        if not lit:
            self.world.color = (0.18, 0.18, 0.18)


@contextmanager
def capture_scene(context, objects, framing, name='FF_Capture_Temporary'):
    """Freeze evaluated viewport geometry and own the disposable scene and its data."""
    depsgraph = context.evaluated_depsgraph_get()
    temporary = bpy.data.scenes.new(name)
    created_objects, created_meshes, camera_data = [], [], None
    appearance = None
    try:
        for original in objects:
            evaluated = original.evaluated_get(depsgraph)
            mesh = bpy.data.meshes.new_from_object(evaluated, preserve_all_data_layers=True,depsgraph=depsgraph)
            created_meshes.append(mesh)
            for i,slot in enumerate(evaluated.material_slots):
                if i<len(mesh.materials):mesh.materials[i]=slot.material
                elif slot.material:mesh.materials.append(slot.material)
            obj = bpy.data.objects.new("FF_" + original.name, mesh)
            created_objects.append(obj)
            obj.matrix_world = evaluated.matrix_world.copy()
            obj.color = original.color[:]
            temporary.collection.objects.link(obj)
        camera_data = bpy.data.cameras.new("FF_Capture_Camera")
        camera = bpy.data.objects.new("FF_Capture_Camera", camera_data)
        created_objects.append(camera)
        temporary.collection.objects.link(camera)
        temporary.camera = camera
        camera_data.type = 'ORTHO'
        camera_data.passepartout_alpha = 1
        temporary.render.resolution_x = temporary.render.resolution_y = framing['resolution']
        temporary.render.resolution_percentage = 100
        temporary.render.image_settings.file_format = 'PNG'
        temporary.render.film_transparent = False
        appearance = CaptureAppearance(temporary, created_meshes)
        appearance.apply(context, framing.get('appearance_settings') or {})
        yield temporary, camera, appearance
    finally:
        if appearance is not None:
            appearance.clear()
        bpy.data.scenes.remove(temporary)
        for obj in created_objects:
            bpy.data.objects.remove(obj, do_unlink=True)
        for mesh in created_meshes:
            if mesh.users == 0:
                bpy.data.meshes.remove(mesh)
        if camera_data is not None and camera_data.users == 0:
            bpy.data.cameras.remove(camera_data)


def place_camera(camera, framing, angle):
    forward = Vector(FORWARDS[framing['forward_axis']])
    left = Vector(framing['subject_left_world'])
    theta = math.radians(ANGLES[angle])
    direction = forward * math.cos(theta) + left * math.sin(theta)
    camera.location = Vector(framing['center']) + direction * framing['distance']
    camera.rotation_euler = (-direction).to_track_quat('-Z', 'Y').to_euler()
    camera.data.ortho_scale = framing['ortho_scale']
    camera.data.clip_start = max(framing['distance'] * 0.00001, 0.000001)
    camera.data.clip_end = framing['distance'] * 10


def render(context, objects, framing, folder, angles):
    source_scene = context.scene
    camera_records = {}
    with capture_scene(context, objects, framing) as (temporary, camera, _appearance):
        for angle in angles:
            place_camera(camera, framing, angle)
            temporary.view_layers[0].update()
            camera_records[angle] = {"matrix_world": [list(r) for r in camera.matrix_world],
                                     "yaw_degrees": ANGLES[angle]}
            temporary.render.filepath = str(folder / (angle + '.png'))
            bpy.ops.render.render(write_still=True, scene=temporary.name)
    assert context.scene == source_scene, 'Source scene unexpectedly changed'
    return camera_records


class CaptureObject(bpy.types.PropertyGroup):
    include: bpy.props.BoolProperty(name="撮影に含める")


class FF_OT_scene_refresh(bpy.types.Operator):
    bl_idname = 'image_probe.scene_refresh'
    bl_label = 'シーンのメッシュ一覧を読み込み／再読み込み'

    def execute(self, context):
        p = context.window_manager.loopcut_image_probe
        previous = {row.name: row.include for row in p.capture_objects}
        p.capture_objects.clear()
        for obj in sorted(context.scene.objects, key=lambda x: x.name):
            if obj.type != 'MESH':
                continue
            row = p.capture_objects.add()
            row.name = obj.name
            row.include = previous.get(obj.name, obj.select_get())
        if not p.capture_primary and context.active_object and context.active_object.type == 'MESH':
            p.capture_primary = context.active_object.name
        p.capture_status = f'このBlender内にメッシュ {len(p.capture_objects)} 個。撮影対象を確認してください'
        return {'FINISHED'}


class FF_OT_capture(bpy.types.Operator):
    bl_idname = 'image_probe.capture'
    bl_label = '確認した構図で5方向を撮影'
    all_angles: bpy.props.BoolProperty(default=True, options={'HIDDEN'})
    display_in_blender: bpy.props.BoolProperty(default=True, options={'HIDDEN'})

    def execute(self, context):
        from . import project_memory, show_image
        p = context.window_manager.loopcut_image_probe
        folder = None
        try:
            from . import native_loopcut
            if p.running or native_loopcut.active():
                raise ValueError('画像生成・造形の完了後に撮影してください')
            if not self.all_angles:
                from . import web_workspace
                if web_workspace._runtime is None:
                    raise ValueError('Facial Forgeを開いて正面プレビューを開始してください')
                web_workspace._runtime.open_capture_preview(context)
                return {'FINISHED'}
            objects = targets(context, p)
            source = source_record(context, objects)
            nonzero_keys = [item['name'] + '/' + key for item in source['objects']
                            for key, value in item['shape_keys'].items()
                            if key != item['reference_key'] and abs(value) > 1e-6]
            if not p.capture_preview_framing:
                raise ValueError('正面プレビューで「この構図を使う」を押してください')
            framing = json.loads(p.capture_preview_framing)
            if framing:
                framing['resolution'] = p.capture_resolution
                framing = with_appearance(framing, context.scene, p.capture_textures, p.capture_lighting)
            else:
                # Older confirmations only stored a hash and the relative camera settings.
                framing = plan(context, p, objects)
            fingerprint = signature(source, framing)
            root = Path(bpy.path.abspath(p.output_root)).resolve() if p.output_root else (project_memory.default_workspace() / 'outputs')
            stamp = datetime.now(timezone.utc).strftime('%Y-%m-%d_%H-%M-%S_UTC_') + uuid4().hex[:8]
            folder = root / 'captures' / ('Neutral_' + stamp)
            folder.mkdir(parents=True)
            record = {"status": "rendering", "source": source, "framing": framing, "signature": fingerprint,
                      "ai_generation": False, "neutral_pose_verified": False,
                      "nonzero_shape_keys": nonzero_keys,
                      "note": "Current evaluated viewport shape is captured as-is. User must confirm neutral pose.",
                      "scope": 'five_angles'}
            write_json(folder / 'capture.json', record)
            cameras = render(context, objects, framing, folder, ANGLES)
            if source_record(context, objects) != source:
                raise RuntimeError('撮影中に元のモデル状態が変化しました。結果を確認してください')
            images = {angle: {"path": str(folder / (angle + '.png')),
                       "sha256": hashlib.sha256((folder / (angle + '.png')).read_bytes()).hexdigest()}
                      for angle in cameras}
            record.update(status='passed', cameras=cameras, images=images, source_unchanged=True)
            write_json(folder / 'capture.json', record)
            write_json(folder / 'pose.json', dict(schema_version=1,pose_id='Neutral',
                angle_order=list(ANGLES),images={a:dict(file=a+'.png',sha256=images[a]['sha256']) for a in ANGLES},
                capture_report='capture.json'))
            p.capture_last_report = str(folder / 'capture.json')
            p.capture_status = '5方向を保存済み。各アングルの向き・範囲をご確認ください'
            if nonzero_keys:
                p.capture_status += '【注意：値が0ではないシェイプキーあり】'
            if self.display_in_blender:
                show_image(folder / 'front.png')
            self.report({'INFO'}, p.capture_status)
            return {'FINISHED'}
        except Exception as exc:
            p.capture_status = '撮影エラー: ' + str(exc)
            if folder:
                write_json(folder / 'error.json', {'error': str(exc)})
            self.report({'ERROR'}, p.capture_status)
            return {'CANCELLED'}


class FF_OT_capture_view(bpy.types.Operator):
    bl_idname = 'image_probe.capture_view'
    bl_label = '保存した撮影画像を表示'

    def execute(self, context):
        from . import show_image
        p = context.window_manager.loopcut_image_probe
        try:
            data = json.loads(Path(p.capture_last_report).read_text(encoding='utf-8'))
            image = data['images'][p.capture_view_angle]
            path = Path(image['path'])
            if hashlib.sha256(path.read_bytes()).hexdigest() != image['sha256']:
                raise ValueError('保存画像のハッシュが一致しません')
            show_image(path)
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


class FF_OT_capture_use(bpy.types.Operator):
    bl_idname = 'image_probe.capture_use'
    bl_label = 'この5方向を生成用Neutralに指定'

    def execute(self, context):
        p = context.window_manager.loopcut_image_probe
        try:
            path = Path(p.capture_last_report)
            data = json.loads(path.read_text(encoding='utf-8'))
            if data['status'] != 'passed' or set(data['images']) != set(ANGLES):
                raise ValueError('5方向の撮影が完了していません')
            for item in data['images'].values():
                if hashlib.sha256(Path(item['path']).read_bytes()).hexdigest() != item['sha256']:
                    raise ValueError('画像が変更されています。再撮影してください')
            p.target_neutral_dir = str(path.parent)
            self.report({'INFO'}, '生成用Neutralフォルダを切り替えました。既存画像は保持しています')
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}


CLASSES = (CaptureObject, FF_OT_scene_refresh, FF_OT_capture, FF_OT_capture_view, FF_OT_capture_use)


def attach_properties(cls):
    # Registered CaptureObject must precede registration of the parent property group.
    cls.__annotations__.update({
        'capture_objects': bpy.props.CollectionProperty(type=CaptureObject),
        'capture_primary': bpy.props.StringProperty(name='範囲の基準メッシュ'),
        'capture_forward': bpy.props.EnumProperty(name='顔が向いている軸（ワールド）',
            items=[(name, label, '') for name, label in [('NEG_Y', '-Y'), ('POS_Y', '+Y'), ('NEG_X', '-X'), ('POS_X', '+X')]], default='NEG_Y'),
        'capture_scale': bpy.props.FloatProperty(name='撮影範囲（大きいほど引き）', default=1, min=0.1, max=10),
        'capture_offset_x': bpy.props.FloatProperty(name='中心を顔の左へ（画面比）', default=0, min=-2, max=2),
        'capture_offset_z': bpy.props.FloatProperty(name='中心を上へ（画面比）', default=0, min=-2, max=2),
        'capture_resolution': bpy.props.IntProperty(name='解像度（正方形）', default=1024, min=128, max=4096),
        'capture_textures':bpy.props.BoolProperty(name='テクスチャ表示',default=True),
        'capture_lighting':bpy.props.EnumProperty(name='ライティング',items=LIGHTING_ITEMS,default='FLAT'),
        'capture_preview_framing': bpy.props.StringProperty(options={'SKIP_SAVE'}),
        'capture_last_report': bpy.props.StringProperty(subtype='FILE_PATH'),
        'capture_status': bpy.props.StringProperty(),
        'capture_view_angle': bpy.props.EnumProperty(name='撮影画像', items=[(a, a, '被写体基準') for a in ANGLES]),
    })
