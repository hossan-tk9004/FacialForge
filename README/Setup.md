# Codex and MCP Setup

- [English README](../README.md) · [User Guide](UserGuide.md) · [日本語](Setup.ja.md)

## Connect Codex

1. Install Codex and sign in with your ChatGPT account. If you use the CLI, run `codex login`. [Codex authentication](https://developers.openai.com/codex/auth)
2. In FacialForge, check **Setting / 撮影・入力 → 接続先 Codex**. Click **Detect Again** (再検出) after installing Codex or moving the executable.
3. Reopen FacialForge to refresh the list of available models.

- To use Loopcut's built-in route, sign in with ChatGPT in Loopcut as well. [Loopcut connection guide](https://loopcut.org/integrations/chatgpt)

## Connect standard Blender

1. Start **Blender 5.1 or later** and open the [Blender Lab MCP installation guide](https://www.blender.org/lab/mcp-server/).
2. Under **Add-on**, drag **Drag and Drop into Blender** onto the Blender window. The first drop adds the Blender Lab repository. [See the button](images/blender-lab-drag-drop.png)
3. Drag the same button into Blender again to install the MCP add-on.
4. In the Blender instance with your working `.blend` open, go to **Preferences → Add-ons** and start the connection from the MCP add-on's settings.
5. Install and enable the MCP server in Codex separately. [Blender Lab server setup](https://www.blender.org/lab/mcp-server/) · [Codex MCP setup](https://developers.openai.com/codex/mcp)
6. In FacialForge, choose **CODEXからBlenderMCP経路** from **Execution Route** (実行先). If the connection fails, check the execution log.

![The execution route menu beside the batch sculpting buttons](images/sculpt-route.png)

- Blender Lab provides the `execute_blender_code` tool that FacialForge looks for. Full coverage from setup through sculpting is pending for this release. [Blender Lab tool list](https://projects.blender.org/lab/blender_mcp/src/branch/main/readme_tools.rst)
- Register the server in Codex under a name such as `blender`. Keep one enabled server whose name or executable name contains `blender`.

### Community server example

- Open `~/.codex/config.toml`, or `$CODEX_HOME/config.toml` if you use a custom Codex home.
- This community server example uses `uvx`. [Codex MCP settings](https://developers.openai.com/codex/mcp) · [MCP for Blender](https://github.com/ahujasid/mcp-for-blender#codex)

```toml
[mcp_servers.blender]
command = "uvx"
args = ["mcp-for-blender"]
```

- Run `codex mcp list` to verify the registration. If Blender cannot find `uvx`, use its full executable path in `command`.

## Connect Unreal Engine

1. Install UE 5.9 through Epic Games Launcher. [Epic Games installation guide](https://dev.epicgames.com/documentation/unreal-engine/install-unreal-engine)
2. Open your capture project and enable **Unreal MCP** in **Edit → Plugins**.
3. Enable the Python and Scene Capture tools. Use **All Toolsets** to enable the standard toolsets together.
4. Restart Unreal Editor.
5. Open **Edit → Editor Preferences → Agentic Workflows → Model Context Protocol**.
6. To start the server whenever the editor opens, enable **Auto Start Server**.

![Diagram showing where to enable Unreal MCP and check Auto Start Server](images/unreal-mcp-setup.png)

- [Epic Games Unreal MCP setup](https://dev.epicgames.com/documentation/unreal-engine/unreal-mcp-in-unreal-editor)

### Start from Cmd

- To start the server on demand, turn off **Auto Start Server** under **Model Context Protocol**.
- Enter the following command in Unreal Editor's **Cmd** field and press Enter.

```text
ModelContextProtocol.StartServer
```

- Keep Unreal Editor open and click **Generate New (UE)** (新しく生成（UE）) in FacialForge. [Epic Games manual startup instructions](https://dev.epicgames.com/documentation/unreal-engine/unreal-mcp-in-unreal-editor#check-auto-start)

### The endpoint FacialForge uses

- Register the local Unreal MCP HTTP endpoint in Codex under the name `unreal-mcp`. If you edit the settings file directly, match the URL path and port to Unreal's settings.

```toml
[mcp_servers.unreal-mcp]
url = "http://127.0.0.1:8000/mcp"
```

- FacialForge checks the connection when you click **Generate New (UE)**. [MetaHuman capture guide](MetaHuman.md)
