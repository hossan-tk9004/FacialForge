# Other FacialForge Features

- [English README](../README.md#other-features) · [User Guide](UserGuide.md) · [Connection Setup](Setup.md) · [日本語](Features.ja.md)

## Rig the eyes and jaw

- Create joints to drive eye direction and jaw opening with bone rotation.
- FacialForge uses approved images to position the bones and assign vertex weights.
- Run the eyes and jaw separately. [Generate and approve the required images](UserGuide.md#generate-and-approve-expression-images)

| Part | Approved images needed | Bones |
|---|---|---|
| Eyes | Up, down, inward, and outward for each eye, eight `eyeLook` expressions with five views each | `L_eye_jnt`, `R_eye_jnt` |
| Jaw | Five `jawOpen` views | `C_jaw_jnt` |

1. Save the working `.blend` and switch the meshes and armature to Object Mode.
2. Under **Modeling Instructions** (Blenderへのモデリング指示), select the meshes to deform. Include separate eyeball or lower-teeth meshes if they should move.
3. In the eye or jaw section, click **Run Joints and Skinning** (ジョイントとスキニングを実行).
4. In Blender's Pose Mode, rotate the bones to check eye direction and lower-teeth movement. Reset the test rotations and save your `.blend`.

![Eye and jaw rigging controls with 40 approved images for the eyes and five for the jaw](images/joint-skinning.png)

- If the button is disabled, check the message below it for missing approvals or images.
- If the existing bones and weights pass validation, the job finishes with those values intact.
- If interrupted, select the same execution route and resume the job from **現在の中断ジョブ**. [Save and resume jobs](UserGuide.md#save-and-resume-jobs)

## Write and export sculpting instructions

### Add instructions before running a sculpt

- **All expressions.** Use **モデリング全体の追加プロンプト** for instructions such as “preserve lip thickness.”
- **One expression.** Use the prompt below **モデリング時の指示（ウエイト）** for instructions such as “lower the jaw while keeping the corners of the mouth at the same height.”
- **One angle.** Use **角度別造形メモ** for guidance such as “prioritize the chin position from the side.” Set **ウエイト** to control how much weight the agent gives each view.

![Sculpting weights and notes for five angles, with the expression-wide prompt below them](images/pose-instructions.png)

### Review and save instructions

1. Select the execution route under **Modeling Instructions**.
2. Click **Export Prompt** (プロンプト出力) for one expression. For several, check them in the expression list and click **チェックした表情のプロンプト出力**. Use **プロンプトを出力** in the eye or jaw section for a rigging prompt.
3. Review the output under **造形プロンプト出力**, then click **Copy Prompt** (プロンプトをコピー) or **Save MD** (MD保存).

- You can export a prompt before sending it or starting a sculpt.

<a id="prompt"></a>
### Ask Codex or send sculpting instructions

- **送信（個別相談）** opens a read-only Codex conversation even when idle. Replies appear in the log. The conversation cannot edit images or start Dot jobs.
- **相談モデル** and **ウエイト** next to **TXT保存** set the consultation model and reasoning effort per character. They leave sculpt settings unchanged.
- **送信（現在造形中の追加指示）** sends instructions to the active sculpt. It is available only while a Loopcut sculpt started by FacialForge accepts instructions.

<a id="dot"></a>
### Generate images with Dot

1. On Windows x64, install the WebView2 Runtime and allow Dot to access this PC. Dot reads local references and prompts, saves images and runs the local image processing and notification script.
2. Select **dot経由** under **画像生成** and try one expression first. Model and effort show **-**. Missing images only, five-view tiles and symmetry are supported.
3. Sign in through the dedicated window and open the intended Dot. FacialForge remembers this destination. Click **Dot画面を表示** in the log if the window is hidden.
4. Results appear in the review panel as they arrive. Select earlier versions from each view’s history. The dot-jobs folder retains copies of references and requests.

Use **画像生成の停止** in the expression panel to stop only that expression, or in the batch panel to stop all remaining work. Other expressions continue even if you stop one before submission. Dot checks for cancellation between generation and publishing steps. Active work may continue.

If the log confirms the request was never sent, click **Dotへの依頼を再開**. If delivery is uncertain, check the Dot conversation first to avoid duplicates.

## Choose AI models

- Set the image generation and modeling models independently under **Setting / 撮影・入力**.
- **Auto** uses the latest supported Sol at **Medium** for image generation and the latest supported Astra at **High** for modeling.
- **Manual** lets you choose both the model and its reasoning effort. To try Astra at **Medium** for sculpting, switch only **Modeling** to Manual.
- Check the model and effort actually used under **実行ログ / Loopcut会話**.
- FacialForge fetches the model list at startup. It uses Loopcut's list in Loopcut and Codex's list in standard Blender. Reopen FacialForge to refresh it.

![Character selector and Duplicate Character button above the image generation and modeling model settings](images/model-selection.png)

## Duplicate a character

1. Under **Setting / 撮影・入力 → 対象キャラ名**, select the character to copy.
2. Click **Duplicate Character** (キャラクターを複製) and enter a name. FacialForge adds a numeric suffix if the name already exists.
3. Check that the copy is selected in the character menu.

- The copy inherits settings, image history, and approvals. References to images outside the character folder continue to point to the same files.
- The working `.blend` and interrupted jobs stay with the original character. Save the model to a separate `.blend` before sculpting if you want to keep both versions.
