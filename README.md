# Adaptive Atlas 1.0.0

Adaptive Atlas is a Blender extension for making a shared, mixed-resolution texture atlas from multiple mesh objects. Choose each object's square pixel resolution, pack or place it in one editable layout, and use that layout for generated UVs and texture maps.

## Highlights

- Atlas Editor with split/merge, manual assignment, hierarchy navigation, visible cell states, locking, validation, and Atlas Undo/Redo.
- Deterministic packing, multi-object controls, and an incremental workflow that keeps approved placements fixed.
- Source UV and material analysis, `AdaptiveAtlasUV` generation, and Complete Preflight.
- Image-backed Base Color, Roughness, Metallic, Normal, Ambient Occlusion, Emission, and Alpha maps; optional packed ORM.
- Shared generated atlas material, separate non-destructive output objects, and local PNG/TIFF map saving.

## Install

In Blender 4.2 or newer, open **Edit > Preferences > Get Extensions**, choose **Install from Disk** from the upper-right menu, select the Adaptive Atlas ZIP, and enable the extension if prompted. Open **3D View > Sidebar (`N`) > Adaptive Atlas**.

## Quick start

1. Choose Atlas Size, Default Cell Size, Minimum Cell Size, and Output Directory; click **Initialize Atlas**.
2. Select mesh objects, enable **Use in Atlas**, and set their **Requested Resolution** and **Source UV**.
3. Open **Atlas Editor** and **Pack** or **Pack All**. Lock approved allocations if needed.
4. Click **Generate AdaptiveAtlasUV**, choose output maps, and run **Run Complete Preflight**.
5. Click **Generate Atlas Textures**; optionally create the final material and output-object copies, then **Save Generated Maps**.

In Object Mode, **Alt+D** opens the Quick Pie, **Alt+E** runs Atlas Undo, and **Alt+R** runs Atlas Redo. Key assignments can be changed in Blender preferences.

For settings, editor controls, UV/material requirements, production workflows, and troubleshooting, see the [User Guide](USER_GUIDE.md).

## Compatibility, privacy, and license

Adaptive Atlas targets **Blender 4.2+** where its relied-on APIs remain compatible. **5.2.1 LTS** is the stated development platform; the 1.0.0 ZIP passed headless install and registration checks in **5.2.2 LTS**. Other versions in the [compatibility matrix](COMPATIBILITY.md) are marked **Expected compatible** when no manual 1.0.0 test is recorded. No maximum Blender version is imposed.

Adaptive Atlas operates locally. It does not intentionally access the internet, send telemetry, or verify purchases; saving maps writes to the directory you choose. See [Privacy](PRIVACY.md).

Licensed under **GNU GPL v3 or later**; see [LICENSE.txt](LICENSE.txt). See the [Changelog](CHANGELOG.md) for the public release summary.

Support and feedback: **adaptiveatlassupport@gmail.com**. For reproducible issues, use the [bug report template](BUG_REPORT.md).
