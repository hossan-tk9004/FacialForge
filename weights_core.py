"""Validated reference weights; no Blender/AI access or mesh edits."""
import hashlib
import json
from pathlib import Path

ANGLES = ('front', 'left_45', 'right_45', 'left_90', 'right_90')
DEFAULTS = {'front': (100, 100), 'left_45': (25, 25), 'right_45': (25, 25),
            'left_90': (50, 50), 'right_90': (50, 50)}
DEFAULT_MEMO = '口の開きと下顎の変化を作る。目・眉・鼻・額はNeutralを維持する。各方向の矛盾した形状を無理に同時再現せず、参照の優先度と形状の厳密さに従って判断する。'
RULES = {
    'priority': '0は参照しない。正の値は有効アングル間の相対優先度。normalized_priorityは正の値の合計で割った比率。',
    'shape_strictness': '0は印象・要点のみ、100は形状一致を最大限重視する。正規化しない。数値は造形指示であり、幾何学的な一致率や誤差閾値ではない。',
    'constraints': 'Neutral維持、対象の指定、破綻しない立体構造を守る。厳密さ100でも不整合な画像を無理に立体化しない。',
    'memo_precedence': '表情全体メモをアングル別メモより優先する。ユーザーの造形追加指示と条件が矛盾した場合は説明し確認する。',
    'scope': '数値は参照の優先度と厳密さ。効果の確認には同じ画像・Neutral・撮影条件で実際の造形比較が必要。',
}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_approval(path):
    path = Path(path).resolve(strict=True)
    approval = json.loads(path.read_text(encoding='utf-8'))
    if approval.get('review_state') != 'approved' or set(approval.get('views', {})) != set(ANGLES):
        raise ValueError('承認済みの5方向セットを指定してください')
    for angle, view in approval['views'].items():
        if sha(view['image']) != view['sha256']:
            raise ValueError('承認済み画像が変更されています。再レビューが必要: ' + angle)
    return path, approval


def make_profile(approval_path, settings, expression_memo):
    path, approval = read_approval(approval_path)
    if set(settings) != set(ANGLES):
        raise ValueError('5方向の設定を重複なく指定してください')
    for angle, row in settings.items():
        for key in ('priority', 'shape_strictness'):
            value = row.get(key)
            if type(value) is not int or not 0 <= value <= 100:
                raise ValueError(angle + '/' + key + ' は0～100の整数にしてください')
        if not isinstance(row.get('memo'), str):
            raise ValueError('アングルメモが不正です')
    if not isinstance(expression_memo, str):
        raise ValueError('表情メモが不正です')
    total = sum(r['priority'] for r in settings.values())
    if not total:
        raise ValueError('優先度が正のアングルを1つ以上指定してください')
    return {'schema_version': 1, 'pose_id': approval['pose_id'], 'review_state': 'approved',
            'approval_path': str(path), 'approval_sha256': sha(path),
            'expression_memo': expression_memo, 'semantics': dict(RULES),
            'views': {angle: {**settings[angle], 'enabled': settings[angle]['priority'] > 0,
                             'normalized_priority': settings[angle]['priority'] / total,
                             'image': approval['views'][angle]['image'],
                             'image_sha256': approval['views'][angle]['sha256']}
                      for angle in ANGLES}}


def load_profile(path):
    profile = json.loads(Path(path).read_text(encoding='utf-8'))
    if profile.get('schema_version') != 1 or set(profile.get('views', {})) != set(ANGLES):
        raise ValueError('重み設定ファイルの形式が不正です')
    if sha(profile['approval_path']) != profile['approval_sha256']:
        raise ValueError('画像セットの承認記録が変更されています')
    settings = {angle: {key: row[key] for key in ('priority', 'shape_strictness', 'memo')}
                for angle, row in profile['views'].items()}
    expected = make_profile(profile['approval_path'], settings, profile['expression_memo'])
    if profile != expected:
        raise ValueError('画像・重み・正規化した比率の記録が一致しません')
    return profile


def prompt_section(profile):
    if profile.get('shape_revision'):
        return ('## 既存シェイプの個別修正\n表情ID: '+profile['pose_id']+'\n修正元: '+profile['shape_revision']['source_key']+
                '\n反対側から再ミラーせず、指定された修正モードと個別修正プロンプトに従う。画像・角度ウエイトは使用しない。\n表情メモ: '+profile.get('expression_memo',''))
    if profile.get('modeling_symmetry'):
        return '左右対称造形のため画像・アングル別ウエイトは使用しない。反転元シェイプの変位を使用する。'
    rows = ['## 承認済み表情とアングル別の参照設定', '',
            '表情ID: ' + profile['pose_id'], '承認記録: ' + profile['approval_path'], '',
            '### 表情全体メモ（各アングルのメモより優先）', '', profile['expression_memo'], '',
            'ウエイトは優先度と形状の厳密さの両方へ同じ数値を適用する。',
            '| アングル | 使用 | ウエイト | 有効画像内の比率 |',
            '|---|---|---:|---:|']
    for angle in ANGLES:
        v = profile['views'][angle]
        rows.append(f"| {angle} | {'参照する' if v['enabled'] else '参照しない'} | {v['priority']} | {v['normalized_priority']:.8f} |")
    for angle in ANGLES:
        v = profile['views'][angle]
        rows.extend(['', '### ' + angle, '画像: ' + v['image'], '画像SHA256: ' + v['image_sha256'],
                     'アングルメモ（原文）:', v['memo']])
        if not v['enabled']:
            rows.append('優先度0のため、この画像から形状・印象を参照しない。')
    rows.extend(['', '### 数値と条件の解釈', *['- ' + value for value in RULES.values()], ''])
    return '\n'.join(rows)
