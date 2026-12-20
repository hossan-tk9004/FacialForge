"""Selection preview on this add-on's Blender, no AI/MCP calls or geometry edits."""
import bpy
from . import shape_revisions


class Preview:
    def __init__(self):self.saved={};self.scene=''
    def restore(self):
        scene=bpy.data.scenes.get(self.scene)
        if scene:
            for (name,key_name),(data_id,value,mute) in self.saved.items():
                obj=scene.objects.get(name);keys=obj.data.shape_keys if obj and obj.type=='MESH' else None
                key=keys.key_blocks.get(key_name) if keys and obj.data.as_pointer()==data_id else None
                if key:key.value=value;key.mute=mute
            scene.view_layers[0].update()
        self.saved={};self.scene=''
    def selection(self,context,data):
        pose=data['selected'];config=data['config'];scene=context.scene
        targets=config['meshTargets']
        if not targets:
            matches=[o for o in scene.objects if o.type=='MESH' and o.data.shape_keys
                     and any(key.name in data['poses'] for key in o.data.shape_keys.key_blocks)]
            selected=[o for o in matches if o.name in context.view_layer.objects and o.select_get()]
            targets=[o.name for o in (selected or (matches if len(matches)==1 else []))]
        preferred=data['reviews'].get(pose,{}).get('revisionSource','')
        if pose=='Neutral':
            return '', targets, []
        # Existing production keys are safe to display across workspaces.
        options=shape_revisions.inventory(scene,pose,targets,config.get('outputRoot'))
        option=next((row for row in options if row['key']==preferred),None)
        if option and preferred!=pose:
            return preferred, targets, option['objects']
        chosen=pose
        present=[name for name in targets if (obj:=scene.objects.get(name)) and obj.type=='MESH'
                 and (keys:=obj.data.shape_keys) and chosen in keys.key_blocks
                 and keys.key_blocks[chosen]!=keys.reference_key]
        if not present and chosen==pose and options:
            chosen=options[-1]['key']
            present=options[-1]['objects']
        return chosen, targets, present

    def apply(self,context,data,selection):
        self.restore()
        pose=data['selected'];scene=context.scene
        chosen,targets,present=selection
        if pose!='Neutral' and not present:return dict(status='missing',pose=pose,key=chosen,objects=[])
        facial=set(data['poses']);rows=shape_revisions.records(scene)
        for row in rows:facial.add(row['key'])
        self.scene=scene.name
        for name in targets:
            obj=scene.objects.get(name);keys=obj.data.shape_keys if obj and obj.type=='MESH' else None
            if not keys:continue
            for key in keys.key_blocks:
                known=key.name in facial or any(key.name.startswith(p+'_FF_') or key.name.startswith(p+'__FF_') for p in data['poses'])
                if key==keys.reference_key or not known:continue
                identity=(name,key.name)
                self.saved.setdefault(identity,(obj.data.as_pointer(),key.value,key.mute))
                key.value=0;key.mute=True
            key=keys.key_blocks.get(chosen)
            if name in present and key:
                key.mute=False;key.value=1
                if pose=='mouthClose' and keys.key_blocks.get('jawOpen'):
                    jaw=keys.key_blocks['jawOpen'];jaw.mute=False;jaw.value=1
        context.view_layer.update();return dict(status='preview',pose=pose,key=chosen,objects=present)
