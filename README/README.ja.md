# FacialForge

- 本文はAIで下書きし、制作者が最終校正を行います。目次は制作者が設定しました。
- **v0.37.0 Public Beta** · [English](../README.md)

## 目次

- [FacialForge概要](#facialforge概要)
  - [Loopcutとは](#loopcutとは)
    - [Loopcut経由で使う意図](#loopcut経由で使う意図)
  - [Unreal Engine MCPで元の表情集を作る](#unreal-engine-mcpで元の表情集を作る)
- [インストール方法](#インストール方法)
- [環境設定](#環境設定)
- [使い方](#使い方)
  - [MetaHumanから表情集を作る](#metahumanから表情集を作る)
  - [対象モデルのNeutralを撮影する](#対象モデルのneutralを撮影する)
  - [表情画像を生成・承認する](#表情画像を生成承認する)
  - [表情を造形し、結果を確認する](#表情を造形し結果を確認する)
  - [その他の便利な機能](#その他の便利な機能)
- [ライセンス](#ライセンス)

## FacialForge概要

- **ARKit対応の52表情のブレンドシェイプ**を作るBlender・Loopcut用アドオンです。
- LoopcutとCodex、または通常のBlenderとCodex／BlenderMCPを使います。
- MetaHumanの表情集をお手本に、対象キャラのNeutral画像から各表情の参考画像を生成します。
- 画像を確認・承認すると、造形AIが画像を参照してメッシュを変形します。
- 造形結果はBlenderのシェイプキーとして確認できます。

![mouthFunnelの制作例。MetaHumanのお手本と対象キャラのNeutralから参考画像を生成・承認し、造形したシェイプキーをBlenderで確認](images/facialforge-overview.png)

### Loopcutとは

- BlenderのシーンをAIで操作できる、Blenderベースのアプリです。
- FacialForgeはLoopcutで接続したCodexへ造形を依頼できます。
- [Loopcut公式ダウンロード](https://loopcut.org/download) · [Loopcut本体のREADME](https://github.com/Samffprice/loopcut#readme)

#### Loopcut経由で使う意図

- Blenderの画面でモデルを見ながら、AIに直接プロンプトを送れます。
- 造形中も、FacialForgeから「唇の厚みを保って」などの[追加指示](Features.ja.md#prompt)を送れます。
- AIはBlenderMCPを介さず、Loopcut内蔵のツールでBlenderを直接操作します。シーンを調べ、メッシュを編集し、ビューポートで結果を確認できます。
- AIとBlenderのやり取りを減らし、トークン消費を抑えることも導入の狙いです。

> **開発時の比較**<br>
> 最適化後の計測では、BlenderMCPのほうが入力トークンが少なく、造形も短時間で終わりました。

| 造形の実行先 | 入力トークン（キャッシュ分を除く） | 造形時間 |
|---|---:|---:|
| Loopcut | 88,311 | 7分24秒 |
| BlenderMCP | 43,841 | 4分34秒 |

- 同じモデルと5方向の画像を使い、Astra 6.3 Highで `jawOpen` を各1回造形した記録です。
- 独立品質チェックは含みません。結果は表情や実行環境によって変わります。
- 今後はLoopcut経由のサポートを終了し、BlenderMCPに一本化する可能性があります。現時点では両方の経路が使えます。

### Unreal Engine MCPで元の表情集を作る

- UE 5.9の標準MCPで、MetaHumanの表情を5方向ずつ撮影できます。
- 対応する表情集があれば、UEを起動せずに画像生成とブレンドシェイプの作成に進めます。

## インストール方法

1. [GitHub Releases](https://github.com/hossan-tk9004/FacialForge/releases) の **Assets** から `FacialForge-0.37.0.zip` を入手します。
2. BlenderまたはLoopcutで **Edit → Preferences → Add-ons** を開き、右上の **⌄ → Install from Disk...** からZIPを選びます。

   ![BlenderのAdd-ons画面。右上のメニューにあるInstall from Diskを選択](images/install.png)

3. **FacialForge** を有効にします。両方のアプリで使う場合は、それぞれに導入します。
4. 3Dビューで **N** を押し、**Facial Forge → Open Facial Forge** を選びます。

   ![3DビューのサイドバーにあるOpen Facial ForgeとReload Facial Forge](images/open-facialforge.png)

- WindowsのBlender **5.1.1** とLoopcut **5.2.2** で回帰テストを実施しています。
- 旧版 `loopcut_image_probe` から更新する場合は、旧版を無効にし、FacialForgeで既存の作業フォルダを指定します。

## 環境設定

### ChatGPTのプランと利用枠

- CodexにChatGPTアカウントでログインします。
- 画像生成と造形用のAstraが利用できるか確認します。対象プランではPlusからAstraを使えます。
- まず1表情を試します。多数の表情を繰り返し造形する場合は、利用枠に応じてProを検討します。
- 選択した実行経路に画像や指示が送信されます。[OpenAIのCodexとAstraの利用条件](https://help.openai.com/en/articles/20001275-agentic-tools-in-chatgpt)

### Loopcutで使う場合

- Loopcutの設定で **ChatGPTでサインイン** します。[Loopcutの接続ガイド](https://loopcut.org/integrations/chatgpt) · [Loopcut本体のREADME](https://github.com/Samffprice/loopcut#readme)
- FacialForgeの **Blenderへのモデリング指示 → 実行先** で **Loopcut標準Astra経路** を選びます。
- 画像生成に使うCodexは **接続先 Codex** で確認できます。

### 通常のBlenderで使う場合

1. **Blender 5.1以降** と [Blender Labの公式インストール手順](https://www.blender.org/lab/mcp-server/#installation) を並べて開きます。
2. **1回目** は、画像のオレンジ枠の **Drag and Drop into Blender** をBlenderの画面にドラッグ＆ドロップします。Blender Labリポジトリを追加します。
3. **2回目** は、同じボタンをもう一度ドロップします。Blender側のMCPアドオンをインストールします。

[<img src="images/blender-lab-drag-drop.png" width="540" alt="Blender LabのInstallationページ。Add-on欄のDrag and Drop into Blenderがオレンジ枠のボタンです">](https://www.blender.org/lab/mcp-server/#installation)

- Blenderの **Preferences → Add-ons** でMCPアドオンを確認し、設定から接続を開始します。
- Codex側にも別途MCPサーバーを導入・登録します。[設定の詳細](Setup.ja.md#通常のblenderで接続する)
- FacialForgeの **Blenderへのモデリング指示 → 実行先** で **CODEXからBlenderMCP経路** を選びます。

### Unreal Engineで表情集を撮影する場合

- Epic Games Launcherから **UE 5.9** をインストールします。[UEのインストール](https://dev.epicgames.com/documentation/unreal-engine/install-unreal-engine)
- **Edit → Plugins** で **Unreal MCP**、Python実行、Scene Captureを有効にします。まとめて有効にする場合は **All Toolsets** を使います。
- エディターを再起動し、MCPサーバーの起動を確認します。[Epic Games公式のUnreal MCP設定](https://dev.epicgames.com/documentation/unreal-engine/unreal-mcp-in-unreal-editor) · [FacialForgeのUE接続設定](Setup.ja.md#unreal-engineを接続する)

## 使い方

### MetaHumanから表情集を作る

- 空のUEプロジェクトにQuixel Bridgeから対応するMetaHumanを追加します。
- FacialForgeは **Content → MetaHumans**（`/Game/MetaHumans`）以下から撮影対象を探します。
- **撮影前にUEの作業を保存してください。** 撮影開始時に、現在のレベルの未保存変更が破棄されます。
- **MetaHuman表情セット → 新しく生成（UE）** を押します。1体なら自動で撮影を始めます。複数なら撮影するキャラを選びます。

![SettingのMetaHuman表情セット欄。読み込みの右にある新しく生成（UE）](images/metahuman-capture.png)

- 52表情、Neutral、補助ポーズの54ポーズを撮影します。キャラの配置、カメラ、ライトはFacialForgeが準備します。
- [MetaHumanの準備から撮影・読み込みまで](MetaHuman.ja.md)

### 対象モデルのNeutralを撮影する

1. BlenderまたはLoopcutで自分のモデルを開き、無表情にします。
2. FacialForgeで **Neutral** を選び、**撮影対象メッシュ** を指定します。
3. **正面プレビュー** で範囲と位置を調整し、**この構図を使う** を押します。
4. **Blenderで5方向撮影** を押します。

![Neutralの撮影画面。正面プレビューとBlenderで5方向撮影のボタン、読み込み済みの5方向の画像](images/neutral-five-views.png)

- [撮影するメッシュの選び方と正面プレビューの調整](UserGuide.ja.md#neutralを撮影する)

### 表情画像を生成・承認する

- **画像生成** で **自動**・**手動**（Codex）または **dot経由** を選びます。[Dotの初期設定と停止方法](Features.ja.md#dot)
- 対象キャラの表情画像を作り、造形AIに見た目のお手本を渡します。
- 表情一覧で作りたい表情を選び、**この表情の未生成画像を生成** を押します。
- 複数表情は **画像生成設定・バッチ操作** でまとめて生成できます。
- **左右対称** を使うと左表情の画像を右へ反転でき、右側のAI生成を省けます。
- 気になる方向はFeedbackを書いて再生成します。
- 問題のない画像は方向ごとに承認します。5方向とも確認できたら **5アングルすべて承認** を使います。

![mouthFunnelの承認画面。各方向の上にMetaHumanのお手本、下に対象キャラの生成画像が並びます](images/expression-review.png)

- [生成ボタン、履歴、Feedbackの使い分け](UserGuide.ja.md#表情画像を生成承認する)

### 表情を造形し、結果を確認する

- **Blenderへのモデリング指示** で変形対象メッシュと主変形メッシュを指定します。
- 追加の造形指示は、全表情共通と表情別に入力できます。
- 左右の対応表情はシェイプキーを反転転写できます。転写先のAI造形を省けます。
- **Blenderで造形開始** を押します。全表情やチェックした表情もまとめて造形できます。

![選択した表情の造形開始ボタンと実行先の表示](images/sculpt-start.png)

- 独立品質チェックの後、**表情プレビュー** でBlender・Loopcutの形状を確認します。

<img src="images/sculpt-review.png" width="360" alt="Blenderの3DビューでmouthFunnelを斜めから確認した例">

- 修正が必要なら、指示を入力して **現在のシェイプを修正** または **neutralから作り直し** を選びます。
- 修正候補を採用するときは **修正版のシェイプを適応** を押し、作業用 `.blend` を保存します。
- [造形ボタンと候補の扱い](UserGuide.ja.md#表情を造形し結果を確認する) · [保存後の整理と中断再開](UserGuide.ja.md#保存と中断再開)

### その他の便利な機能

- [便利な機能の操作ガイドを開く](Features.ja.md)
- [目・顎のジョイントとウエイトを作る](Features.ja.md#目と顎をジョイントで動かす)
- [表情別のプロンプトを確認・保存する](Features.ja.md#造形の指示を使い分ける)
- [画像生成とモデル編集のAIを選ぶ](Features.ja.md#画像生成とモデル編集のaiを選ぶ)
  - 自動では画像生成に最新の対応Sol **中**、モデル編集に最新の対応Astra **高** を使います。Astra **中** は手動で選べます。
- [キャラクターの設定・承認済み画像・履歴を複製する](Features.ja.md#キャラクターを複製する)
- [Codexへの個別相談と造形への追加指示](Features.ja.md#prompt)

## ライセンス

- FacialForge本体は **GPL-3.0-or-later** です。[本体のライセンス](../LICENSE)
- 同梱のBlender Agent Skillsは **MIT** です。[ライセンス](../vendor/blender-skills/LICENSE) · [取り込み元](../vendor/blender-skills/UPSTREAM.json)
- 同梱のMicrosoft WebView2コンポーネントの[ライセンス](../dot_webview/LICENSE.txt)と[通知事項](../dot_webview/NOTICE.txt)を参照してください。
