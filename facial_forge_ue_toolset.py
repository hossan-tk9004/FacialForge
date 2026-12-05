"""Editor-side code executed by the standard Unreal MCP Python tool."""
import asyncio
import base64
from pathlib import Path
import time

import unreal

CAPTURE = "SceneCaptureToolset.SceneCaptureToolset.Capture"
ANGLES = (("front", 0), ("left_45", 45), ("right_45", -45), ("left_90", 90), ("right_90", -90))
PREFIX = "ctrl_expressions_"
MAPPING = "/Game/MetaHumans/Common/Common/Mocap/mh_arkit_mapping_"
VECTOR = unreal.Vector
CURVE_TIMEOUT = 10.0
FACE_GROOMS = ("Eyebrows", "Eyelashes")


def world():
    return unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()


def pose_curves(channels):
    poses = unreal.load_asset(MAPPING + "pose")
    anim = unreal.load_asset(MAPPING + "anim")
    if not poses or not anim:
        raise ValueError("MetaHuman付属のARKitマッピングが見つかりません")
    names = [str(name) for name in poses.get_pose_names()]
    expected = set(channels) - {"mouthClose"}
    slots = {name[0].lower() + name[1:]: i for i, name in enumerate(names)
             if name and name[0].lower() + name[1:] in expected}
    if names[0] != "Default" or len(slots) != len(expected):
        raise ValueError("MetaHumanの表情名がARKitの定義と一致しません")
    lib = unreal.AnimationLibrary
    rows = {name: {} for name in slots}
    for curve in lib.get_animation_curve_names(anim, unreal.RawCurveTrackTypes.RCT_FLOAT):
        curve = str(curve)
        if not curve.lower().startswith(PREFIX):
            continue
        times, values = lib.get_float_keys(anim, curve)
        keys = {lib.get_frame_at_time(anim, t): v for t, v in zip(times, values)}
        for name, frame in slots.items():
            delta = keys.get(frame, 0.0) - keys.get(0, 0.0)
            if abs(delta) > 0.0001:
                rows[name][curve] = delta
    if any(not row for row in rows.values()):
        raise ValueError("変形のないARKitマッピングがあります")
    together = {PREFIX + "mouthlipstogether" + part: 1.0 for part in ("ul", "ur", "dl", "dr")}
    rows.update(Neutral={}, mouthClose={}, jawOpen_mouthClose={**rows["jawOpen"], **together})
    return rows


def metahuman_candidates():
    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    meshes = {}
    blueprints = {}
    for asset in registry.get_assets_by_path("/Game/MetaHumans", True):
        package = str(asset.package_name)
        if package.startswith("/Game/MetaHumans/Common/"):
            continue
        kind = str(asset.asset_class_path.asset_name)
        if kind == "SkeletalMesh" and "/Face/" in package:
            mesh = asset.get_asset()
            if mesh and mesh.get_editor_property("post_process_anim_blueprint"):
                meshes[mesh.get_path_name()] = mesh
        elif kind == "Blueprint" and package.count("/") == 4:
            blueprints[package] = asset

    subsystem = unreal.get_engine_subsystem(unreal.SubobjectDataSubsystem)
    library = unreal.SubobjectDataBlueprintFunctionLibrary
    candidates = []
    matched = set()
    for package, asset in sorted(blueprints.items()):
        blueprint = asset.get_asset()
        if not blueprint:
            continue
        components = {}
        for handle in subsystem.k2_gather_subobject_data_for_blueprint(blueprint):
            data = library.get_data(handle)
            name = str(library.get_variable_name(data))
            if name == "Face" or name in FACE_GROOMS:
                components[name] = library.get_object_for_blueprint(data, blueprint)
        face = components.get("Face")
        if not isinstance(face, unreal.SkeletalMeshComponent):
            continue
        mesh = face.get_skeletal_mesh_asset()
        mesh_path = mesh.get_path_name() if mesh else ""
        if mesh_path not in meshes:
            continue
        matched.add(mesh_path)
        blueprint_path = blueprint.get_path_name()
        candidate = dict(id=blueprint_path, name=package.split("/")[-2], mesh=mesh_path, blueprint=blueprint_path)
        grooms = {name: components[name] for name in FACE_GROOMS
                  if isinstance(components.get(name), unreal.GroomComponent)}
        candidates.append((candidate, mesh, grooms))
    for path, mesh in sorted(meshes.items()):
        if path not in matched:
            name = path.split("/Face/", 1)[0].rsplit("/", 1)[-1] + "（顔メッシュ）"
            candidates.append((dict(id=path, name=name, mesh=path, blueprint=None), mesh, {}))
    return candidates


def discover_metahumans():
    return dict(project=unreal.Paths.project_dir(),
                candidates=[candidate for candidate, _, _ in metahuman_candidates()])


class Studio:
    def __init__(self, root, channels, selected, project):
        self.root = Path(root)
        self.stage = None
        if unreal.Paths.project_dir() != project:
            raise ValueError("Unreal Engineのプロジェクトが変わりました。撮影対象を選び直してください")
        editor = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem)
        if editor.get_game_world():
            raise ValueError("PIEを終了してから撮影してください")
        for candidate, mesh, grooms in metahuman_candidates():
            if candidate == selected:
                self.mesh = mesh
                self.groom_templates = grooms
                break
        else:
            raise ValueError("選んだMetaHumanの顔が見つかりません。撮影対象を選び直してください")
        registry = unreal.AssetRegistryHelpers.get_asset_registry()
        original = world().get_path_name()
        on_disk = registry.k2_get_asset_by_object_path(unreal.SoftObjectPath(original), True)
        self.original = original if on_disk.is_valid() else None
        self.rows = pose_curves(channels)
        self.active = {}

    def spawn(self, cls, label, x, y, z):
        actor = self.actors.spawn_actor_from_class(cls, VECTOR(x, y, z))
        if not actor:
            raise RuntimeError("撮影用アクタを配置できません: " + label)
        actor.set_actor_label(label)
        return actor

    def attach_face_grooms(self, face):
        keep = unreal.AttachmentRule.KEEP_RELATIVE
        for name, template in self.groom_templates.items():
            asset = template.get_editor_property("groom_asset")
            if not asset:
                continue
            binding = template.get_editor_property("binding_asset")
            if not binding:
                raise ValueError(f"MetaHumanの{name}にGroomバインディングがありません")
            actor = self.spawn(unreal.GroomActor, f"FacialForge {name}", 0, 0, 0)
            groom = actor.get_component_by_class(unreal.GroomComponent)
            socket = template.get_attach_socket_name()
            if not groom.attach_to_component(face, socket, keep, keep, keep, False):
                raise RuntimeError(f"撮影用の顔に{name}を追加できません")
            for prop in ("relative_location", "relative_rotation", "relative_scale3d", "use_cards"):
                groom.set_editor_property(prop, template.get_editor_property(prop))
            groom.set_groom_asset(asset)
            groom.set_binding_asset(binding)
            groom.set_enable_simulation(False)
            for i in range(template.get_num_materials()):
                groom.set_material(i, template.get_material(i))

    async def setup(self):
        self.stage = unreal.EditorLoadingAndSavingUtils.new_blank_map(False)
        if not self.stage:
            raise RuntimeError("撮影用レベルを作成できません")
        self.actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
        self.face = self.spawn(unreal.SkeletalMeshActor, "FacialForge Face", 0, 0, 0)
        self.mesh_component = c = self.face.get_component_by_class(unreal.SkeletalMeshComponent)
        c.set_skeletal_mesh_asset(self.mesh)
        c.set_editor_property("visibility_based_anim_tick_option",
                              unreal.VisibilityBasedAnimTickOption.ALWAYS_TICK_POSE_AND_REFRESH_BONES)
        c.set_update_animation_in_editor(True)
        c.set_anim_instance_class(unreal.AnimPreviewInstance)
        c.set_forced_lod(1)
        c.prestream_mesh_lods(300.0)
        c.prestream_textures(300.0, True)
        self.attach_face_grooms(c)
        for bone in ("FACIAL_C_LipUpper", "FACIAL_C_LipLower", "FACIAL_C_Jaw"):
            if c.get_bone_index(bone) < 0:
                raise ValueError("顔メッシュに必要なボーンがありません: " + bone)
        await asyncio.sleep(0.3)
        upper = c.get_socket_location("FACIAL_C_LipUpper")
        z = upper.z + 4.64
        y = upper.y + 55.03
        cam = self.spawn(unreal.CineCameraActor, "FacialForge 80 mm", 0, y, z)
        cam.set_actor_rotation(unreal.Rotator(yaw=-90), False)
        lens = cam.get_cine_camera_component()
        lens.set_editor_property("filmback", unreal.CameraFilmbackSettings(sensor_width=36, sensor_height=36))
        lens.set_editor_property("current_focal_length", 80)
        self.camera = dict(location=dict(x=0, y=y, z=z), rotation=dict(pitch=0, yaw=-90, roll=0),
                           projectionMode="Perspective", fOV=lens.get_horizontal_field_of_view())
        target = VECTOR(0, 3, z - 2)
        for label, x, ly, dz, power, size in (("Key", -65, 105, 45, 9, 95), ("Fill", 70, 100, 15, 5, 110)):
            actor = self.spawn(unreal.RectLight, label, x, ly, z + dz)
            actor.set_actor_rotation(unreal.MathLibrary.find_look_at_rotation(actor.get_actor_location(), target), False)
            light = actor.get_component_by_class(unreal.RectLightComponent)
            light.set_mobility(unreal.ComponentMobility.MOVABLE)
            light.set_intensity_units(unreal.LightUnits.LUMENS)
            light.set_intensity(power)
            light.set_source_width(size)
            light.set_source_height(size)
        backdrop = self.spawn(unreal.StaticMeshActor, "Studio backdrop", 0, -90, z - 2)
        box = backdrop.get_component_by_class(unreal.StaticMeshComponent)
        box.set_static_mesh(unreal.load_asset("/Engine/BasicShapes/Cube"))
        box.set_material(0, unreal.load_asset("/Engine/BasicShapes/BasicShapeMaterial"))
        backdrop.set_actor_scale3d(VECTOR(4, 0.02, 4))
        volume = self.spawn(unreal.PostProcessVolume, "Studio exposure", 0, 0, z)
        volume.set_editor_property("unbound", True)
        settings = volume.get_editor_property("settings")
        for name, value in (("auto_exposure_min_brightness", 3.0),
                            ("auto_exposure_max_brightness", 3.0), ("auto_exposure_bias", 0.0)):
            settings.set_editor_property("override_" + name, True)
            settings.set_editor_property(name, value)
        volume.set_editor_property("settings", settings)
        await asyncio.sleep(1.0)

    async def render(self, call_tool):
        return await call_tool(CAPTURE, world={"refPath": self.stage.get_path_name()},
                               camera=self.camera, mode="Lit", options={"width": 1024, "height": 1024})

    async def shoot(self, call_tool, pose):
        if world() != self.stage:
            raise RuntimeError("UEの表示レベルが切り替わったため撮影を中止しました")
        c = self.mesh_component
        anim = c.get_anim_instance()
        curves = self.rows[pose]
        expected = dict.fromkeys(self.active.keys() - curves.keys(), 0.0)
        expected.update(curves)
        for name, value in expected.items():
            anim.set_preview_curve_override(name, value, True)
        deadline = time.monotonic() + CURVE_TIMEOUT
        while expected:
            if world() != self.stage:
                raise RuntimeError("UEの表示レベルが切り替わったため撮影を中止しました")
            evaluated = c.get_anim_instance()
            actual = {name: evaluated.get_curve_value(name) if evaluated else None for name in expected}
            mismatches = [
                f"{name}（期待値 {value:g}、実測値 {actual[name]}）"
                for name, value in expected.items()
                if actual[name] is None or not abs(actual[name] - value) <= 0.001
            ]
            if not mismatches:
                break
            if time.monotonic() >= deadline:
                raise ValueError(f"{pose} の顔カーブ評価がタイムアウトしました: " + "、".join(mismatches))
            await asyncio.sleep(0.05)
        self.active = curves
        self.face.set_actor_rotation(unreal.Rotator(), False)
        await asyncio.sleep(0.1)
        upper = c.get_socket_location("FACIAL_C_LipUpper")
        lower = c.get_socket_location("FACIAL_C_LipLower")
        jaw = c.get_socket_location("FACIAL_C_Jaw")
        if pose == "Neutral" and self.groom_templates:
            # Exercise each angle once before the first saved Groom frames.
            for _, yaw in ANGLES:
                if world() != self.stage:
                    raise RuntimeError("UEの表示レベルが切り替わったため撮影を中止しました")
                self.face.set_actor_rotation(unreal.Rotator(yaw=yaw), False)
                await asyncio.sleep(0.2)
                await self.render(call_tool)
        folder = self.root / "poses" / pose
        folder.mkdir(parents=True)
        for angle, yaw in ANGLES:
            if world() != self.stage:
                raise RuntimeError("UEの表示レベルが切り替わったため撮影を中止しました")
            self.face.set_actor_rotation(unreal.Rotator(yaw=yaw), False)
            await asyncio.sleep(0.2)
            if pose == "Neutral":
                await self.render(call_tool)
                await asyncio.sleep(0.15)
            shot = await self.render(call_tool)
            if shot["warnings"]:
                raise RuntimeError(f"{pose}/{angle}: {shot['warnings']}")
            (folder / (angle + ".png")).write_bytes(base64.b64decode(shot["image"]["data"], validate=True))
        return dict(lipGap=(upper - lower).length(), jaw=[jaw.x, jaw.y, jaw.z])

    def close(self):
        if self.stage and world() == self.stage:
            if self.original is None:
                if not unreal.EditorLoadingAndSavingUtils.new_blank_map(False):
                    raise RuntimeError("撮影用レベルを閉じて空のUEレベルに戻せません")
                return
            level = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
            if not level.load_level(self.original, unreal.LevelEditorUnsavedChangesPolicy.DISCARD):
                raise RuntimeError("撮影前のUEレベルに戻せません: " + self.original)
