"""Reference-aligned native viewport capture, with state restored in finally."""
from contextlib import contextmanager
import json
import math
from pathlib import Path
from uuid import uuid4

import bpy
from mathutils import Vector
from . import capture,core


def camera_pose(framing,angle):
    if angle not in capture.ANGLES:
        raise ValueError('参照アングルが不正です')
    theta = math.radians(capture.ANGLES[angle])
    forward = Vector(capture.FORWARDS[framing['forward_axis']])
    left = Vector(framing['subject_left_world'])
    direction = forward*math.cos(theta)+left*math.sin(theta)
    return Vector(framing['center'])+direction*framing['distance'],(-direction).to_track_quat('-Z','Y')


def look_settings(framing):
    saved = framing.get('appearance_settings')
    if saved:
        return dict(saved)
    # Legacy capture.render used a new scene's Workbench material diffuse colours.
    return {'type':'SOLID','color_type':'MATERIAL','light':'STUDIO','studio_light':'paint.sl','show_shadows':True,
            'show_cavity':False,'show_specular_highlight':True,'background_type':'WORLD',
            'view_transform':'Standard','exposure':0.0,'gamma':1.0,
            'world_color':[.18,.18,.18], 'provenance':'legacy Workbench defaults; textures were not displayed'}


@contextmanager
def aligned(context,manifest,angle='front',space=None,value=None):
    scene = context.scene
    if scene.name != manifest['source_scene']:
        raise ValueError('造形対象のシーンで参照表示を実行してください')
    framing = manifest['framing']
    previous_camera = scene.camera
    previous_world = scene.world
    render = scene.render
    render_attrs = ('resolution_x','resolution_y','resolution_percentage','pixel_aspect_x','pixel_aspect_y','engine')
    saved_render = {k:getattr(render,k) for k in render_attrs}
    view_attrs = ('view_transform','look','exposure','gamma')
    saved_view = {k:getattr(scene.view_settings,k) for k in view_attrs}
    hidden = {o.name:o.hide_get(view_layer=context.view_layer) for o in scene.objects}
    selected = {o.name:o.select_get() for o in scene.objects}
    active = context.view_layer.objects.active
    saved_space,saved_region,saved_shading = {},{},{}
    saved_key_values = {}
    saved_related = {}
    saved_materials=[];created_materials=[]
    camera_data = bpy.data.cameras.new('FF_ReferenceViewport')
    camera = bpy.data.objects.new('FF_ReferenceViewport',camera_data)
    world = bpy.data.worlds.new('FF_ReferenceViewportWorld')
    scene.collection.objects.link(camera)
    look = look_settings(framing)
    try:
        camera_data.type = 'ORTHO'
        camera_data.ortho_scale = framing['ortho_scale']
        camera_data.clip_start = max(framing['distance']*.00001,.000001)
        camera_data.clip_end = framing['distance']*10
        camera.rotation_mode = 'QUATERNION'
        camera.location,camera.rotation_quaternion = camera_pose(framing,angle)
        scene.camera = camera
        scene_light=look.get('lighting')=='SCENE'
        scene.world = previous_world if scene_light and previous_world else world
        world.color = look.get('world_color',[.18,.18,.18])
        if scene_light:render.engine='BLENDER_EEVEE'
        render.resolution_x = render.resolution_y = framing['resolution']
        render.resolution_percentage = 100
        render.pixel_aspect_x = render.pixel_aspect_y = 1
        for name in view_attrs:
            if name in look:
                setattr(scene.view_settings,name,look[name])
        if look.get('view_look'):scene.view_settings.look=look['view_look']
        for obj in scene.objects:
            visible=obj.name in manifest['source_state']['capture_targets'] or obj.name in look.get('scene_lights',[])
            obj.hide_set(not visible,view_layer=context.view_layer)
            if visible and obj.type=='MESH' and (scene_light and not look.get('textures') or not scene_light and look.get('textures')):
                for slot in obj.material_slots:
                    if slot.material is None:continue
                    saved_materials.append((slot,slot.link,slot.material))
                    material=capture.plain_material(slot.material) if scene_light else capture.texture_material(slot.material)
                    created_materials.append(material);slot.link='OBJECT';slot.material=material
        if value is not None:
            if not 0 <= value <= 1:
                raise ValueError('キー強度は0〜1を指定してください')
            for name in manifest['deformation_targets']:
                obj = scene.objects[name]
                key = obj.data.shape_keys.key_blocks[manifest['shape_key']]
                saved_key_values[name] = key.value
                for row in (manifest.get('revision') or {}).get('shapes',{}).get(name,[]):
                    related=obj.data.shape_keys.key_blocks.get(row['key'])
                    if related and related!=key:
                        saved_related[(name,related.name)]=(related.value,related.mute)
                        related.value=0;related.mute=True
                key.value = value
        if space:
            for name in ('camera','use_local_camera','show_gizmo'):
                saved_space[name] = getattr(space,name)
            rv = space.region_3d
            for name in ('view_perspective','view_location','view_rotation','view_distance','view_camera_zoom','view_camera_offset'):
                item = getattr(rv,name)
                saved_region[name] = item.copy() if hasattr(item,'copy') else item
            saved_space['overlays'] = space.overlay.show_overlays
            space.camera,space.use_local_camera,space.show_gizmo = camera,True,False
            space.overlay.show_overlays = False
            shading_attrs = ('type', *capture.SHADING_ATTRIBUTES, 'use_scene_lights', 'use_scene_world')
            for name in shading_attrs:
                item = getattr(space.shading,name)
                saved_shading[name] = tuple(item) if name == 'single_color' else item
            for name in shading_attrs:
                if name in look:
                    setattr(space.shading,name,look[name])
            rv.view_perspective = 'CAMERA'
            rv.view_camera_zoom = 0
            rv.view_camera_offset = (0,0)
            context.view_layer.update()
            rv.update()
        context.view_layer.update()
        yield camera,look
    finally:
        for slot,link,material in reversed(saved_materials):slot.material=material;slot.link=link
        for material in created_materials:
            if material.users==0:bpy.data.materials.remove(material)
        for (obj_name,key_name),(old_value,old_mute) in saved_related.items():
            related=scene.objects[obj_name].data.shape_keys.key_blocks[key_name]
            related.mute=old_mute;related.value=old_value
        for name,old in saved_key_values.items():
            scene.objects[name].data.shape_keys.key_blocks[manifest['shape_key']].value = old
        if space and saved_region:
            for name,old in saved_region.items():
                setattr(space.region_3d,name,old)
            for name,old in saved_shading.items():
                setattr(space.shading,name,old)
            for name,old in saved_space.items():
                if name == 'overlays':
                    space.overlay.show_overlays = old
                else:
                    setattr(space,name,old)
            space.region_3d.update()
        scene.camera,scene.world = previous_camera,previous_world
        for name,old in saved_render.items():
            setattr(render,name,old)
        for name,old in saved_view.items():
            setattr(scene.view_settings,name,old)
        for name,old in hidden.items():
            obj = scene.objects.get(name)
            if obj:
                obj.hide_set(old,view_layer=context.view_layer)
                obj.select_set(selected[name])
        context.view_layer.objects.active = active
        bpy.data.objects.remove(camera,do_unlink=True)
        if camera_data.users == 0:
            bpy.data.cameras.remove(camera_data)
        if world.users == 0:
            bpy.data.worlds.remove(world)
        context.view_layer.update()


def capture_blender(folder,angle='front',value=1.0):
    """Standard Blender viewport capture. Host preprocessing, never an AI render command."""
    from . import native_sculpt
    path,manifest,scene=native_sculpt.load_job(folder)
    if bpy.app.background:raise RuntimeError('確認撮影にはGUI版Blenderの3D Viewが必要です')
    override=None
    for window in bpy.context.window_manager.windows:
        if window.scene!=scene:continue
        for area in window.screen.areas:
            if area.type=='VIEW_3D':
                region=next((r for r in area.regions if r.type=='WINDOW'),None)
                if region:override=dict(window=window,area=area,region=region);break
        if override:break
    if not override:raise ValueError('対象シーンの3D Viewを開いてください')
    output=path/'viewport-checks'/uuid4().hex[:8];output.mkdir(parents=True)
    with bpy.context.temp_override(**override):
        with aligned(bpy.context,manifest,angle,bpy.context.space_data,value):
            old=scene.render.filepath;format_=scene.render.image_settings.file_format
            try:
                scene.render.filepath=str(output/'view.png');scene.render.image_settings.file_format='PNG'
                bpy.ops.render.opengl(write_still=True,view_context=True)
            finally:scene.render.filepath=old;scene.render.image_settings.file_format=format_
    if not (output/'view.png').is_file():raise RuntimeError('Blenderのビューポート画像を取得できませんでした')
    record=dict(image_path=str(output/'view.png'),angle=angle,shape_value=value,route='Blender viewport OpenGL capture; saved reference camera and appearance')
    core.write_json(output/'view.json',record);return record


def capture_reference(folder,angle='front',value=1.0):
    """Use native capture_viewport(user) so its generic framing/shading cannot override ours."""
    from loopcut import tools
    from . import native_sculpt
    import numpy as np
    from bpy_extras.view3d_utils import location_3d_to_region_2d
    path,manifest,scene = native_sculpt.load_job(folder)
    if bpy.app.background:
        raise RuntimeError('ビューポート確認にはGUI版Loopcutの3D Viewが必要です。造形自体は続行できます')
    override = tools._view3d_override()
    if override['window'].scene != scene:
        raise ValueError('造形対象のシーンを表示した3D Viewで確認してください')
    output = path/'viewport-checks'/uuid4().hex[:8]
    output.mkdir(parents=True)
    with bpy.context.temp_override(**override):
        space,region = bpy.context.space_data,bpy.context.region
        with aligned(bpy.context,manifest,angle,space,value) as (camera,look):
            corners = [location_3d_to_region_2d(region,space.region_3d,camera.matrix_world@p)
                       for p in camera.data.view_frame(scene=scene)]
            if any(p is None for p in corners):
                raise RuntimeError('参照カメラ枠の投影を取得できませんでした')
            shot = tools.capture_viewport(angle='user')
            if not shot.ok or not shot.image_path:
                raise RuntimeError('標準capture_viewportが画像を返しませんでした')
            image = bpy.data.images.load(str(shot.image_path),check_existing=False)
            try:
                width,height = image.size
                pixels = np.empty(width*height*4,dtype=np.float32)
                image.pixels.foreach_get(pixels)
                x0 = math.floor(min(p.x for p in corners)*width/region.width)
                x1 = math.ceil(max(p.x for p in corners)*width/region.width)
                y0 = math.floor(min(p.y for p in corners)*height/region.height)
                y1 = math.ceil(max(p.y for p in corners)*height/region.height)
                if not (0<=x0<x1<=width and 0<=y0<y1<=height):
                    raise RuntimeError('カメラ枠がビューポート外にあるため一致画像を作れませんでした')
                cropped = pixels.reshape(height,width,4)[y0:y1,x0:x1,:].copy()
                # Crop the native viewport screenshot to its camera border; no renderer is invoked.
                tools._save_pixels(cropped,output/'view.png')
            finally:
                bpy.data.images.remove(image)
            record = {'image_path':str(output/'view.png'),'angle':angle,'shape_value':value,
                      'camera_matrix':[list(r) for r in camera.matrix_world], 'ortho_scale':camera.data.ortho_scale,
                      'look':look,'pixel_crop':[x0,y0,x1,y1],
                      'route':'native capture_viewport(user), cropped to saved reference camera frame',
                      'note':'Viewport pixels may differ from original Workbench render; camera/projection and recorded display mode are matched.'}
            core.write_json(output/'view.json',record)
    return record


class FF_OT_reference_view(bpy.types.Operator):
    bl_idname='image_probe.reference_view'
    bl_label='現在のキー値を参照画角で確認（AIなし）'
    def execute(self,context):
        try:
            from . import show_image
            p=context.window_manager.loopcut_image_probe
            record=capture_reference(bpy.path.abspath(p.native_sculpt_job),p.reference_view_angle,value=None)
            show_image(record['image_path'])
            return {'FINISHED'}
        except Exception as exc:
            self.report({'ERROR'},str(exc))
            return {'CANCELLED'}


CLASSES=(FF_OT_reference_view,)


def attach_properties(cls):
    cls.__annotations__['reference_view_angle']=bpy.props.EnumProperty(name='参照画角',
        items=[(a,a,'') for a in capture.ANGLES],default='front')
