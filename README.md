# FacialForge

- AI assisted with the draft. The creator is responsible for final proofreading and prepared the table of contents.
- **v0.37.0 Public Beta** · [日本語](README/README.ja.md)
- Screenshots show the Japanese UI. The translated control names below include the on-screen labels where they help you find a button.

## Contents

- [Overview](#overview)
  - [What is Loopcut?](#what-is-loopcut)
    - [Why use Loopcut?](#why-use-loopcut)
  - [Capture a reference set with Unreal Engine MCP](#capture-a-reference-set-with-unreal-engine-mcp)
- [Installation](#installation)
- [Setup](#setup)
- [Workflow](#workflow)
  - [Capture MetaHuman references](#capture-metahuman-references)
  - [Capture your character's neutral face](#capture-your-characters-neutral-face)
  - [Generate and approve expression images](#generate-and-approve-expression-images)
  - [Sculpt and review expressions](#sculpt-and-review-expressions)
  - [Other features](#other-features)
- [License](#license)

## Overview

- FacialForge is a Blender and Loopcut add-on for creating **52 ARKit-compatible facial blend shapes**.
- Use Codex with Loopcut, or Codex and BlenderMCP with standard Blender.
- Use a MetaHuman expression set and neutral photos of your character to generate expression reference images.
- Review and approve those images. The sculpting agent uses them to deform your character's mesh.
- Inspect the result as a shape key in Blender.

![From left to right: MetaHuman reference, character Neutral, generated mouthFunnel image, and sculpted result in Blender](README/images/facialforge-overview.png)

### What is Loopcut?

- Loopcut is a Blender-based application with an AI agent built into the editor.
- FacialForge can send sculpting requests through the Codex connection configured in Loopcut. [Download Loopcut](https://loopcut.org/download) · [Loopcut README](https://github.com/Samffprice/loopcut#readme)

#### Why use Loopcut?

- Send prompts directly from the Blender interface while looking at your model.
- Send follow-up instructions from FacialForge while a sculpt is running. [Sending follow-up instructions](README/Features.md#prompt)
- The agent uses Loopcut's built-in tools to inspect the scene, edit meshes, and check the viewport without going through BlenderMCP.
- One goal of adding this route was to reduce token use by reducing exchanges between the agent and Blender.

> **Development benchmark**<br>
> After optimization, BlenderMCP used fewer input tokens and finished the sculpt faster in this test.

| Sculpting route | Uncached input tokens | Sculpt time |
|---|---:|---:|
| Loopcut | 88,311 | 7 min 24 sec |
| BlenderMCP | 43,841 | 4 min 34 sec |

- Each route sculpted `jawOpen` once using Astra 6.3 High, the same starting model, and the same five reference images.
- Times exclude the independent quality check. Results vary by expression and environment.
- Both routes are supported today. A future update may consolidate support around BlenderMCP.

### Capture a reference set with Unreal Engine MCP

- Unreal Engine 5.9's standard MCP tools can capture MetaHuman expressions from five angles.
- With a compatible reference set already on disk, you can generate images and sculpt blend shapes without opening Unreal Engine.

## Installation

1. Download `FacialForge-0.37.0.zip` from **Assets**. [GitHub Releases](https://github.com/hossan-tk9004/FacialForge/releases)
2. In Blender or Loopcut, open **Edit → Preferences → Add-ons**. Open the menu in the upper-right corner and choose **Install from Disk...** to select the ZIP.

   ![The Add-ons menu in Blender with Install from Disk visible](README/images/install.png)

3. Enable **FacialForge**. If you use both applications, install it in each one.
4. In the 3D Viewport, press **N** and choose **Facial Forge → Open Facial Forge**.

   ![Open Facial Forge and Reload Facial Forge in the 3D Viewport sidebar](README/images/open-facialforge.png)

- Windows regression tests were run on **Blender 5.1.1** and **Loopcut 5.2.2**.
- When upgrading from `loopcut_image_probe`, disable the old add-on and point FacialForge to your existing workspace.

## Setup

### ChatGPT plans and usage limits

- Sign in to Codex with your ChatGPT account.
- Check access to image generation and an Astra model for sculpting. Astra is available on eligible plans starting with Plus.
- Try one expression first. Consider Pro if you regularly sculpt many expressions and need a larger usage allowance.
- Images and instructions are sent through the execution route you select. [OpenAI's Codex and Astra access details](https://help.openai.com/en/articles/20001275-agentic-tools-in-chatgpt)

### Use Loopcut

- Sign in with ChatGPT in Loopcut's settings. [Loopcut connection guide](https://loopcut.org/integrations/chatgpt)
- In FacialForge, use the **Modeling Instructions** (Blenderへのモデリング指示) panel's **Execution Route** (実行先) menu to select **Loopcut標準Astra経路**.
- Check the Codex executable for image generation in **接続先 Codex**.

### Use standard Blender

1. Open **Blender 5.1 or later** alongside the [Blender Lab installation guide](https://www.blender.org/lab/mcp-server/#installation).
2. Drag **Drag and Drop into Blender**, outlined in orange below, from the web page into Blender to add the Blender Lab repository.
3. Drag the same button into Blender again to install the MCP add-on.

[<img src="README/images/blender-lab-drag-drop.png" width="540" alt="Blender Lab installation page with the Drag and Drop into Blender button outlined in orange">](https://www.blender.org/lab/mcp-server/#installation)

- In **Preferences → Add-ons**, open the MCP add-on's settings and start the connection in Blender.
- Install and register the MCP server separately on the Codex side. [Connection setup](README/Setup.md#connect-standard-blender)
- In FacialForge's **Execution Route** (実行先) menu, select **CODEXからBlenderMCP経路**.

### Set up Unreal Engine for reference capture

- Install **UE 5.9** through Epic Games Launcher. [Install Unreal Engine](https://dev.epicgames.com/documentation/unreal-engine/install-unreal-engine)
- In **Edit → Plugins**, enable **Unreal MCP** and the Python and Scene Capture tools. **All Toolsets** enables the standard toolsets together.
- Restart Unreal Editor and start the MCP server. [FacialForge connection setup](README/Setup.md#connect-unreal-engine) · [Epic Games Unreal MCP setup](https://dev.epicgames.com/documentation/unreal-engine/unreal-mcp-in-unreal-editor)

## Workflow

### Capture MetaHuman references

- Add a compatible MetaHuman to an empty UE project using Quixel Bridge.
- FacialForge looks under **Content → MetaHumans** (`/Game/MetaHumans`).
- **Save your work in Unreal Editor first.** Starting capture discards unsaved changes in the current level.
- Click **Generate New (UE)** (新しく生成（UE）). If there is one candidate, capture starts automatically. If there are multiple candidates, select one first.

![Generate New (UE) is to the right of Load in the MetaHuman reference set row](README/images/metahuman-capture.png)

- FacialForge sets up the character, cameras, and lighting. It captures 54 poses in all, including 52 expressions, Neutral, and one helper pose. [MetaHuman capture guide](README/MetaHuman.md)

### Capture your character's neutral face

1. Open your model in Blender or Loopcut and set its expression to neutral.
2. Select **Neutral** in FacialForge and choose the meshes to capture under **撮影対象メッシュ**.
3. Open **Front Preview** (正面プレビュー), adjust the framing, and click **Use This Framing** (この構図を使う).
4. Click **Capture Five Views in Blender** (Blenderで5方向撮影).

![The Neutral capture panel with the preview and capture controls and all five captured views](README/images/neutral-five-views.png)

- [Choose meshes and adjust framing](README/UserGuide.md#capture-neutral)

### Generate and approve expression images

- Choose **自動** or **手動** for Codex, or **dot経由** for Dot. [Set up Dot and stop image generation](README/Features.md#dot)
- These images show the sculpting agent how the expression should look on your character.
- Select an expression and click **Generate Missing Images for This Expression** (この表情の未生成画像を生成).
- Use **画像生成設定・バッチ操作** to generate multiple expressions in batches.
- Enable symmetry to mirror images from left to right and skip AI generation on the right side.
- Give feedback and regenerate any angle that needs work.
- Approve the images angle by angle, or click **Approve All Five Angles** (5アングルすべて承認) after reviewing them.

![mouthFunnel review with a MetaHuman reference above the generated character image at each angle](README/images/expression-review.png)

- [Generation, version history, and feedback](README/UserGuide.md#generate-and-approve-expression-images)

### Sculpt and review expressions

- In **Modeling Instructions** (Blenderへのモデリング指示), choose the meshes to deform and the primary mesh.
- Add instructions for all expressions or for the selected expression.
- Mirror an existing shape key to its matching expression to skip AI sculpting on the opposite side.
- Click **Start Sculpting in Blender** (Blenderで造形開始). Batch controls can sculpt all expressions or a checked subset.

![The single-expression sculpt button and its execution route](README/images/sculpt-start.png)

- After the independent quality check, use **Expression Preview** (表情プレビュー) to inspect the shape in Blender or Loopcut.

<img src="README/images/sculpt-review.png" width="360" alt="A three-quarter view of sculpted mouthFunnel in Blender">

- To refine the result, enter instructions and choose **Edit Current Shape** (現在のシェイプを修正) or **Rebuild from Neutral** (neutralから作り直し).
- To accept a revision, click **Apply Revised Shape** (修正版のシェイプを適応) and save the working `.blend` file. [Sculpt controls and revisions](README/UserGuide.md#sculpt-and-review-expressions) · [Saving and resuming](README/UserGuide.md#save-and-resume-jobs)

### Other features

- [Create eye and jaw joints and skin weights](README/Features.md#rig-the-eyes-and-jaw)
- [Review and save sculpting prompts](README/Features.md#write-and-export-sculpting-instructions)
- [Choose separate AI models for image generation and sculpting](README/Features.md#choose-ai-models)
  - Automatic mode uses the latest supported Sol at **Medium** for image generation and Astra at **High** for sculpting. You can select Astra **Medium** manually.
- [Duplicate a character's settings, approvals, and image history](README/Features.md#duplicate-a-character)
- [Ask Codex a question or send instructions to an active sculpt](README/Features.md#prompt)

## License

- FacialForge is licensed under **GPL-3.0-or-later**. [License](LICENSE)
- The bundled Blender Agent Skills are licensed under **MIT**. [License](vendor/blender-skills/LICENSE) · [Upstream details](vendor/blender-skills/UPSTREAM.json)
- Bundled Microsoft WebView2 components have their own [license](dot_webview/LICENSE.txt) and [notices](dot_webview/NOTICE.txt).
