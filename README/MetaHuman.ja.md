# MetaHumanから表情集を作る

- [日本語README](README.ja.md) · [UEとMCPの準備](Setup.ja.md#unreal-engineを接続する) · [次の手順へ進む](UserGuide.ja.md#neutralを撮影する) · [English](MetaHuman.md)

## 1. MetaHumanを用意する

1. UE 5.9で空のプロジェクトを開きます。
2. Quixel Bridgeの **My MetaHumans** から対応キャラをダウンロードし、**Add** で追加します。[Epic GamesのQuixel Bridgeガイド](https://dev.epicgames.com/documentation/unreal-engine/quixel-bridge-plugin-for-unreal-engine)
3. コンテンツブラウザで **コンテンツ → MetaHumans → キャラ名 → Face** を開き、顔のメッシュを確認します。

![UE 5.9のコンテンツブラウザ。MetaHumansのBesフォルダを開いた例。FaceにBes_FaceMeshがあります](images/metahuman-browser.png)

- 画像は `Bes` の例です。別のキャラでは名前が変わります。
- FacialForgeは `/Game/MetaHumans` 以下のBlueprintと顔用スケルタルメッシュから候補を探します。共通素材の `Common` は対象外です。
- レベルにキャラを配置する必要はありません。

## 2. FacialForgeから撮影する

> **先にUEの作業を保存してください。** 撮影を開始すると現在のレベルを閉じ、未保存の変更を破棄します。

1. [Unreal MCPの準備](Setup.ja.md#unreal-engineを接続する)を済ませ、UEを開いたままにします。
2. FacialForgeの **Setting / 撮影・入力** で作業フォルダを指定します。
3. **MetaHuman表情セット → 新しく生成（UE）** を押します。

![MetaHuman表情セットの右端にある新しく生成（UE）ボタン](images/metahuman-capture.png)

| 見つかったキャラ | 次の操作 |
|---|---|
| 1体 | そのまま撮影が始まります。 |
| 2体以上 | 撮影するキャラを選び、**撮影開始** を押します。開始前なら **キャンセル** で戻れます。 |
| 0体 | **実行ログ** を確認し、取り込み先と顔のメッシュを見直します。 |

## 3. 撮影結果を確認する

- FacialForgeが一時レベルを用意し、正面・左右45度・左右90度を撮影します。
- 52表情、Neutral、補助ポーズ `jawOpen_mouthClose` の計54ポーズで、画像は **270枚** です。
- 撮影後は元のレベルを最後に保存した状態で開き直します。未保存の新規レベルだった場合は空レベルを開きます。
- 完了後、FacialForgeで表情を1つ選び、5方向のお手本が表示されることを確認します。
- 保存先は作業フォルダ直下の `ARKit-FacialReferenceSet` です。既存のセットがあれば別名で保存します。
- 以前のセットを使うときは、そのセットの `manifest.json` を指定し、**読み込み** を押します。
