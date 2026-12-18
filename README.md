# FacialForge

[日本語](README/README.ja.md)

**v0.36.0 Public Beta**

FacialForge is an add-on for Blender and Loopcut for capturing facial references, generating and reviewing expression images, and creating or refining facial shape keys.

## Install

1. Download the installable `FacialForge-<version>.zip` from the assets of a [GitHub release](https://github.com/hossan-tk9004/FacialForge/releases).
2. In Blender or Loopcut, open **Preferences → Add-ons → Install from Disk**, select the ZIP, and enable **FacialForge**.
3. Open the 3D View sidebar and select **Facial Forge → Open Facial Forge**.

ZIP installation and add-on reload were tested on Windows with Blender 5.1.1 and Loopcut (Blender 5.2.2).

## Get started

1. Open **Setting / 撮影・入力** and select a workspace. On first launch, FacialForge can create a default workspace under Documents.
2. Select the meshes to capture. Open the Neutral preview, set the framing, and capture the five views.
3. To generate expression images, supply a compatible reference set through its `manifest.json`. The reference set is provided separately.
4. Review and approve the generated images, then select the deformation meshes and start sculpting.

Loopcut sculpting uses its configured connection. Automated sculpting from standard Blender uses Codex with a connected BlenderMCP server. Generation and automated sculpting send selected images and instructions through the configured route and may consume account usage or credits.

FacialForge detects the local Codex executable when the workspace opens. If you install Codex while the workspace is open, use **再検出** (Detect again) in **Setting / 撮影・入力**.

## Capture a MetaHuman reference set

In Unreal Engine 5.9, import your MetaHumans and enable the standard MCP Python and Scene Capture tools. FacialForge reads the local HTTP endpoint from the `unreal-mcp` entry in your Codex MCP settings. Click **新しく生成（UE）** in **Setting / 撮影・入力** to start capture. If several MetaHumans are available, select the character to capture. FacialForge closes the current level and discards its unsaved changes. After capture, it reopens the last saved version of that level or opens a new blank level if the original was untitled. The 270 images go into a separate reference set in the workspace, which becomes active for the selected character after validation.

## Reference set format

Keep the source reference set in a separate folder from your target character's Neutral captures. Put `manifest.json` at the root of the reference set. It lists one `Neutral` pose and each expression you want to generate. Here is a manifest with one expression.

```json
{
  "angle_order": ["front", "left_45", "right_45", "left_90", "right_90"],
  "poses": [
    {"pose_id": "Neutral", "record": "poses/Neutral/pose.json"},
    {"pose_id": "jawOpen", "record": "poses/jawOpen/pose.json"}
  ]
}
```

Each `pose.json` contains an `arkit_coefficients` object and an `images` array with one entry for each of the five angles. Use `{}` for the Neutral coefficients. Each image entry contains `angle`, `path`, and the lowercase `sha256` hash of the PNG file. For example, the front entry for `jawOpen` is `{"angle":"front","path":"poses/jawOpen/front.png","sha256":"<hash of front.png>"}`. Add the other four entries to complete that record.

Resolve both `record` and image `path` from the directory containing `manifest.json`. Place the PNGs at `poses/<pose_id>/<angle>.png` so they also appear in the GUI preview. Left and right refer to the subject's own left and right. After preparing the set, select its `manifest.json` in **Setting / 撮影・入力**.

## Existing workspaces

Choose a character in **Setting / 撮影・入力**. New workspaces start with `default`. Use **＋新規キャラ** to create a character or select an existing folder with the same name. Each character stores its work in `<workspace>/<character>/outputs`. An existing legacy `<workspace>/outputs` is opened as `default`. The default reference set is `<workspace>/ARKit-FacialReferenceSet`, and each character can select a different set.

When upgrading from the old `loopcut_image_probe` add-on, disable it before enabling FacialForge. Select your existing workspace to load its settings, images, and interrupted jobs. Keep the associated working `.blend` available when resuming sculpting.

If the reference set's `manifest.json` is missing, FacialForge keeps your saved image selections, approvals, notes, and weights. If the original reference folder still contains the pose records and PNGs, use **参照セットの索引を復元** (Restore reference set index). If those files are unavailable, select a reference set in Settings to resume expression image generation.

## Preview and autosave

The front preview uses a temporary Blender scene. FacialForge removes it when the preview closes or before saving the working `.blend`. If Blender autosaves while the preview is open and then crashes, the recovery file may contain that temporary scene.

## Licenses

FacialForge is licensed under the GNU General Public License, version 3 or any later version (`GPL-3.0-or-later`). See the [project license](LICENSE).

The bundled Blender Agent Skills are licensed under MIT. See their [license](vendor/blender-skills/LICENSE) and [source revision](vendor/blender-skills/UPSTREAM.json).
