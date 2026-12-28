"""Grounded modeling guidance, with explicit limits on source access and assessment."""
SOURCES = [{'title': 'Cleveland Clinic — Facial Muscles',
  'url': 'https://my.clevelandclinic.org/health/body/21672-facial-muscles',
  'access': 'Public overview and anatomy text checked.'},
 {'title': 'TeachMeAnatomy — The Muscles of Facial Expression',
  'url': 'https://teachmeanatomy.info/head/muscles/facial-expression/',
  'access': 'Public article checked; members-only content not accessed.'},
 {'title': 'Plastic Surgery Key — Facial Nerve and Muscle Anatomy',
  'url': 'https://plasticsurgerykey.com/facial-nerve-and-muscle-anatomy/',
  'access': 'Publicly visible chapter excerpt checked; restricted remainder not accessed.'},
 {'title': 'NCBI — Anatomy, Head and Neck: Facial Muscles',
  'url': 'https://www.ncbi.nlm.nih.gov/books/NBK493209/',
  'access': 'Public article checked through the /sites/books/ URL; direct URL may show a browser check.'},
 {'title': 'Paul Ekman Group — Facial Action Coding System',
  'url': 'https://www.paulekman.com/facial-action-coding-system/',
  'access': 'Public FACS overview checked; paid manual and training not accessed.'},
 {'title': 'Donato et al. — Classifying Facial Actions',
  'url': 'https://pmc.ncbi.nlm.nih.gov/articles/PMC3008166/',
  'access': 'Public research article checked; facial-action classification reference, not an ARKit mapping '
            'specification.'},
 {'title': 'NCBI — Table 1. Facial Expression Muscles',
  'url': 'https://www.ncbi.nlm.nih.gov/sites/books/NBK603755/table/article-156219.table1/',
  'access': 'Public muscle origin, insertion and action table checked.'}]


def prompt_section(manual_review=False):
    links = '\n'.join('- ' + s['title'] + ': ' + s['url'] + ' (' + s['access'] + ')' for s in SOURCES)
    text = '''## 顔面解剖に基づく造形・検査契約

以下の7資料を造形の前提とする。取得できた公開範囲のみを参照し、未取得の本文・有料マニュアル・講座を読んだと主張しない。
資料の基本原則: 表情筋による軟部組織の変化と、咀嚼筋等による下顎の運動を区別する。
開口は顎関節の回転と並進を伴う。表情筋は部位ごとに異なる作用を持ち、協調して表情を作る。

これを本プロジェクトでは次の確認手順に適用する:
1. 編集前に、対象表情の作用・牽引方向、骨格運動と軟部組織の追従、Neutralを保つ領域を説明する。
   筋の起始・停止・作用を確認する。FACSは観察可能な顔面運動をAUで記述する枠組みとして使う。
   ARKitの各項目を単一の筋肉やFACSのAUと一対一に同一視せず、分類研究を造形の正解データと同一視しない。
2. jawOpenでは下顎の回転・並進を考慮し、顔を単純に縦へ伸ばさない。
   下の歯は下顎に追従し、上の歯と頭部は保つ。同一メッシュの上下歯は領域を分けて扱う。
   唇・口角・頬・顎の追従を滑らかにし、厚み・体積とキャラクターの特徴を保つ。
   目・眉・鼻・額に意図しない笑い・目閉じ・緊張を追加しない。
3. 画像の高優先度・高厳密さでも破綻した解剖や自己交差を正当化しない。
   多方向の矛盾は重み・表情メモで解決し、残る妥協を記録する。
   補助メッシュの追従と衝突回避はユーザーの追加指示に従う。
4. 造形後、Neutralと強度0.25/0.5/0.75/1を正面・斜め・側面で確認する。
   顎運動、唇の厚み、口角と頬の連続性、歯・唇の貫通、反転面・自己交差、
   眼周辺と光沢メッシュの干渉、保持領域の不要な変形を検査する。
5. 各項目を pass / needs_review / not_assessed で報告し、方法・画像や数値の根拠・
   逸脱と修正内容を添える。単なる幾何指標だけで解剖学的に正しいと認定しない。
   読み取り専用テストでは造形後検査はすべてnot_assessedとし、検査計画だけを返す。

資料とアクセス範囲:
''' + links + '\n'
    if manual_review:
        text = text.replace('4. 造形後、Neutralと強度0.25/0.5/0.75/1を正面・斜め・側面で確認する。',
                            '4. 造形後の多方向・中間強度の視覚的検査はユーザーがBlenderのShape Keysで行う。画像出力や全角度検査を自動処理の完了条件にしない。')
        text += '\n自動処理では可能な幾何検査を行い、視覚確認が必要な項目はnot_assessedと簡潔に報告する。\n'
    return text


EXPRESSION_GUIDANCE = {
    'jawOpen': (
        '左右の顎関節付近を目安に、開口量に応じた回転と並進で下顎を動かす。'
        '顎先・左右の下顎体と下顎角・下歯は、一体の骨格に支えられた動きとして揃える。'
        '同一メッシュでも上下の歯を区別し、上歯と頭部を保ち、顔全体を縦に伸ばさない。'
        '下唇と口角は厚みを保って追従させ、頬と顎下は別の軟部組織として滑らかにつなぐ。'
        '顎下から首へ変位を徐々に減らし、首に向かって急に止まる境界や、顎先だけが垂れる形を避ける。'
    ),
    'jawOpen_mouthClose': (
        '差分からmouthCloseを作るため、同じキャラクターのjawOpenがあればその下顎と下歯の動きを維持する。'
        '口を閉じる動きは主に唇で作り、唇の厚みと口角の連続性を保つ。'
    ),
    'mouthPucker': (
        '上下唇を中央へ寄せて前方へ突出させ、口角を内側へ。唇の厚みと丸みを保ち、中央の尖り・潰れを避ける。'
        '開口量は参照と指示に従い、下顎の移動は必要最小限にする。'
    ),
    'mouthFunnel': (
        '上下唇を前方へ突出させながら、丸みのある開口を作る。上下の開口縁と唇の厚み、内外の連続性を保ち、'
        '口角から頬への急な折れを避ける。開口量は参照と指示に従う。'
    ),
}


def expression_prompt(pose, *, image_free=False):
    common = (
        '## 表情の造形方針\n'
        '関節の動きと軟部組織の追従を区別する。'
        '表情と無関係な領域はNeutralを保つ。歯・唇や補助メッシュの意図しない貫通を避ける。\n'
    )
    if image_free:
        return common + '指定された修正モードと個別修正指示を優先し、編集は指定された範囲に限る。\n'
    guidance = EXPRESSION_GUIDANCE.get(pose)
    precedence = '以下は既定の造形方針。承認済みの参照設定・表情メモ・ユーザーの追加指示を優先する。\n'
    return common + (precedence + guidance + '\n' if guidance else '')


def job_prompt(manifest):
    saved = (manifest.get('anatomy') or {}).get('instructions')
    if saved:
        return saved
    profile = manifest['reference_profile']
    return expression_prompt(profile['pose_id'], image_free=bool(profile.get('shape_revision')))


def contract(manual_review=False, *, pose=None, image_free=False):
    instructions = (prompt_section(manual_review=manual_review) if pose is None
                    else expression_prompt(pose, image_free=image_free))
    return {'schema_version': 1, 'sources': SOURCES, 'instructions': instructions,
            'assessment_states': ['pass', 'needs_review', 'not_assessed'],
            'automatic_anatomy_certification': False}
