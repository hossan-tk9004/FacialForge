# FacialForge User Guide

- [English README](../README.md) · [Connection Setup](Setup.md) · [MetaHuman Capture](MetaHuman.md) · [Other Features](Features.md) · [日本語](UserGuide.ja.md)

## Start a project

1. Open the model in Blender or Loopcut and save a working `.blend` file.
2. Set the workspace and character under **Setting / 撮影・入力**.
3. Use `default` or choose **New Character** (＋新規キャラ).
4. Set the MetaHuman reference set to its `manifest.json` and click **Load** (読み込み). If you need a set, [capture one from Unreal Engine](MetaHuman.md).

## Capture Neutral

1. Set the model's expression to neutral and select **Neutral** in the expression list.
2. Under **Capture Meshes** (撮影対象メッシュ), select the face, eyes, teeth, and other meshes you want in the shot. Click **Reload** (再読み込み) if a mesh is missing from the list.

   ![Capture mesh selection with the face and both eyes selected and the hair excluded](images/neutral-objects.png)

3. Open **Front Preview** (正面プレビュー). Adjust the scale and horizontal and vertical offsets to fit the whole face from crown to chin.
4. Choose texture and lighting settings and click **Use This Framing** (この構図を使う).

   ![The Blender front preview with framing sliders and the confirmation button on the right](images/neutral-framing-controls.png)

5. Click **Capture Five Views in Blender** (Blenderで5方向撮影). Review the front, left and right 45°, and left and right 90° views.

- If any part of the face is cropped, adjust the framing and retake the images.
- To use existing captures, select the Neutral image folder and click **Load**.
- The temporary preview scene is removed when you close the preview or save normally. If Blender crashes after an autosave while the preview is open, the recovery file may contain the preview scene.

## Generate and approve expression images

- Start with one expression. FacialForge uses the example expression and your character's Neutral views to make five references for sculpting.
- Compare the small source image with the larger generated image. Check the movement of the eyes and mouth and whether the character still looks right.

<img src="images/image-actions-detail.png" width="288" alt="Front view of mouthFunnel with version history, per-angle feedback, regeneration, and approval controls">

| Control | What it does |
|---|---|
| **この表情の未生成画像を生成** | Generate only the missing angles for this expression. |
| **この表情の画像をすべて生成** | Generate all five angles for the selected expression. |
| **画像生成設定・バッチ操作** | Generate selected batches or all batches and set instructions shared by all expressions. |
| **左右対称（右側のAI生成を省略）** | Mirror left-side expressions to generate the right side without an AI request. For one expression use **左表情から右を反転作成**. |
| **角度別Feedback / 個別再生成** | Describe a change and regenerate one angle. Use **5アングル再生成** after changing the instructions for the whole expression. |
| **画像の履歴** | Review earlier versions and choose the image to use for each angle. |
| **承認 / 5アングルすべて承認** | Approve one angle or all five after reviewing them. |

### Generate batches

- Open **画像生成設定・バッチ操作**. A batch contains up to five expressions.
- Click **バッチの画像を生成** for one batch. For several batches, enter comma-separated numbers and click **指定バッチを実行**.
- To pick up where you left off, enable **不足画像のみを生成する**.

![Batch controls with batch numbers, the generate-all button, the missing-images option, and symmetry](images/image-batches.png)

## Sculpt and review expressions

1. Under **Modeling Instructions** (Blenderへのモデリング指示), select the meshes to deform and the primary mesh. If prompted, verify the character and scene and click **この対象で続ける**.
2. Add instructions for all expressions or for the selected expression. [Angle notes and weights](Features.md#add-instructions-before-running-a-sculpt)
3. Start sculpting with the controls below. After the independent quality check, enable **Expression Preview** (表情プレビュー) to inspect the shape.
4. Make any needed revisions. Apply the accepted revision and save the working `.blend`.

| Control | What it does |
|---|---|
| **Blenderで造形開始** | Sculpt the selected expression. Normally, approve all five images first. |
| **全表情の造形を開始 / チェックした表情の造形開始** | Sculpt all expressions or a checked subset in order. An expression may be deferred if its prerequisites are missing. |
| **反対側の表情から造形する** | Mirror an existing shape key for the opposite expression without an AI request. |
| **表情プレビュー** | Show the selected expression or revision directly on the model in Blender or Loopcut. |
| **現在のシェイプを修正 / neutralから作り直し** | Enter revision instructions and choose whether to start from the current shape or from Neutral. |
| **修正版のシェイプを適応** | Make the selected revision the production shape key and remove the previous key for that expression. A completed first sculpt may already be the production key. |
| **プロンプト出力** | Review and export instructions for the selected expression or checked selection. |

- FacialForge derives `mouthClose` from the production keys for `jawOpen` and `jawOpen_mouthClose`.

![Revision selector and Apply Revised Shape button with mouthFunnel already applied](images/shape-candidate-detail.png)

- Select a revision under **修正元／適応するシェイプ** and inspect the result. [Example in the 3D Viewport](images/sculpt-review.png)
- The screenshot shows a revision that has already been applied. Select an unapplied revision to enable **Apply Revised Shape**.

## Save and resume jobs

### Save completed jobs

- Once sculpting and quality checks are complete, save the working `.blend`.
- After FacialForge verifies the save, it removes job backups, copies prepared for sending, review screenshots, and logs.
- FacialForge keeps job metadata (`sculpt.json` or `rig.json`), `result.json`, and quality decisions.
- Generated images and approvals are also kept. Keep a separate copy of the original `.blend` if you may need to return to the original geometry.

### Resume interrupted jobs

1. Open the same workspace, character, and working `.blend` as before.
2. Choose a job under **現在の中断ジョブ** and click **Resume Sculpting** (造形を再開). Eye and jaw jobs use the same controls.

![The interrupted job selector and Resume Sculpting button under the primary mesh selector](images/resume.png)

- For a resumable batch sculpt, use **一括造形を続ける**.
- If a job stopped because of usage limits, **クレジットが回復したら自動実行** can resume supported jobs when credits recover.

### Discard interrupted jobs

- Use **中断ジョブを破棄** to discard the selected job.
- Use **すべての中断ジョブを破棄** to discard all interrupted jobs for the active character.
- **Confirming removes the resume data permanently.**

### Workspace storage

- Character data goes under `<workspace>/<character>/outputs`.
- FacialForge opens an existing legacy `<workspace>/outputs` as the `default` character.
- The shared reference set goes under `ARKit-FacialReferenceSet` at the workspace root. You can select a different set for each character.
- If the index is missing and the pose records and PNGs are intact, use **参照セットの索引を復元** to rebuild it.
- If the source data is incomplete, select a valid set. FacialForge retains selected images, approvals, notes, and weights.

## Reference set format

- Keep the source expression set and your character's captured Neutral images in separate folders.
- Put `manifest.json` at the root of the reference set and register Neutral and the expressions you want to generate. This example registers only `jawOpen` alongside Neutral.

```json
{
  "angle_order": ["front", "left_45", "right_45", "left_90", "right_90"],
  "poses": [
    {"pose_id": "Neutral", "record": "poses/Neutral/pose.json"},
    {"pose_id": "jawOpen", "record": "poses/jawOpen/pose.json"}
  ]
}
```

- In each `pose.json`, set the expression weights under `arkit_coefficients` and list the five views under `images`. Use `{}` for Neutral's coefficients.
- Each image entry contains `angle`, `path`, and the PNG's lowercase SHA-256 digest in `sha256`. For the front view of `jawOpen`, use `{"angle":"front","path":"poses/jawOpen/front.png","sha256":"<front.png digest>"}` and add the other four angles in the same format.
- The `record` and image `path` are relative to the folder containing `manifest.json`. Put the PNGs under `poses/<pose_id>/<angle>.png` so they appear in the UI.
- Left and right are relative to the character. Once the set is ready, select its `manifest.json` under **Setting / 撮影・入力**.
