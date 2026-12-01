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
    def apply(self,context,data):
        self.restore()
        pose=data['selected'];config=data['config'];targets=config['meshTargets'];scene=context.scene
        preferred=data['reviews'].get(pose,{}).get('revisionSource','')
        options=shape_revisions.inventory(scene,pose,targets,config.get('outputRoot')) if pose!='Neutral' else []
        chosen=shape_revisions.select_option(options,pose,preferred) if pose!='Neutral' else ''
        option=next((r for r in options if r['key']==chosen),None)
        if pose!='Neutral' and (not option or config['deformPrimary'] not in option['objects']):return dict(status='missing',pose=pose,key=chosen)
        facial=set(data['poses']);rows=shape_revisions.records(scene)
        for row in rows:facial.add(row['key'])
        if self.saved and self.scene!=scene.name:self.restore()
        self.scene=scene.name
        changed=[]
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
            if pose!='Neutral' and key:
                key.mute=False;key.value=1;changed.append(name)
                if pose=='mouthClose' and keys.key_blocks.get('jawOpen'):
                    jaw=keys.key_blocks['jawOpen'];jaw.mute=False;jaw.value=1
        context.view_layer.update();return dict(status='preview',pose=pose,key=chosen,objects=changed)
