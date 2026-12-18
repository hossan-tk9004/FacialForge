# FacialForge

**v0.36.0 Public Beta**

[English](../README.md)

FacialForgeは、顔の参照画像の撮影、表情画像の生成とレビュー、顔のシェイプキーの作成と修正を行うBlender・Loopcut用アドオンです。

## インストール

1. [GitHub Releases](https://github.com/hossan-tk9004/FacialForge/releases) のリリースに添付されたインストール用 `FacialForge-<version>.zip` をダウンロードします。
2. BlenderまたはLoopcutの **Preferences → Add-ons → Install from Disk** でZIPを選択し、**FacialForge** を有効にします。
3. 3Dビューのサイドバーから **Facial Forge → Open Facial Forge** を押します。

WindowsのBlender 5.1.1とLoopcut（Blender 5.2.2）で、ZIPからのインストールとアドオンの再読み込みを確認しています。

## 使いはじめる

1. **Setting / 撮影・入力** で作業フォルダを選びます。初回起動時には、ドキュメントに既定の作業フォルダを作成できます。
2. 撮影するメッシュを選びます。Neutralの正面プレビューで構図を調整し、5方向を撮影します。
3. 表情画像を生成するときは、別途用意した対応参照セットの `manifest.json` を指定します。
4. 生成した画像を確認・承認し、変形対象メッシュを選んで造形を開始します。

Loopcutで造形するときは、Loopcutの接続設定を使います。通常のBlenderから自動造形する場合は、Codexと接続済みのBlenderMCPサーバーが必要です。画像生成や自動造形を実行すると、選択した画像や指示が設定した経路へ送られ、利用枠やクレジットを消費する場合があります。

Codexの実行ファイルは、FacialForgeを開くと自動検出します。FacialForgeを開いたままCodexをインストールした場合は、**Setting / 撮影・入力** の **再検出** を押してください。

## MetaHumanの表情セットを撮影する

Unreal Engine 5.9にMetaHumanをインポートし、標準MCPのPythonとScene Captureを有効にします。FacialForgeはCodexのMCP設定にある `unreal-mcp` のローカルHTTP接続先を使います。**Setting / 撮影・入力** の **新しく生成（UE）** を押します。候補が複数ある場合は、撮影するMetaHumanを選びます。撮影開始時に現在のレベルを閉じ、未保存の変更を破棄して撮影を開始します。撮影後は元のレベルの最終保存状態を開きます。一度も保存したことがないレベルの場合は、新しい空レベルを開きます。検証に通った270枚は作業フォルダ内の新しいセットに保存され、選択中のキャラに読み込まれます。

## 参照セットの形式

元の表情参照セットと、対象キャラクターのNeutral撮影画像は別のフォルダに置きます。参照セット直下に `manifest.json` を作り、`Neutral` と生成したい表情を登録します。以下は `jawOpen` だけを生成する場合の例です。

```json
{
  "angle_order": ["front", "left_45", "right_45", "left_90", "right_90"],
  "poses": [
    {"pose_id": "Neutral", "record": "poses/Neutral/pose.json"},
    {"pose_id": "jawOpen", "record": "poses/jawOpen/pose.json"}
  ]
}
```

各 `pose.json` に、表情係数の `arkit_coefficients` と、5方向分の `images` を記載します。Neutralの表情係数は `{}` にします。画像ごとに `angle`、`path`、PNGファイルのSHA-256ハッシュを小文字で記載した `sha256` を指定します。たとえば `jawOpen` の正面なら `{"angle":"front","path":"poses/jawOpen/front.png","sha256":"<front.pngのハッシュ>"}` です。同じ形式で残り4方向を追加します。

`record` と画像の `path` は、どちらも `manifest.json` のあるフォルダからの相対パスです。GUIの参照プレビューにも表示するため、PNGは `poses/<pose_id>/<angle>.png` に配置します。左右は撮影対象本人から見た方向です。セットを用意したら **Setting / 撮影・入力** で `manifest.json` を指定します。

## 既存の作業フォルダ

**Setting / 撮影・入力** でキャラを選択します。新しい作業フォルダでは `default` から始まります。**＋新規キャラ** でキャラを作り、同名フォルダがあればそのフォルダを選択します。作業データは `＜作業フォルダ＞/＜キャラ名＞/outputs` に保存します。旧構成の `＜作業フォルダ＞/outputs` は `default` として開きます。標準の参照セットは作業フォルダ直下の `ARKit-FacialReferenceSet` で、キャラごとに別の参照セットも指定できます。

旧アドオン `loopcut_image_probe` から更新する場合は、旧版を無効化してからFacialForgeを有効にします。既存の作業フォルダを指定すると、設定・画像・中断ジョブを読み込めます。造形を再開するには、対応する作業用 `.blend` も保持してください。

参照セットの `manifest.json` が見つからない場合も、採用画像の選択、承認、メモ、ウエイトを保持します。元のフォルダに表情記録とPNGが揃っていれば、**参照セットの索引を復元**を使えます。元のファイルが揃わない場合は、設定から参照セットを指定し直してください。

## プレビューと自動保存

正面プレビューには一時シーンを使い、プレビューを閉じたときや作業用 `.blend` の保存前に削除します。プレビュー中にBlenderの自動保存が実行された後にクラッシュした場合、復旧ファイルに一時シーンが含まれることがあります。

## ライセンス

FacialForge本体は、GNU General Public Licenseのバージョン3またはそれ以降（`GPL-3.0-or-later`）で配布します。[本体のライセンス全文](../LICENSE)を参照してください。

同梱するBlender Agent SkillsはMITライセンスです。[ライセンス全文](../vendor/blender-skills/LICENSE)と[取り込み元](../vendor/blender-skills/UPSTREAM.json)を参照してください。
