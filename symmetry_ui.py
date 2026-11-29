"""Small symmetry-test controls, deliberately separate from the final review GUI."""
import json
from pathlib import Path
import bpy
from . import symmetry_core


class FF_OT_symmetry(bpy.types.Operator):
    bl_idname = 'image_probe.symmetry'
    bl_label = '左表情から右表情の5方向を作成（AIなし）'
    operation: bpy.props.EnumProperty(items=[('CREATE', 'Create', ''), ('CHECK', 'Check', ''),
                                           ('LEFT', 'Left source', ''), ('RIGHT', 'Right result', '')])

    def execute(self, context):
        from . import core, show_image
        p = context.window_manager.loopcut_image_probe
        try:
            if p.running:
                raise ValueError('生成処理の完了後に実行してください')
            root = Path(bpy.path.abspath(p.output_root))
            if self.operation == 'CREATE':
                if not p.symmetry_enabled:
                    raise ValueError('左右対称モードをONにしてください')
                anchor = p.symmetry_anchor or p.regeneration_source_report
                if not anchor:
                    raise ValueError('基準にする左表情の生成レポートを指定してください')
                anchor = bpy.path.abspath(anchor)
                pose = (json.loads(Path(anchor).read_text(encoding='utf-8')).get('context') or {}).get('pose_id', '')
                manifest = json.loads((Path(bpy.path.abspath(p.reference_root)) / 'manifest.json').read_text(encoding='utf-8'))
                poses = {r['pose_id'] for r in manifest['poses']}
                if not pose.endswith('Left') or pose not in poses or pose[:-4] + 'Right' not in poses:
                    raise ValueError('元セットに左右ペアがある左表情を指定してください')
                path, report = symmetry_core.create_set(root, anchor, core.saved_image_reports)
                p.symmetry_report = str(path)
                p.symmetry_anchor = anchor
                p.symmetry_status = report['target_pose'] + ' / 5方向作成済み・未承認'
                show_image(report['images']['front']['path'])
            else:
                report, stale = symmetry_core.check_set(bpy.path.abspath(p.symmetry_report), root, core.saved_image_reports)
                p.symmetry_status = ('元画像更新・右側は再作成／再レビューが必要: ' + ', '.join(stale)
                                     if stale else '5方向の反転・元画像の対応を確認済み／見た目は未承認')
                if self.operation in ('LEFT', 'RIGHT'):
                    item = report['images'][p.symmetry_angle]
                    show_image(item['snapshot'] if self.operation == 'LEFT' else item['path'])
            self.report({'INFO'}, p.symmetry_status)
            return {'FINISHED'}
        except Exception as exc:
            p.symmetry_status = '対称テストエラー: ' + str(exc)
            self.report({'ERROR'}, p.symmetry_status)
            return {'CANCELLED'}


CLASSES = (FF_OT_symmetry,)


def attach_properties(cls):
    cls.__annotations__.update({
        'symmetry_enabled': bpy.props.BoolProperty(name='左右対称モード（反転テスト）', default=False),
        'symmetry_anchor': bpy.props.StringProperty(name='左表情の基準レポート', subtype='FILE_PATH'),
        'symmetry_report': bpy.props.StringProperty(name='反転セット記録', subtype='FILE_PATH'),
        'symmetry_status': bpy.props.StringProperty(),
        'symmetry_angle': bpy.props.EnumProperty(name='右表情のアングル',
            items=[(a, a, '被写体基準') for a in symmetry_core.VIEW_MAP]),
    })
