"""Pinned upstream knowledge, narrowed to Forge's fixed-topology facial workflow."""
import hashlib
import json
from pathlib import Path
import bpy

COMMIT='b1b21dfb73bc40b874ebf2aa12645931bfed3523'
ROOT=Path(__file__).with_name('vendor')/'blender-skills'
NAMES=('blender-core','blender-sculpting','blender-character-rigging','blender-asset-qa','blender-facial-shapekeys')
SECTIONS={'blender-core':['Rules'], 'blender-facial-shapekeys':['Shape key rules','Gotchas'],
          'blender-sculpting':['Professional workflow','Rules of thumb'],
          'blender-character-rigging':['Weight painting rules','Gotchas'],
          'blender-asset-qa':['Manual checks the script can\'t fully judge','Tuning']}
STAGES={'modelling':['blender-core','blender-facial-shapekeys','blender-sculpting'],
        'review':['blender-core','blender-asset-qa','blender-facial-shapekeys'],
        'rigging':['blender-core','blender-character-rigging','blender-asset-qa']}
POLICY='''Facial Forge専用の適用範囲:
以下は一般的な上流スキルから選んだ参考資料。今回の対象・ユーザー指示・Facial Forgeの実行契約を優先する。
リメッシュ、Dyntopo、Multires追加、頂点結合・削除、リトポ、全体スムーズ、変換適用、UV・材質変更は禁止。
参考資料中の該当する一般手順は実行しない。存在するShape Keyの座標だけを局所的に調整する。
ミラー・対称化・キー分割はAIで実行しない。Facial Forgeの固定転写だけを使う。
目・顎リグの作業時だけ、指定された骨・ウエイトの編集を許可。face_root_jntの変形ルートと指定骨名を保持し、Rigifyや汎用rootの無ウェイト規則を持ち込まない。
QAは新規に生じた破綻とNeutralからの意図的変形を区別。開口部・分離された眼球・光沢用メッシュを自動削除・結合しない。
記載されたCLI・スクリプトや他スキルを勝手に実行・追加読込せず、今回許可された経路とヘルパーだけを使う。
'''


def snapshot(enabled):
    if not enabled:return dict(enabled=False)
    docs={};hashes={}
    for name in NAMES:
        path=ROOT/'skills'/name/'SKILL.md';body=path.read_text(encoding='utf-8');hashes[name]=hashlib.sha256(path.read_bytes()).hexdigest()
        selected=[];active=False
        for line in body.splitlines():
            if line.startswith('## '):active=line[3:] in SECTIONS[name]
            if active:
                # Exclude general destructive and unrelated whole-body operations even inside useful sections.
                forbidden=('remesh','dyntopo','dynamic topology','multires','transform_apply','modifier_apply','apply rotation','apply before','symmetry','symmetr','mirror','triangulat','retopo','headless','script','auto-run','scale applied','real scale','mesh.normals','use_shape_key_edit_mode','base mesh / blockout','handoff','rigify')
                if not any(word in line.lower() for word in forbidden):selected.append(line)
        docs[name]='\n'.join(selected)[:6000]
        if name=='blender-sculpting':docs[name]+='\nFacial Forge用要約: 大きな輪郭・ボリュームを先に整え、次に筋肉や皮膚の連続性を扱い、細部は最後にする。マスク・対象領域を限定する考え方を使い、全体平滑化で表情を弱めない。'
    return dict(enabled=True,commit=COMMIT,repository='https://github.com/EL4CTEO/blender-skills',hashes=hashes,
                stages={stage:POLICY+'\n'+ '\n'.join('### '+name+'\n'+docs[name] for name in names) for stage,names in STAGES.items()})


def section(manifest,stage):
    bundle=manifest.get('blender_skills') or {}
    if not bundle.get('enabled'):return ''
    return '\n## Use Blender Skill — '+stage+' / '+bundle['commit']+'\n'+bundle['stages'][stage]


def inspect_deformation(folder):
    """Advisory Basis-relative metrics only; never weld, smooth or change mesh data."""
    from . import native_sculpt
    _,manifest,scene=native_sculpt.load_job(folder)
    result={}
    for name in manifest['deformation_targets']:
        obj=scene.objects[name];keys=obj.data.shape_keys;base=keys.reference_key;key=keys.key_blocks[manifest['shape_key']]
        world=obj.matrix_world;before=[world@v.co for v in base.data];after=[world@v.co for v in key.data]
        stretched=[];collapsed=[];flipped=[]
        for edge in obj.data.edges:
            a,b=edge.vertices;old=(before[a]-before[b]).length;new=(after[a]-after[b]).length
            if old>1e-10 and new/old>3:stretched.append(edge.index)
        for face in obj.data.polygons:
            ids=list(face.vertices)
            for i in range(1,len(ids)-1):
                a,b,c=ids[0],ids[i],ids[i+1]
                n=(before[b]-before[a]).cross(before[c]-before[a]);m=(after[b]-after[a]).cross(after[c]-after[a])
                if n.length<1e-12:continue
                if m.length<n.length*.02:collapsed.append(face.index);break
                if m.length>1e-12 and n.normalized().dot(m.normalized())<-.25:flipped.append(face.index);break
        result[name]=dict(edge_stretch_over_3=len(stretched),collapsed_faces=len(set(collapsed)),reversed_face_candidates=len(set(flipped)),
                          edge_ids=stretched[:20],collapsed_face_ids=collapsed[:20],reversed_face_ids=flipped[:20])
    return dict(advisory_only=True,note='意図的な強い変形でも検出される。自動修復・自動不合格にせず画像と意図を併せて判断する。自己交差・解剖の合否を保証しない。',objects=result)
