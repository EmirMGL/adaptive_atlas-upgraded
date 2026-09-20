# Adaptive Atlas 1.0.0 — User Guide

Adaptive Atlas helps you place several mesh objects in one square texture atlas. Each participating object receives one square region at the resolution you choose. The same layout is used for every generated map.

## Install and open

1. In Blender 4.2 or newer, open **Edit > Preferences > Get Extensions**.
2. Use the menu in the upper right to choose **Install from Disk**, then select the Adaptive Atlas extension ZIP.
3. Enable **Adaptive Atlas** if Blender prompts you.
4. In a 3D View, open the **Adaptive Atlas** tab in the sidebar (`N`).

See [Compatibility](COMPATIBILITY.md) for the tested/expected distinction. Existing Blender projects should be saved before changing their atlas layout or regenerating maps.

## First atlas

1. Give the atlas a name and choose **Atlas Size**, **Default Cell Size**, **Minimum Cell Size**, and an **Output Directory**.
2. Click **Initialize Atlas**. Reinitializing an existing atlas replaces its layout, so review its allocations first.
3. Select one or more mesh objects, click **Enable** under **Use in Atlas**, and choose each object's **Requested Resolution**. The selected objects can be configured as a group.
4. For each object, choose an existing **Source UV** layer in the sidebar. Inspect the **Source UV Analysis** and **Material Analysis** below it.
5. Open **Atlas Editor**. Use **Pack** for the selected participating objects or **Pack All** for the scene's participating objects. You can also choose a free cell and **Assign** the active object manually.
6. Click **Generate AdaptiveAtlasUV**, select the output maps, and run **Run Complete Preflight**. Resolve blocking errors before **Generate Atlas Textures**.
7. If needed, click **Create Final Atlas Material** and **Create Output Objects**. Save maps with the per-map save icons or **Save Generated Maps**.

## Atlas settings and object participation

| Setting | Meaning |
| --- | --- |
| Atlas Size | Width and height of the finished square atlas, in pixels. Choices are 512 through 8192. |
| Default Cell Size | Size of the initial visible grid cells. They are real, editable regions, not guide lines. A 2048 atlas with 256 cells starts as an 8 × 8 grid. |
| Minimum Cell Size | Smallest size a cell may reach through subdivision. Choices are 16, 32, 64, and 128 where valid. |
| Requested Resolution | Exact square region size an object asks for. It can be smaller or larger than the Default Cell Size if the layout has room. |

Sizes are powers of two. The Default Cell Size must be at least Atlas Size / 16, and the Minimum Cell Size must fit within it. Adaptive Atlas reports invalid combinations instead of silently changing an existing layout.

Only mesh objects with **Use in Atlas** enabled participate. An object owns one square allocation, regardless of its material count or number of UV islands. **AUTO** Allocation Mode lets ordinary packing move an unlocked object in scope. **MANUAL** preserves its placement unless **Include Manual** is enabled for a pack. A lock keeps an assigned region fixed until you explicitly unlock it. Use **Free Selected** to release an unlocked allocation.

For a group selection, the sidebar can enable/disable participation, set one resolution or mode, and lock/unlock/free allocations together. A **Mixed** display means the selected participating objects have different values. Some group changes ask for confirmation, especially when current allocations would be affected.

## Packing and the Atlas Editor

**Open Atlas Editor** places an overlay in the current 3D View. The canvas shows the current hierarchy level. Single-click selects a region; clicking an occupied cell selects its owning object in Blender. Shift-click extends or toggles selection. The gold region outline is distinct from object highlights. Double-click a split region to enter it, or double-click a free region to assign/move the active participating object when valid. The visible buttons provide the same actions.

Use **Enter** on a selected split cell to see its four children and **Back** to move up one level. The breadcrumb shows your location. **Split** subdivides a free cell; **Merge** rejoins a free subtree. Selecting four valid free sibling cells enables **Merge Selected**. **Assign** places the active object at its requested resolution; existing occupied or locked cells cannot be taken. **Pack** handles selected objects, **Pack All** handles participating objects in the scene, and **Include Manual** controls whether manual allocations join ordinary packing. **Validate** reports layout problems. The editor also has Atlas Undo/Redo, a message panel, compact/expanded view, movement, and resizing controls.

Cell labels describe structure and the strongest status underneath it:

| Label | Meaning |
| --- | --- |
| `F` | Free leaf |
| `S` | Split region with free descendants |
| `O` | Occupied leaf |
| `L` | Locked occupied leaf |
| `S-O` | Split region containing an occupied descendant |
| `S-L` | Split region containing a locked descendant |
| `!` / `S-!` | Error or conflict in a leaf / split region |

Colors reinforce these labels and can be adjusted in extension preferences. A gold border marks the editor's selected region; cyan highlights indicate the active or other selected objects, with a lighter contextual highlight for ancestors. The information area shows the cell's resolution tier, row/column address, pixel location, size, state, and owner. Cell addresses start at the top left; allocation pixel coordinates start at the bottom left.

Packing is deterministic and transactional. A failed request leaves the previous valid layout in place. It does not enlarge the atlas, lower an object's requested resolution, or move a lock to make space. If packing fails, free space, change an explicit request, unlock a region, or adjust the atlas settings and initialize again as appropriate.

## Quick Pie and shortcuts

In Object Mode, press **Alt+D** in the 3D View for the **Adaptive Atlas Quick Pie**. Its submenus provide **Atlas Editing**, **Atlas Layout**, and **Production Workflow** actions. The pie also opens the editor and exposes Atlas Undo/Redo. These shortcuts are registered in Blender's add-on keymap and can be changed in Blender preferences:

| Shortcut | Action |
| --- | --- |
| `Alt+D` | Adaptive Atlas Quick Pie |
| `Alt+E` | Atlas Undo |
| `Alt+R` | Atlas Redo |

Atlas Undo/Redo concern atlas actions; Blender's ordinary undo still governs other Blender work. The Quick Pie is a shortcut menu, so use the sidebar and editor controls when you prefer visible buttons.

## Source UV and `AdaptiveAtlasUV`

Each participating mesh needs an explicit, existing **Source UV** layer. When participation is first enabled, Adaptive Atlas proposes an existing layer, but check the choice, especially on meshes with several UV sets. The source must contain complete, finite UV coordinates with nonzero bounds. **Source UV Analysis** shows the selected layer, active/render layers, bounds, island count, and warnings. Coordinates outside the 0–1 tile are flagged in analysis and cannot be used for atlas UV generation. Zero-area UV faces are also warned about. Set up or repair the source UVs in Blender before generation.

**Generate AdaptiveAtlasUV** maps the entire 0–1 Source UV tile into each object's assigned atlas region. It creates or regenerates a dedicated layer named `AdaptiveAtlasUV` while preserving the source layer. It does not add padding or gutters. Do not choose `AdaptiveAtlasUV` (or a Blender numbered duplicate of that name) as Source UV; regeneration must always start from the original source. If you change the layout or Source UVs, regenerate `AdaptiveAtlasUV` before generating textures or output objects.

## Texture maps, material, and output objects

The **Output Maps** panel independently selects **Base Color**, **Roughness**, **Metallic**, **Normal**, **Ambient Occlusion**, **Emission**, and **Alpha**. Standalone maps can use PNG or TIFF with an optional custom filename. The **ORM** packed map is a separate PNG choice: red is Ambient Occlusion, green is Roughness, and blue is Metallic. ORM can use these channels internally without requiring their standalone exports.

Adaptive Atlas transfers supported image-backed material paths into the same layout. For ordinary channels, use a compatible Image Texture path into a Principled BSDF. Tangent-space normal paths and image-backed Ambient Occlusion paths have specific supported node arrangements; inspect **Material Analysis** and **Preflight** for the current object. Geometry AO baking, rendered lighting/shadows, general procedural shader baking, and arbitrary node networks are outside this release. Missing optional supported sources are reported before generation; if you explicitly continue, their atlas regions use the channel's defined background or safe default. ORM requires compatible AO, Roughness, and Metallic data and reports incompatible dependencies as blocking issues.

**Generate Atlas Textures** creates in-memory atlas images for selected outputs. Review any prompt about missing sources or unsaved images: regeneration can replace unsaved generated pixels. **Create Final Atlas Material** builds a shared Principled material from current generated standalone maps using `AdaptiveAtlasUV`. Unavailable or stale maps are not substituted with another channel. ORM is an export map and is not wired into that material; the separate AO image node is not automatically multiplied into Base Color. **Create Output Objects** makes separate material-swapped mesh copies in an Adaptive Atlas output collection after confirmation. Source objects, their source UVs, and their original materials remain intact; managed output copies can be replaced on a later confirmed run.

Set **Output Directory**, format, and filenames before saving. The map rows show **Not Generated**, **Unsaved**, or **Saved** status. Save one map with its save icon or all generated maps with **Save Generated Maps**. The overwrite policy is **Never**, **Confirm** (default), or **Overwrite**. Saving writes to your chosen local directory; generating images alone does not export files.

## Preflight and incremental production

**Run Complete Preflight** reviews project settings, hierarchy/allocation, participating objects, material paths, images/output paths, Source UV, and `AdaptiveAtlasUV`. It groups issues as Project, Allocation, Object, Material, Image, or UV. Errors block generation or export; review warnings and confirmation prompts. Fix the issue shown for each object/channel, then rerun the action. Preflight reads the current project without changing it.

For an atlas that already contains approved placements, use **Production Workflow > Lock All Existing** in the Quick Pie, add and enable new mesh objects, choose their resolutions, then **Pack New Only**. Existing rectangles stay fixed. **Repack Unlocked** is an explicit alternative when you want movable allocations rearranged while locks remain fixed. After any layout change, regenerate `AdaptiveAtlasUV`, run preflight, regenerate the selected maps, update output objects if used, and save the maps again.

## Troubleshooting and limits

| Symptom | Check |
| --- | --- |
| Pack reports insufficient space or fragmentation | Compare requested sizes with free cells; split/merge where valid, free or unlock allocations deliberately, or choose a larger atlas and reinitialize. |
| Object is absent from packing | It must be a mesh in the scene with **Use in Atlas** enabled and a valid numeric Requested Resolution. |
| Assign/Free/Merge is unavailable | Check selection, requested size, lock state, and whether the cell or its descendants are occupied. |
| UV generation fails | Designate an existing Source UV, keep its coordinates in 0–1, repair missing/invalid UVs, and check for conflicting `AdaptiveAtlasUV.001` style layers. |
| A map is missing or uses a default | Review Material Analysis and the generation confirmation. The selected channel needs a supported image source; ORM also checks all three inputs. |
| Save fails or a map says Unsaved | Choose a writable Output Directory, check filename/format and overwrite policy, generate the map, then save again. |
| Preflight reports stale UVs or images | Regenerate `AdaptiveAtlasUV` and selected maps after a layout or source change. |

Current limits: one square leaf per object; no rectangular, per-island, or per-material allocations; no automatic resolution calculation; no padding/gutter placement; no arbitrary shader or rendered bake; no joined output mesh. Source UVs and normal/image paths must satisfy the checks above. Very large atlases and many images can require substantial Blender memory. Saved `.blend` project data is separate from exported image files.

## Terms

- **Atlas:** The shared square pixel layout used by all output maps.
- **Cell / region:** A square part of the hierarchy. A split region contains four children; a leaf is free or occupied.
- **Allocation:** One object's owned square leaf at its requested pixel size.
- **Source UV:** The original UV layer used to sample its source images.
- **`AdaptiveAtlasUV`:** The generated atlas UV layer derived from Source UV and the object's allocation.
- **Locked:** An allocation that cannot move or be freed implicitly.
- **Preflight:** A read-only readiness check before production actions.
- **ORM:** A packed red/green/blue image containing AO/Roughness/Metallic.

For help or feedback, email **adaptiveatlassupport@gmail.com**. See [Bug Report](BUG_REPORT.md) for the information that helps reproduce an issue.
