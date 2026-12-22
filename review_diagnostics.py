"""Local Shape Key diagnostics inspired by QuadLoom's shape_local reports.

https://github.com/AidenZhao/QuadLoom/blob/main/skills/quadloom/SKILL.md
"""
import numpy as np
from mathutils import Vector

from . import reference_view, weights_core


def _project(point, framing, angles):
    views = {}
    for angle in angles:
        origin, rotation = reference_view.camera_pose(framing, angle)
        local = rotation.inverted() @ (Vector(point) - origin)
        scale = framing['ortho_scale']
        x, y = .5 + local.x / scale, .5 - local.y / scale
        if local.z < 0 and 0 <= x <= 1 and 0 <= y <= 1:
            views[angle] = [round(x, 3), round(y, 3)]
    return views


def inspect(mesh, obj, manifest):
    """Return small geometry summaries and camera coordinates for candidate locations."""
    editing = (manifest.get('revision') or {}).get('mode') == 'edit'
    reference = 'source' if editing and mesh.source is not None else 'basis'
    metrics = mesh.check(reference=reference)
    contacts = mesh.contacts(edit=editing, locate=True)
    can_project = (
        obj.name in manifest['source_state'].get('capture_targets', ())
        and all(not modifier.show_viewport for modifier in obj.modifiers)
        and manifest.get('framing')
    )
    examples = []

    def add(issue, vertices, weight, **ids):
        local = mesh.basis[vertices] + weight * (mesh.current[vertices] - mesh.basis[vertices])
        center = local.mean(axis=0)
        entry = dict(mesh=obj.name, issue=issue, weight=weight,
                     local=center.round(5).tolist(), **ids)
        if can_project and weight == 1:
            world = mesh.matrix_world[:3, :3] @ center + mesh.matrix_world[:3, 3]
            entry['xy'] = _project(world, manifest['framing'], weights_core.ANGLES)
        examples.append(entry)

    for label, weight in [('full', 1.0), ('half', .5)]:
        for pair in contacts.pop('examples_' + label):
            triangles = mesh.triangles[np.isin(mesh.triangle_faces, pair)]
            add('contact', np.unique(triangles), weight, faces=list(pair))
    for issue, key in [('collapse', 'collapsed_face_ids'), ('flip', 'reversed_face_ids')]:
        for face in metrics[key][:2]:
            vertices = np.unique(mesh.triangles[mesh.triangle_faces == face])
            add(issue, vertices, 1.0, faces=[face])
    for edge in metrics['edge_ids'][:2]:
        add('stretch', mesh.edges[edge], 1.0, edge=edge)
    return contacts, examples
