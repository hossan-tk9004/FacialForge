# FacialForge

[日本語](README/README.ja.md)

FacialForge is an add-on for Blender and Loopcut for capturing facial references, generating and reviewing expression images, and creating or refining facial shape keys.

## Install

1. Download the installable `facial_forge_probe-<version>.zip` from the assets of a [GitHub release](https://github.com/hossan-tk9004/FacialForge/releases).
2. In Blender or Loopcut, open **Preferences → Add-ons → Install from Disk**, select the ZIP, and enable **FacialForge**.
3. Open the 3D View sidebar and select **Facial Forge → Open Facial Forge**.

ZIP installation and add-on reload were tested on Windows with Blender 5.1.1 and Loopcut (Blender 5.2.2).

## Get started

1. Open **Setting / 撮影・入力** and select a workspace. On first launch, FacialForge can create a default workspace under Documents.
2. Select the meshes to capture. Open the Neutral preview, set the framing, and capture the five views.
3. To generate expression images, supply a compatible reference set through its `manifest.json`. The reference set is provided separately.
4. Review and approve the generated images, then select the deformation meshes and start sculpting.

Loopcut sculpting uses its configured connection. Automated sculpting from standard Blender uses Codex with a connected BlenderMCP server. Generation and automated sculpting send selected images and instructions through the configured route and may consume account usage or credits.

## Existing workspaces

When upgrading from the old `loopcut_image_probe` add-on, disable it before enabling FacialForge. Select your existing workspace to load its settings, images, and interrupted jobs. Keep the associated working `.blend` available when resuming sculpting.

## Preview and autosave

The front preview uses a temporary Blender scene. FacialForge removes it when the preview closes or before saving the working `.blend`. If Blender autosaves while the preview is open and then crashes, the recovery file may contain that temporary scene.

## Licenses

See the [project license](LICENSE) and the bundled Blender Agent Skills [license](vendor/blender-skills/LICENSE) and [source revision](vendor/blender-skills/UPSTREAM.json).
