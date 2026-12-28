"""Pose-driven, local shading finish for completed expression keys."""
from array import array

import bpy


MASK_PROPERTY = 'facialforge_normal_finish_mask'
DRIVEN_CHANNELS = ('show_viewport', 'show_render')
ACTIVE_THRESHOLD = 0.0001
MASK_SCALE = 0.0001
NEIGHBOR_BLEND = 0.35


def modifier_drivers(obj, modifier):
    animation = obj.animation_data
    if not animation:
        return []
    paths = {modifier.path_from_id(channel) for channel in DRIVEN_CHANNELS}
    return [curve for curve in animation.drivers if curve.data_path in paths]


def owned_modifiers(obj):
    return (modifier for modifier in obj.modifiers
            if modifier.type == 'NODES' and modifier.node_group and modifier.node_group.get(MASK_PROPERTY))


def generated_modifier(obj, key):
    """Resolve ownership from the driver so Blender key renames remain valid."""
    for modifier in owned_modifiers(obj):
        if any(target.id == obj.data.shape_keys and target.data_path == key.path_from_id('value')
               for curve in modifier_drivers(obj, modifier)
               for variable in curve.driver.variables for target in variable.targets):
            return modifier
    return None


def rebind_copied_mesh(obj, previous_keys):
    if not previous_keys:
        return
    for modifier in owned_modifiers(obj):
        for curve in modifier_drivers(obj, modifier):
            for variable in curve.driver.variables:
                for target in variable.targets:
                    if target.id == previous_keys:
                        target.id = obj.data.shape_keys


def remove(obj, key):
    modifier = generated_modifier(obj, key)
    if modifier is not None:
        remove_modifier(obj, modifier)


def remove_modifier(obj, modifier):
    group = modifier.node_group
    for curve in modifier_drivers(obj, modifier):
        obj.animation_data.drivers.remove(curve)
    obj.modifiers.remove(modifier)
    attr = obj.data.attributes.get(group[MASK_PROPERTY])
    if attr is not None:
        obj.data.attributes.remove(attr)
    if group.users == 0:
        bpy.data.node_groups.remove(group)


def ignore_modifier(obj, names, rows):
    """Exclude only the current candidate's generated finish from protected snapshot rows."""
    keys = obj.data.shape_keys
    owned = set()
    if keys:
        for name in names:
            key = keys.key_blocks.get(name)
            modifier = generated_modifier(obj, key) if key else None
            if modifier:
                owned.add(modifier.name)
    return [row for row in rows if row['name'] not in owned]


def deformation_mask(obj, key):
    basis = obj.data.shape_keys.reference_key.data
    first = basis[0].co
    extent = max((point.co - first).length for point in basis)
    threshold = extent * max(obj.matrix_world.to_scale()) * MASK_SCALE
    matrix = obj.matrix_world.to_3x3()
    weights = obj.vertex_groups.get(key.vertex_group) if key.vertex_group else None
    if weights:
        weight_index = weights.index
        factors = (next((g.weight for g in vertex.groups if g.group == weight_index), 0.0)
                   for vertex in obj.data.vertices)
    else:
        factors = (1.0 for _ in basis)
    mask = array('f', ((matrix @ (point.co - base.co)).length * factor > threshold
                       for point, base, factor in zip(key.data, key.relative_key.data, factors)))
    return mask, threshold


def build_finish(group, mask_name):
    group[MASK_PROPERTY] = mask_name
    for direction in ('INPUT', 'OUTPUT'):
        group.interface.new_socket(name='Geometry', in_out=direction, socket_type='NodeSocketGeometry')

    def node(node_type, label, location, **settings):
        result = group.nodes.new(node_type)
        result.label = label
        result.location = location
        for name, value in settings.items():
            setattr(result, name, value)
        return result

    def plug(node, socket, value):
        if isinstance(value, bpy.types.NodeSocket):
            group.links.new(value, node.inputs[socket])
        else:
            node.inputs[socket].default_value = value

    def domain(value, target, label, location, data_type='FLOAT_VECTOR'):
        result = node('GeometryNodeFieldOnDomain', label, location, domain=target, data_type=data_type)
        plug(result, 'Value', value)
        return result.outputs[0]

    def vector(operation, label, location, left, right=None):
        result = node('ShaderNodeVectorMath', label, location, operation=operation)
        plug(result, 0, left)
        if right is not None:
            plug(result, 'Scale' if operation == 'SCALE' else 1, right)
        return result.outputs[0]

    start = node('NodeGroupInput', 'Evaluated pose', (-1300, 500))
    normal = node('GeometryNodeInputNormal', 'Incoming normals', (-1300, 250)).outputs[0]
    capture = node('GeometryNodeCaptureAttribute', 'Preserve incoming corner normals', (-1080, 500), domain='CORNER')
    capture.capture_items.new('VECTOR', 'Original')
    plug(capture, 'Geometry', start.outputs[0])
    plug(capture, 'Original', normal)

    mask = node('GeometryNodeInputNamedAttribute', 'Deformation mask', (-1300, -50), data_type='FLOAT')
    plug(mask, 'Name', mask_name)
    local = mask.outputs['Attribute']
    edge_mask = domain(local, 'EDGE', 'Mean of edge endpoints', (-1080, 90), 'FLOAT')
    edge_test = node('ShaderNodeMath', 'Both ends inside', (-860, 90), operation='GREATER_THAN')
    plug(edge_test, 0, edge_mask)
    plug(edge_test, 1, 0.99)
    soften = node('GeometryNodeSetShadeSmooth', 'Soften local edges', (-640, 500), domain='EDGE')
    plug(soften, 0, capture.outputs['Geometry'])
    plug(soften, 'Selection', edge_test.outputs[0])
    plug(soften, 'Shade Smooth', True)

    reset = node('GeometryNodeRemoveAttribute', 'Recompute geometric normals', (-420, 500))
    plug(reset, 'Geometry', soften.outputs[0])
    plug(reset, 'Name', 'custom_normal')
    faces = domain(normal, 'FACE', 'Unit polygon normals', (-1080, -300))
    vertex = node('GeometryNodeVertexOfCorner', 'Corner vertex', (-1080, -520)).outputs[0]
    sum_faces = node('GeometryNodeAccumulateField', 'One contribution per incident face', (-860, -300),
                     data_type='FLOAT_VECTOR', domain='CORNER')
    plug(sum_faces, 'Value', faces)
    plug(sum_faces, 'Group ID', vertex)
    total = domain(sum_faces.outputs['Total'], 'POINT', 'Incident sum per vertex', (-640, -300))
    equal = vector('NORMALIZE', 'Equal-weight average', (-420, -300), total)

    blur = node('GeometryNodeBlurAttribute', 'One vertex-neighbor iteration', (-200, -510), data_type='FLOAT_VECTOR')
    plug(blur, 'Value', equal)
    plug(blur, 'Iterations', 1)
    plug(blur, 'Weight', 1.0)
    neighbor = domain(blur.outputs[0], 'POINT', 'Vertex neighborhood', (20, -510))
    delta = vector('SUBTRACT', 'Neighbor difference', (240, -400), neighbor, equal)
    gentle = vector('SCALE', '35% neighbor blend', (460, -400), delta, NEIGHBOR_BLEND)
    mixed = vector('ADD', 'Blend the normals', (680, -260), equal, gentle)
    finished = vector('NORMALIZE', 'Unit corner normals', (900, -260), mixed)

    point_test = node('ShaderNodeMath', 'Inside deformation mask', (-420, 160), operation='GREATER_THAN')
    plug(point_test, 0, local)
    plug(point_test, 1, 0.99)
    switch = node('GeometryNodeSwitch', 'Keep outside corner normals', (1120, 160), input_type='VECTOR')
    plug(switch, 'Switch', point_test.outputs[0])
    plug(switch, 'False', capture.outputs['Original'])
    plug(switch, 'True', finished)
    apply = node('GeometryNodeSetMeshNormal', 'Set corner normals', (1340, 500), mode='FREE', domain='CORNER')
    plug(apply, 'Mesh', reset.outputs[0])
    plug(apply, 'Custom Normal', switch.outputs[0])
    end = node('NodeGroupOutput', 'Finished shading', (1560, 500))
    plug(end, 'Geometry', apply.outputs[0])


def bind(obj, key, modifier):
    for channel in DRIVEN_CHANNELS:
        driver = modifier.driver_add(channel).driver
        for prop in ('value', 'mute'):
            variable = driver.variables.new()
            variable.name = prop
            variable.type = 'SINGLE_PROP'
            target = variable.targets[0]
            target.id_type = 'KEY'
            target.id = obj.data.shape_keys
            target.data_path = key.path_from_id(prop)
            target.use_fallback_value = True
        driver.expression = f'abs(value) > {ACTIVE_THRESHOLD} and not mute'


def install(obj, key, mask):
    existing = generated_modifier(obj, key)
    if existing:
        attr = obj.data.attributes.get(existing.node_group[MASK_PROPERTY])
        if attr is not None and attr.domain == 'POINT' and attr.data_type == 'FLOAT':
            attr.data.foreach_set('value', mask)
            obj.data.update()
            return existing.name
        remove(obj, key)

    attr = group = modifier = None
    try:
        attr = obj.data.attributes.new(name='_facialforge_normal_finish', type='FLOAT', domain='POINT')
        attr.data.foreach_set('value', mask)
        group = bpy.data.node_groups.new('FacialForge expression normals', 'GeometryNodeTree')
        build_finish(group, attr.name)
        modifier = obj.modifiers.new(f'FacialForge normals · {key.name}', 'NODES')
        modifier.node_group = group
        bind(obj, key, modifier)
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError) as exc:
        if modifier is not None:
            for curve in modifier_drivers(obj, modifier):
                obj.animation_data.drivers.remove(curve)
            obj.modifiers.remove(modifier)
        if group is not None:
            bpy.data.node_groups.remove(group)
        if attr is not None:
            obj.data.attributes.remove(attr)
        raise RuntimeError(str(exc)) from exc
    return modifier.name


def run(context, manifest):
    """Install or refresh the finish after a successful geometry pass."""
    if not hasattr(bpy.types, 'GeometryNodeSetMeshNormal'):
        return dict(status='unsupported', reason='This Blender build cannot set evaluated corner normals',
                    blender=bpy.app.version_string)
    results = {}
    for name in manifest['deformation_targets']:
        obj = context.scene.objects[name]
        mesh = obj.data
        key = mesh.shape_keys.key_blocks[manifest['shape_key']]
        if mesh.users != 1 or not mesh.polygons or not mesh.shape_keys.use_relative:
            results[name] = dict(status='skipped', reason='Requires a single-user mesh with faces and relative keys')
            continue
        mask, threshold = deformation_mask(obj, key)
        count = int(sum(mask))
        if not count:
            remove(obj, key)
            results[name] = dict(status='skipped', reason='No deformation above the mask threshold', threshold=threshold)
            continue
        try:
            modifier = install(obj, key, mask)
            results[name] = dict(status='installed', vertices=count, threshold=threshold, modifier=modifier)
        except RuntimeError as exc:
            results[name] = dict(status='error', reason=str(exc))
    if any(result['status'] == 'error' for result in results.values()):
        status = 'error'
    elif any(result['status'] == 'installed' for result in results.values()):
        status = 'installed'
    else:
        status = 'skipped'
    return dict(status=status, targets=results)
