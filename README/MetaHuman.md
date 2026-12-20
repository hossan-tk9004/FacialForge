# Capture a MetaHuman Reference Set

- [English README](../README.md) · [Unreal MCP setup](Setup.md#connect-unreal-engine) · [Next step](UserGuide.md#capture-neutral) · [日本語](MetaHuman.ja.md)

## 1. Prepare a MetaHuman

1. Open a blank UE 5.9 project.
2. In Quixel Bridge, download a compatible character from **My MetaHumans** and click **Add**. [Epic Games Quixel Bridge guide](https://dev.epicgames.com/documentation/unreal-engine/quixel-bridge-plugin-for-unreal-engine)
3. In the Content Browser, go to **Content → MetaHumans → your character → Face** and locate the face mesh.

![Bes_FaceMesh in the Face folder under MetaHumans in the UE Content Browser](images/metahuman-browser.png)

- The screenshot shows `Bes`. The folder and asset names vary by character.
- FacialForge searches under `/Game/MetaHumans` for character Blueprints and face skeletal meshes. It excludes the shared `Common` folder.
- There is no need to place the character in the level.

## 2. Start capture from FacialForge

> **Save your work in Unreal Editor first.** Starting capture closes the current level and discards unsaved changes.

1. Complete the [Unreal MCP setup](Setup.md#connect-unreal-engine) and keep UE open.
2. In FacialForge, set the workspace under **Setting / 撮影・入力**.
3. In the MetaHuman reference set row, click **Generate New (UE)** (新しく生成（UE）).

![Generate New (UE) at the right end of the MetaHuman reference set row](images/metahuman-capture.png)

| Candidates found | What to do |
|---|---|
| One | Capture starts automatically. |
| Two or more | Select a character and click **Start Capture** (撮影開始). Click **Cancel** (キャンセル) to return before capture starts. |
| None | Check the execution log, the import location, and the face mesh. |

## 3. Check the captured set

- FacialForge creates a temporary level and captures front, left and right 45°, and left and right 90° views.
- The set contains **270 images** across 54 poses: 52 expressions, Neutral, and the helper pose `jawOpen_mouthClose`.
- When capture finishes, FacialForge reopens the last saved version of the original level. If the original level was new and unsaved, it opens an empty level.
- Select an expression in FacialForge and check that its five reference views appear.
- The set goes in `ARKit-FacialReferenceSet` at the workspace root. If that folder already exists, FacialForge saves the new set under a different name.
- To reuse a previous set, select its `manifest.json` and click **Load** (読み込み).
