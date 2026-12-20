# Codex・MCPの接続設定

- [日本語README](README.ja.md) · [操作ガイド](UserGuide.ja.md) · [English](Setup.md)

## Codexを接続する

1. Codexを導入し、ChatGPTアカウントでログインします。CLIを使う場合は `codex login` を実行します。[Codexの認証ガイド](https://developers.openai.com/codex/auth)
2. FacialForgeの **Setting / 撮影・入力 → 接続先 Codex** を確認します。インストール直後や場所を変更したときは **再検出** を押します。
3. 利用可能なモデル一覧を取得し直すには、FacialForgeを開き直します。

- Loopcutの標準経路を使う場合は、Loopcut側の設定でもChatGPTでサインインします。[Loopcutの接続手順](https://loopcut.org/integrations/chatgpt)

## 通常のBlenderで接続する

1. **Blender 5.1以降** を起動し、ブラウザーで [Blender Lab公式ページ](https://www.blender.org/lab/mcp-server/) を開きます。
2. **Add-on** の **Drag and Drop into Blender** をBlenderの画面にドロップします。1回目でBlender Labリポジトリを追加します。[ボタンの位置を見る](images/blender-lab-drag-drop.png)
3. 同じボタンを再度ドロップし、Blender側のMCPアドオンをインストールします。
4. 作業用 `.blend` を開いているBlenderで **Preferences → Add-ons** を開き、MCPアドオンの設定から接続を開始します。
5. Codexが起動するMCPサーバーを別途導入し、CodexのMCP設定で有効にします。[Blender Labのサーバー導入案内](https://www.blender.org/lab/mcp-server/) · [CodexのMCP設定](https://developers.openai.com/codex/mcp)
6. FacialForgeの **Blenderへのモデリング指示 → 実行先** で **CODEXからBlenderMCP経路** を選びます。接続に失敗した場合は **実行ログ** を確認します。

![全表情の造形を開始の左にある実行先メニューでBlenderMCPを選んだ状態](images/sculpt-route.png)

- Blender Labのサーバーは、FacialForgeが探す `execute_blender_code` を提供します。このリリースでの接続から造形までの通し検証は今後行います。[Blender Labのツール一覧](https://projects.blender.org/lab/blender_mcp/src/branch/main/readme_tools.rst)
- Codexでは `blender` などの名前で登録します。名前または起動コマンド名に `blender` を含む有効なサーバーは1つにします。

### コミュニティ版を使う場合の設定例

- `~/.codex/config.toml` を開きます。Codexのホームを変更している場合は `$CODEX_HOME/config.toml` を使います。
- 以下は `uvx` を使うコミュニティ版の設定です。[CodexのMCP設定](https://developers.openai.com/codex/mcp) · [MCP for BlenderのCodex設定](https://github.com/ahujasid/mcp-for-blender#codex)

```toml
[mcp_servers.blender]
command = "uvx"
args = ["mcp-for-blender"]
```

- 登録は `codex mcp list` で確認できます。Blenderから `uvx` を起動できない場合は、`command` に実行ファイルのフルパスを指定します。

## Unreal Engineを接続する

1. Epic Games LauncherでUE 5.9をインストールします。[Epic Gamesのインストール手順](https://dev.epicgames.com/documentation/unreal-engine/install-unreal-engine)
2. 撮影用プロジェクトで **編集 → プラグイン** を開き、**Unreal MCP** を検索して有効にします。
3. Python実行とScene Captureに必要なツールを有効にします。標準ツールをまとめて使う場合は **All Toolsets** を有効にします。
4. エディターを再起動します。
5. **編集 → エディタの環境設定 → Agentic Workflows → Model Context Protocol** を開きます。
6. 自動起動を使う場合は **Auto Start Server** がオンになっていることを確認します。

![UEの設定場所を示す案内図。プラグインを有効にして再起動し、エディタの環境設定で自動起動を確認](images/unreal-mcp-setup.png)

- [Epic GamesのUnreal MCP設定手順](https://dev.epicgames.com/documentation/unreal-engine/unreal-mcp-in-unreal-editor)

### cmdから起動する

- 必要なときだけ起動する場合は、**Model Context Protocol** の **Auto Start Server** をオフにします。
- Unreal Editor内の **Cmd** 欄に次のコマンドを入力し、Enterキーを押します。

```text
ModelContextProtocol.StartServer
```

- 起動後はUnreal Editorを開いたまま、FacialForgeで **新しく生成（UE）** を押します。[Epic Gamesの手動起動手順](https://dev.epicgames.com/documentation/unreal-engine/unreal-mcp-in-unreal-editor#check-auto-start)

### FacialForgeが参照する接続先

- Codexの設定で `unreal-mcp` という名前のMCPサーバーを追加し、UnrealのローカルHTTP接続先を指定します。設定画面から追加できる場合も、同じ名前を使います。ファイルを直接編集するときは、以下のポート・パスをUnrealの設定に合わせてください。

```toml
[mcp_servers.unreal-mcp]
url = "http://127.0.0.1:8000/mcp"
```

- 接続はFacialForgeで **新しく生成（UE）** を押したときに確認されます。[MetaHuman撮影の手順](MetaHuman.ja.md)
