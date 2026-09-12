# Adaptive Texture Atlas

Blender Extension foundation for controlled, mixed-resolution game texture
atlases. Version 0.9.3 adds production-operation failure recovery on top of the
accepted 0.9.2 comprehensive preflight gate.

Legacy Padding remains stored only for backward compatibility; it is hidden
from the normal UI and ignored by UV placement. Rendered baking, geometry AO,
complex procedural transparency, and joined output meshes remain absent.

## 0.9.3 failure recovery

- Production operators preserve and restore the artist's active object,
  selection, render engine, active material, active/render UV roles, and shader
  node selection through one shared `try/finally` recovery boundary.
- Existing backend transactions remain authoritative for generated image
  pixels/configuration, UV writes, staged materials/nodes, and output copies;
  failed work is rolled back without changing source data.
- Failure-path tests deliberately exercise transient Blender-state restoration
  and the already-established generated-image/material cleanup transactions.
- Project schema remains version 5; failure recovery adds no persistent data
  and requires no migration.
- `scripts/blender_acceptance_0_9_3.py` provides focused `[PASS]` / `[FAIL]`
  recovery checks plus a short separate manual UI checklist.

## 0.9.2 complete preflight

- **Run Complete Preflight** reports project/output-path, hierarchy/allocation,
  participating-object, material-path, image/output-state, Source UV, and
  `AdaptiveAtlasUV` readiness in one deterministic categorized report.
- Texture generation and generated-map export run the same preflight before
  expensive work. All blocking issues are collected; invalid state does not
  partially mutate hierarchy, UVs, images, or materials.
- Missing supported sources for standalone channels remain explicit,
  confirmable warnings, preserving the established option to continue with
  available source data. ORM dependency failures remain blocking.
- Project schema remains version 5; complete preflight stores no project data
  and requires no migration.
- `scripts/blender_acceptance_0_9_2.py` provides focused `[PASS]` / `[FAIL]`
  coverage plus a short separate manual UI checklist.

## 0.9.1 incremental production workflow

- The Adaptive Atlas Quick Pie is shortcut-only. Its Editing and Layout
  sub-pies expose the existing Atlas actions, while its Production Workflow
  sub-pie contains **Lock All Existing**, **Pack New Only**, and **Repack
  Unlocked** without adding permanent launcher or workflow sections to the
  N-panel or Atlas Editor.
- Blender add-on keymaps provide user-configurable **Alt+D** for the Quick Pie,
  **Alt+E** for Atlas Undo, and **Alt+R** for Atlas Redo. Visible Atlas Editor
  controls remain available.
- **Lock All Existing** freezes every current valid allocation without moving
  it; **Pack New Only** allocates only participating objects without an
  allocation and treats every existing rectangle as a fixed obstacle.
- **Repack Unlocked** is available as an explicit production action and uses
  the established transaction-safe allocator. Locked region identity, pixel
  geometry, object metadata, and resulting UV placement remain exact.
- Project schema remains version 5. Texture generation continues through the
  accepted complete Atlas generation path for all supported channels and ORM.
- `scripts/blender_acceptance_0_9_1.py` provides focused `[PASS]` / `[FAIL]`
  coverage plus a short manual Blender checklist.

## 0.7.0–0.7.2 end-to-end workflow, secondary channels, and ORM

- The accepted core workflow remains one transaction-safe path from hierarchy,
  allocation, locks, and `AdaptiveAtlasUV` through material analysis, complete
  source-image transfer, final material, non-destructive copies, and saving.
- AO is recognized only when an Image Texture is deliberately connected to an
  Ambient Occlusion node Color input. No texture-name guessing or geometry AO
  is performed.
- Emission transfers compatible Image Texture Color data. Alpha recognizes,
  in priority order, Image Texture Alpha or Color into Principled Alpha, then
  a direct Image Texture factor driving a simple Transparent/Principled Mix
  Shader chain. Procedural transparency remains an explicit unsupported case.
- Normal discovery preserves the connected hierarchy first, then accepts one
  floating `Image Texture -> Normal Map`, followed by one floating pass-through
  `Image Texture -> Bump Normal` marker. Normal Map markers outrank Bump markers;
  multiple candidates at the winning priority are reported as ambiguous, and
  Bump Height processing remains unsupported.
- Optional ORM packs `R=AO`, `G=Roughness`, and `B=Metallic`. Dependencies can
  be generated in memory without standalone images. Compatibility is evaluated
  per object and channel; merely having an image in the file or material does
  not make it an ORM source.
- A compatible AO image uses one direct Image Texture Color or Alpha output into
  an Ambient Occlusion node's Color input. Compatible Roughness and Metallic
  images use one direct Image Texture Color or Alpha output into the matching
  Principled BSDF input. Across the material slots used by one object, the
  source image, selected image output, and interpretation must be consistent.
- Every ORM image must be a readable, non-empty `FILE` or `GENERATED` image,
  use Flat projection, resolve to the object's designated Source UV, and cover
  the complete source tile. Color-output AO/Roughness/Metallic masks must use
  Non-Color/data interpretation; Alpha outputs are already scalar data. After
  transfer, each mask's RGB values must be grayscale before it can be packed.
- A missing AO channel is safely represented as `1.0` (unoccluded). An unlinked
  Principled Roughness or Metallic input uses its finite `0..1` material value,
  provided that value agrees across the object's used material slots. An object
  without a material uses the channel defaults Roughness `1.0` and Metallic
  `0.0`. These values affect ORM only; a selected standalone map retains its
  existing confirmation/background behavior.
- Connected procedural paths, missing images on connected Image Texture nodes,
  wrong color/data interpretation, unsupported image sources/projection/UVs,
  multiple or inconsistent per-slot images, and non-grayscale mask pixels are
  incompatible rather than “missing.” ORM stops with the concrete reason and
  leaves the last valid packed image unchanged.
- ORM image pixels and grayscale compatibility are checked in a read-only
  preflight before texture generation or destination mutation begins. Errors
  identify the first incompatible object and channel.
- The final shared material supports generated AO, Emission, and Alpha maps.
  Normal uses `Atlas Normal Image -> Normal Map -> Principled Normal`; AO uses
  `Atlas AO Image -> Ambient Occlusion` as a deliberately floating marker.
  Alpha enables Blender 5.2's Dithered surface render method.
- Project schema remains version 5: all output selections, including ORM, were
  already persisted by the accepted schema and require no migration.
- `scripts/blender_acceptance_0_7_2.py` covers 0.7.0, 0.7.1, and 0.7.2 with
  `[PASS]` / `[FAIL]` results and a focused manual Blender checklist.

## 0.6.3 texture output management

- Every standalone output can use its automatic Atlas-scoped filename or an
  explicit filename, plus an independent PNG/TIFF setting. The selected format
  appends its extension when omitted. Invalid conflicting extensions,
  path syntax, reserved Windows names, and duplicate resolved filenames fail
  before images or files are changed.
- **Validate Texture Output** checks selected outputs, current generated-image
  ownership/layout/dimensions, output paths, duplicate paths, source/unrelated
  image collisions, existing files, unsaved status, and overwrite policy
  without writing files.
- Overwrite policy is explicit: Never refuses existing files, Confirm asks
  before replacement, and Overwrite replaces output files without another
  prompt. No policy permits overwriting a source or unrelated image path.
- Managed generated images track whether their current pixels, output path, and
  channel format were saved. Regeneration warns before replacing unsaved Atlas
  pixels; Save actions update the status only after Blender reports success.
- Project schema remains version 5 because the new output settings are additive
  and safely defaulted; existing 0.6.2 layout, ownership, locks, UVs, materials,
  output objects, and output-map selections require no migration.
- `scripts/blender_acceptance_0_6_3.py` performs isolated real-Blender image/file
  checks with `[PASS]` / `[FAIL]` output and prints the remaining manual UI checks.

## 0.6.2 non-destructive output objects

- **Create Output Objects** always opens a confirmation dialog before creating
  anything. If the current Atlas already has outputs, the dialog explicitly
  confirms replacement; Cancel leaves the existing set untouched.
- Allocated participating mesh objects are copied into one dedicated,
  Atlas-scoped `Adaptive Atlas Output - <AtlasName>` collection. The collection
  starts hidden with the normal Outliner eye control and hidden from render
  with the normal camera control. It is never excluded or globally disabled,
  so both states remain directly user-toggleable.
- Every output has an independent object and mesh data-block, keeps the exact
  existing `AdaptiveAtlasUV`, and uses only the current accepted
  `MAT_AdaptiveAtlas_<AtlasName>`. Copied object-level material overrides are
  normalized to that data-linked Atlas material; source slots are unchanged.
  Outputs remain separate and are not joined.
- Creation is staged before scene linking or replacement. Invalid/stale final
  material, missing Atlas UVs, empty scope, collection-name conflicts, and
  build failures stop safely without changing source data or leaving a partial
  linked output set.
- Project schema remains version 5; generated output metadata is derived and
  requires no project-data migration from 0.6.1.
- `scripts/blender_acceptance_0_6_2.py` prints focused automated `[PASS]` /
  `[FAIL]` checks and a distinct short manual Blender UI checklist.

## 0.6.1 final atlas material

- **Create Final Atlas Material** creates or safely updates the current
  Atlas-scoped `MAT_AdaptiveAtlas_<AtlasName>` without modifying source objects,
  source materials, or another Atlas's generated material.
- One explicit `AdaptiveAtlasUV` UV Map node drives every connected Atlas Image
  Texture. Base Color, Roughness, and Metallic connect to their matching
  Principled inputs; Normal uses a tangent-space OpenGL Normal Map node with
  strength 1 before the Principled Normal input.
- Only exact current generated images owned by the active Atlas/output channel
  and current layout are eligible. Disabled, missing, stale, foreign, or
  ungenerated maps never fall back to another image or channel. Unavailable
  inputs remain on defined Principled defaults.
- Color/data interpretation is validated before material creation. Base Color
  remains color data; Roughness, Metallic, and Normal remain Non-Color data.
- Rebuilding an existing managed material is staged before it replaces the
  previous data-block, and existing material users are remapped to the rebuilt
  result.
- Project schema remains version 5; no migration is required from 0.5.3.
- `scripts/blender_acceptance_0_6_1.py` prints distinct **CHECKPOINT D — Core
  PBR Atlas** and **0.6.1 — Final Atlas Material** automated sections, followed
  by a separate short manual visual checklist.

## 0.5.3 tangent-space Normal

- **Generate Atlas Textures** now transfers any enabled subset of Base Color,
  Roughness, Metallic, and Normal through the existing shared channel backend.
- Compatible Normal discovery follows a fixed hierarchy from the Principled
  BSDF Normal input: image-backed tangent Normal Map, direct Image Texture,
  Image Texture through a pass-through Bump Normal input, then image-backed
  Normal Map through a pass-through Bump Normal input. The first connected,
  compatible shape is used; unrelated image nodes and unrelated Bump inputs
  are ignored. Every source image must use Non-Color data and the designated
  Source UV. Normal Map nodes must be tangent-space with Strength 1.0.
- Normal pixels are decoded as signed tangent vectors, DirectX sources are
  converted to Blender's OpenGL convention, the complete source image is
  bilinear-resampled into the complete allocation, and filtered vectors are
  renormalized before being stored with opaque alpha. Degenerate filtered
  vectors resolve to the neutral tangent normal.
- Unused or confirmed-missing Normal regions receive neutral `(0.5, 0.5, 1.0,
  1.0)` data. Writes remain inside exact owned pixel rectangles and align with
  the same `AdaptiveAtlasUV`, Base Color, Roughness, and Metallic geometry.
- Object transforms do not modify tangent-space pixels. Because
  `AdaptiveAtlasUV` is a positive scale/translation of Source UV, mirrored UV
  handedness is preserved; no per-object or per-island normal flipping is
  introduced.
- Direct Image Texture paths are treated as already encoded OpenGL tangent
  normals. Bump paths are supported only when Height is unlinked, making the
  node a safe Normal-input pass-through. Linked Bump Height or combined
  Height-plus-Normal processing is reported as incompatible because its
  derivative-based result cannot be reproduced by direct image transfer.
  Procedural, object-space/world-space, linked/non-default Normal Map Strength,
  ambiguous, and arbitrary normal chains remain unsupported rather than
  approximated.
- Four-channel preparation and destination writes are one rollback-safe
  transaction. Existing Base Color, Roughness, Metallic, generated-map save,
  allocation, and UV behavior remains unchanged.
- Project schema remains version 5; no migration is required from 0.5.2.
- `scripts/blender_acceptance_0_5_3.py` creates isolated transformed/mirrored
  fixtures, exercises all four Normal discovery paths, linked-Height rejection,
  missing-source safety, and prints separate automated `[PASS]`/`[FAIL]`
  results and manual checks.

## 0.5.2 Metallic

- **Generate Atlas Textures** now transfers any enabled subset of Base Color,
  Roughness, and Metallic through the accepted shared channel backend.
- Compatible Metallic sources are image-backed paths already discovered by
  material analysis. Color-output masks must use Non-Color data; supported
  Alpha-output masks become opaque grayscale data.
- The complete source image is bilinear-resampled into each object's exact
  allocated region. Metallic uses the same canonical object rectangles as Base
  Color and Roughness and never repacks or reframes data from UV bounds.
- Missing Metallic sources participate in the existing object/channel
  confirmation flow. Continue transfers available data and resets missing
  Metallic regions to the defined non-metal black background; Cancel changes
  no destination.
- Three-channel preparation and writes are one rollback-safe generation
  transaction. Base Color and Roughness behavior remains unchanged.
- Each OUTPUT MAPS row now gives approximately 85% width to its channel toggle,
  5% to spacing, and 10% to a compact icon-only exact-channel Save button. The
  accepted safe-save behavior and **Save Generated Maps** behavior are unchanged.
- Project schema remains version 5; no migration is required from 0.5.1.
- `scripts/blender_acceptance_0_5_2.py` performs isolated Blender checks and
  prints separate automated `[PASS]`/`[FAIL]` results and manual UI checks.

## 0.5.1 Roughness

- **Generate Atlas Textures** now transfers enabled Base Color and Roughness
  maps through one shared channel-driven backend. Roughness-only generation is
  valid when Base Color output is disabled.
- Compatible Roughness sources are the image-backed paths already accepted by
  material analysis. Image Texture Color sources must use Non-Color data;
  supported Alpha-output masks are transferred as opaque grayscale data.
- The complete source image is bilinear-resampled into each object's exact
  owned region. It does not crop to UV bounds, repack, or alter
  `AdaptiveAtlasUV`, hierarchy, allocations, locks, materials, or source data.
- Base Color and Roughness use the same canonical pixel rectangles. When both
  are selected, preparation and destination writes form one rollback-safe
  texture-generation transaction.
- Missing source warnings identify object/channel combinations. Continue
  transfers available data and resets missing Roughness regions to the defined
  white data background; Cancel changes no destination.
- **Save Generated Maps** writes only existing generated standalone maps whose
  Adaptive Atlas ownership, output channel, dimensions, and layout identity
  match the current output set. Missing enabled channels are skipped safely.
- Every Output Map row also has an exact-channel **Save** action. It never
  creates a missing map, selects a similarly named image, or falls back to the
  active Image Editor image. Stale and unrelated images are rejected.
- Project schema remains version 5; no migration is required from 0.5.0.
- `scripts/blender_acceptance_0_5_1.py` performs isolated Blender checks and
  prints separate automated `[PASS]`/`[FAIL]` results and manual UI checks.

## 0.5.0 Checkpoint C — first real texture atlas

- Base Color generation supports three or more differently sized allocations
  through the one existing master layout and exact `AdaptiveAtlasUV` mapping.
- Allocated objects without a supported image-backed Base Color source are
  listed by object/channel in a confirmation dialog. Cancel changes nothing;
  Continue transfers valid sources only and resets skipped regions to the
  defined Base Color background rather than inventing material data.
- The original Base Color save backend remains supported through the current
  generated-map save controls. PNG output refuses source/unrelated file
  collisions and does not overwrite an existing file.
- Managed destination images use Blender's fake-user retention so the Base
  Color image survives `.blend` save/reopen before a final material exists.
- The inactive ORM control is hidden from the UI. Its persisted setting and
  prior planning backend remain intact for project compatibility.
- Project schema remains version 5; no migration is required from 0.4.3.
- `scripts/blender_acceptance_0_5_0.py` performs isolated Blender checks and
  prints separate automated `[PASS]`/`[FAIL]` results and manual UI checks.

## 0.4.3 Base Color texture transfer

- **Generate Atlas Textures** transfers only compatible image-backed Base
  Color data discovered by the existing material analyzer. It never renders or
  bakes scene lighting, shadows, reflections, world illumination, or exposure.
- The complete source image is deterministically bilinear-resampled into the
  complete square allocation, whether the source is larger than, equal to, or
  smaller than that region. UV-island bounds never crop, normalize, center, or
  enlarge the texture.
- Generation validates that the existing `AdaptiveAtlasUV` still exactly
  matches the Source UV and canonical pixel allocation before writing pixels.
- All sources are preflighted and resampled before one transactional Atlas
  image-buffer write. Failures preserve an existing destination; newly created
  destinations are removed on failure.
- Regeneration resets unused Base Color space to its defined default and writes
  object texture data only inside owned regions. It never packs or changes the
  hierarchy, allocations, locks, UVs, materials, or source images.
- Only the Base Color destination is created by this milestone's generation
  action. Later selected channels remain configuration only and receive no
  transferred pixels yet.
- Project schema remains version 5; no migration is required from 0.4.2.
- `scripts/blender_acceptance_0_4_3.py` performs isolated Blender image-buffer
  checks and prints separate automated `[PASS]`/`[FAIL]` results and manual UI
  checks.

## 0.4.2 Atlas image system

- OUTPUT MAPS independently select Base Color, Roughness, Metallic, Normal,
  Ambient Occlusion, Emission, and Alpha standalone destinations; PACKED MAPS
  separately selects ORM.
- Enabled channel buttons are visibly lit/depressed. Selections persist with
  the `.blend` as project configuration.
- **Create Destination Images** creates/reuses only required empty images at
  the exact Atlas Size, with channel-specific color/data interpretation,
  neutral default fill, predictable filename/save-path metadata, and a
  reference to the one authoritative region layout.
- ORM marks AO, Roughness, and Metallic as internal dependencies without
  creating unnecessary standalone images when those outputs are unchecked.
- Foreign same-name images are never overwritten or silently renamed. In the
  0.4.2 milestone, texture pixels were not yet transferred, packed, or saved.
- Project schema 5 adds persistent output configuration. Schema-4 projects
  migrate without changing hierarchy, ownership, locks, allocations,
  UVs, materials, or source images.
- `scripts/blender_acceptance_0_4_2.py` performs isolated Blender-data checks
  and prints separate automated `[PASS]`/`[FAIL]` results and manual UI checks.

## 0.4.1 Material analysis

- The active participating mesh now shows read-only diagnostics for Base
  Color, Roughness, Metallic, Normal, Emission, and Alpha source channels.
- Supported paths use the active Material Output linked directly from a
  Principled BSDF. Color/scalar channels accept direct Image Texture sources;
  Normal requires Image Texture Color through a tangent-space Normal Map.
- Each supported record identifies the material slot, source image and size,
  image source/path, Source UV layer and UV route, actual color space/data
  flag, intended channel interpretation, source output, and connection path.
- Unlinked constants, procedural/arbitrary graphs, missing images, non-flat
  projections, incompatible UV routes, Source UV mismatches, color/data
  mismatches, and non-tangent normals report explicit per-channel diagnostics.
- Analysis is non-mutating and creates no images, atlas textures, materials,
  UV layers, or texture-transfer output. Persistent project schema remains 4.
- `scripts/blender_acceptance_0_4_1.py` exercises real Blender materials and
  prints separate automated `[PASS]`/`[FAIL]` results and manual UI checks.

## 0.4.0 Checkpoint B — stable UV atlas

- The accepted 0.3.1–0.3.4 implementation is retained without a parallel UV
  system or speculative feature work.
- Checkpoint coverage exercises Source UV preservation, exact full-tile direct
  mapping, canonical mixed-resolution pixel geometry, deterministic
  regeneration, locked-placement stability, unrelated-layer preservation,
  duplicate-output prevention, and project-wide rejection before mutation.
- Checkpoint operations are verified not to create images, materials, or
  texture-generation state.
- Persistent project schema remains version 4 and allocator schema remains
  version 1; the software-version checkpoint requires no migration.
- `scripts/blender_acceptance_0_4_0.py` performs the Blender-data checks and
  prints the separate short manual Atlas Editor / UV Editor checklist.

## 0.3.4 UV regeneration safety

- Every regeneration rebuilds the exact `AdaptiveAtlasUV` layer from the
  explicitly designated Source UV and the current canonical allocation.
- Repeated regeneration is idempotent; moving or resizing an allocation maps
  the original Source UV directly into the new complete region with no drift.
- Blender-style numeric output duplicates such as `AdaptiveAtlasUV.001` are a
  reserved-name conflict and fail before mutation instead of becoming a source
  or causing another output layer to be created.
- Source and unrelated UV coordinates plus Active/Render UV roles are preserved.
  Multi-object target writes are preflighted and rolled back as one operation
  if a runtime write fails.
- `scripts/blender_acceptance_0_3_4.py` verifies the Python-checkable Blender
  regeneration path and prints the short remaining live acceptance checklist.

## 0.3.3 exact pixel-to-UV conversion

- Canonical integer allocation corners are converted directly to normalized UV
  corners; adjacent allocations therefore share exactly the same boundary.
- Source 0 and 1 endpoints map to the exact allocation minimum and maximum,
  while all interior coordinates retain the accepted 0.3.2 proportional
  direct mapping.
- Complete 512, 256, 128, 64, and 32 pixel regions are covered without inset,
  padding, overlap, normalization, fitting, centering, or island repacking.
- The artist-facing Padding control has been removed. The legacy stored value
  remains schema-compatible and has zero effect on allocation or UV math.
- `scripts/blender_acceptance_0_3_3.py` verifies the Blender-runtime generation
  path and prints the remaining manual UI/UV checks.

## 0.3.2 AdaptiveAtlasUV generation

- **Generate AdaptiveAtlasUV** processes every participating allocated mesh as
  one validated operation.
- Each output is rebuilt from the object's explicit Source UV, never from a
  previously transformed `AdaptiveAtlasUV` layer.
- The complete source 0-1 tile maps directly into the complete canonical square
  allocation. Occupied Source UV bounds remain diagnostic only, so small and
  off-center layouts keep their exact proportional scale and position.
- Coordinates outside 0-1 are rejected without clamping or modifying source
  data; legacy Padding has zero effect on generated coordinates.
- Existing source UV coordinates and Active/Render UV choices remain intact.
- Invalid sources, missing allocations, edit-mode meshes, shared mesh data, or
  write failures reject cleanly; multi-object writes restore prior target maps
  when a later write fails.
- `scripts/blender_acceptance_0_3_2.py` verifies the Blender-runtime data path
  with temporary data-blocks and prints one remaining manual UV Editor check.

## 0.3.1 Source UV analysis

- Every participating mesh has a persistent explicit Source UV layer name.
  Existing schema-3 projects migrate to schema 4 using the sole UV layer, or
  the active UV when several exist, with the first layer as a deterministic
  fallback. This never changes active/render UV state or coordinates.
- The N-panel reports available/source/active/render layers, UV bounds,
  width/height, aspect ratio, coordinates outside 0-1, topology-aware island
  count, and missing/stale/degenerate UV diagnostics.
- Analysis is read-only. A missing or renamed designated source is reported;
  it never silently falls back and never assumes `AdaptiveAtlasUV` is source.
- `scripts/blender_acceptance_0_3_1.py` verifies the Python-checkable Blender
  contract and prints the remaining manual UI/upgrade checklist.
- A fresh Atlas Editor position now starts at the bottom-left safe margin;
  manually stored editor geometry remains authoritative on later opens.
- The expandable Messages panel attaches to the right by default. **Messages
  Side** in Adaptive Atlas preferences can attach it to the left instead,
  without changing compact editor geometry while Messages is closed.

## 0.3.0 Checkpoint A

- The complete interactive Atlas Editor checkpoint has been regression-tested
  against the accepted 0.2.9 behavior.
- Persistent project schema remains version 3 and serialized allocator state
  remains region-state version 1; this software-version checkpoint requires no
  project migration.
- `scripts/blender_acceptance_0_3_0.py` verifies the Python-checkable Blender
  runtime contract and prints the remaining live UI checklist.

## 0.2.9 editor usability, batch workflows, and preflight

- The Atlas Editor is draggable and resizable, supports Compact/Expanded
  geometry, restores user preferences on reopen, and clamps safely inside its
  owning 3D View by shifting before shrinking.
- Editor colors and opacities are user preferences with shipped readable
  defaults and a **Reset Atlas Editor Colors to Defaults** action.
- Allocation Mode is the independent `AUTO`/`MANUAL` placement policy. Changing
  it never moves an allocation. **Pack** affects selected eligible objects,
  **Pack All** affects the complete eligible scope, **Include Manual** is a
  transient opt-in, and locked allocations always remain fixed.
- N-panel object controls support Mixed-aware batch Use, Resolution, Allocation
  Mode, Lock, Unlock, Free, and Pack workflows. Material reallocation and
  allocation removal use preference-backed confirmations.
- Successful Atlas mutations create one Atlas-local history entry per logical
  batch. The visible Undo/Redo controls and editor-scoped Alt+U / Alt+Shift+U
  shortcuts do not use Blender global Undo; navigation, selection, editor
  geometry, failures, no-ops, and personal preferences add no Atlas steps.
- Current validation issues and the latest temporary status share a compact
  Message indicator. Its toggle opens a bounded, severity-aware side panel
  with deduplication and Prev/Next pages; the main editor geometry and controls
  do not move.
- Blender Ctrl+Z/Ctrl+Shift+Z preserve Atlas authoritative state and remain
  separate from editor-scoped Atlas Undo/Redo.
- Blender-linked active/selected-object highlights clear on deselection,
  deletion, or nonparticipation without changing independent Atlas selection.
- The editor reports allocation statistics while distinguishing raw free area
  from usable allocatable capacity, and **Validate Atlas** checks hierarchy,
  ownership, locks, rectangles, resolution, policy, and participation
  consistency.
- Persistent project schema version 3 stores Allocation Mode plus explicit
  numeric requested-resolution semantics and migrates compatible legacy data
  transactionally. The serialized allocator
  hierarchy remains region-state version 1.
- These 0.2.9 regression checks are carried forward by
  `scripts/blender_acceptance_0_3_0.py` for Checkpoint A.

## 0.2.8 manual assignment and editor actions

- A visible **Assign** button and FREE-cell double-click both place the active
  atlas-enabled mesh at the selected location. Native Blender double-click is
  supported with a guarded same-cell fallback; single-click remains
  selection-only and Shift-click remains multiselection.
- Assigning an already allocated object performs the existing transactional
  MOVE operation. Manual requested resolution remains authoritative while the
  selected location is canonically collapsed or subdivided to that size.
- Locked objects and occupied targets reject without changing hierarchy or
  object metadata; occupied double-click never steals an allocation.
- Visible **Lock**, **Unlock**, and **Free** buttons act on the selected occupied
  leaf through the existing bridge/backend rules. Locked allocations must be
  unlocked before they can move or be freed.
- Visible **Pack** and **Repack** controls invoke the established deterministic,
  lock-preserving transactional pack backend and refresh the editor
  immediately.
- Switching to another Blender workspace detaches the owning editor's draw and
  modal resources while retaining its runtime session. Returning to its
  original Window/3D View/WINDOW region creates one fresh draw/modal pair and
  restores view, selection, object synchronization, and valid FREE-cell
  multiselection without duplicate handlers.
- Persistent project schema remains version 1; all new editor continuity and
  status data is transient runtime state.
- `scripts/blender_acceptance_0_2_8.py` verifies the non-UI Blender/runtime
  contract before printing the separate short manual UI checklist.

## 0.2.7 object/region selection and editor readability

- Single-clicking an OCCUPIED or LOCKED leaf resolves its owner by stable UUID
  and replaces Blender's object selection. Shift-click adds an owner or toggles
  an already-selected owner off with practical active-object fallback.
- Active, selected non-active, and intentional contextual owners use distinct
  100%, 60%, and 25% highlights. Replacement selection does not retain the
  previous owner as context. Hierarchy propagation maps each object to its
  exact visible allocation or nearest visible ancestor, with one resolved
  strongest-state-wins presentation and no automatic hierarchy navigation.
- The gold Atlas-region selection is independent from Blender object selection.
  Normal FREE/SPLIT clicks affect only this editor selection; Enter and Back
  preserve Blender's selected objects. Repeated FREE Shift-toggle cycles resolve
  to one group border when selected and no border when deselected.
- Shift-selecting exactly four canonical FREE siblings enables a previewed
  Merge Selected action through the existing allocator merge path. Other
  counts, arbitrary neighbors, and occupied/locked/conflicted groups reject
  without changing the hierarchy.
- Each visible region derives a 1-based **Cell N**, **R#**, and **C#** address
  from canonical pixel geometry. Addressing starts at the atlas top-left and
  proceeds left-to-right, then top-to-bottom, at the region's own size tier.
- The information area retains bottom-left authoritative pixel coordinates and
  shows resolution tier, Cell/R/C, size, structural state, derived status, and
  owner context.
- Cell rendering now distinguishes `S`, `S-O`, `S-L`, `O`, and `L` with both
  compact labels and separate colors; split error descendants keep an `S-!`
  structural indicator.
- Selection synchronization and addressing are transient/derived only. The
  persistent project schema remains version 1 and no allocation data changes.
- `scripts/blender_acceptance_0_2_7.py` performs Blender-side automated checks
  before printing the separate short manual UI checklist.

## 0.2.6 visual split and merge

- Visible **Split** and **Merge** buttons use the same canonical layout records
  for drawing and hit-testing as the existing canvas controls.
- **Split** acts only on the selected FREE leaf above Minimum Cell Size and
  delegates the change to the transactional allocator bridge.
- **Merge** acts on a selected split region, or on the currently viewed split
  parent when a direct child is selected.
- Merge rejects occupied, locked, conflicted, or otherwise invalid descendant
  subtrees without changing persistent atlas state.
- Merging the currently viewed parent returns to the nearest valid hierarchy
  context and selects the surviving merged leaf.
- Button availability and editor-local status feedback refresh immediately
  after direct canvas actions.
- `scripts/blender_acceptance_0_2_6.py` verifies the nested 256 → 128 → 64
  split/merge sequence, canonical button hitboxes, navigation repair, rejection
  rollback, schema stability, and hierarchy round-tripping before printing the
  short manual UI checklist.

### 0.2.6 stabilization

- Explicitly reinitializing an atlas clears hierarchy-derived object metadata
  from the hierarchy being replaced: lock, assigned region, assigned pixel
  rectangle, allocation state, and allocation status message.
- Reinitialization preserves stable object UUIDs, atlas participation,
  requested resolution, owner type, and allocation-mode preference, so a new
  Pack can proceed normally without orphaned locks.
- A fresh hierarchy is constructed before persistent data changes. Object and
  project initialization fields are restored if the guarded commit fails.
- Default Cell Size is centrally limited to at least `Atlas Size / 16`, keeping
  the initial editor frontier to at most 16 × 16 cells. Atlas Size changes
  adjust an incompatible Default Cell Size to the smallest valid choice.
- Direct invalid Default Cell values are rejected by project validation and by
  the pure allocator even when UI controls are bypassed. Minimum Cell Size
  semantics and available values are unchanged.

## 0.2.5 hierarchy navigation

- A selected split region can be opened with the visible **Enter** button.
- An entered split parent displays only its four direct children; deeper
  descendants remain summarized until deliberately entered.
- The visible **Back** button moves exactly one artist-visible hierarchy level
  upward and reselects the region that was just left.
- A compact breadcrumb reports the current context, such as
  `Atlas 2048 > 256 > 128`.
- Every visible region uses authoritative propagated visual priority:
  error/conflict, then locked, then occupied, then an empty split/free state.
  A split container is blue only while its complete subtree is effectively
  free.
- Selection, Enter, Back, breadcrumbs, and hierarchy queries remain transient
  and do not alter persistent atlas data.
- `scripts/blender_acceptance_0_2_5.py` performs Blender-side registration,
  schema, canonical-hitbox, navigation, breadcrumb, direct-child, and
  non-mutation checks before printing the short manual UI checklist.

## 0.2.4 selection-only Atlas canvas

- **Open Atlas Editor** creates a compact overlay near the bottom-right of the
  exact 3D View where it was invoked, with a visible Close control and square
  atlas canvas.
- One canonical layout record drives editor, header, canvas, information,
  button, visible-cell drawing, and hit-testing geometry.
- Atlas pixel coordinates remain bottom-left authoritative and map directly to
  region-relative `POST_PIXEL` coordinates.
- Single-clicking a free, occupied, or split cell changes transient region
  selection and the compact information display only.
- The 0.2.4 canvas always opens on the atlas overview; it does not inherit the
  ordinary inspector's drill-down state before graphical navigation exists.
- Pointer input inside the overlay is contained; input outside passes through
  so normal viewport interaction remains available.
- The overlay closes safely instead of moving if its owning Window, 3D View,
  WINDOW region, or Scene context becomes invalid.
- `scripts/blender_acceptance_0_2_4.py` verifies layout, hit-testing, Blender
  RNA operator registration, saved allocation visibility/consistency, schema,
  hierarchy invariants, and non-mutation before the short manual checklist.

## 0.2.3 region inspector

- The Adaptive Atlas N-panel now shows the current visible hierarchy frontier
  using ordinary Blender buttons rather than a custom-drawn canvas.
- Stable-ID selection, Previous/Next, Enter, and Back are transient and never
  modify the persistent hierarchy.
- Selected-region details show size, position, structural state, owner, lock,
  split state, and the internal region ID.
- Explicit Split, Merge, Lock, Unlock, and Free buttons delegate to the 0.2.2
  bridge and the existing transactional allocator.
- `scripts/blender_acceptance_0_2_3.py` provides non-mutating Blender-side
  verification with clear pass/fail output.

## 0.2.2 Blender region bridge

- Immutable region snapshots expose the Default Cell overview frontier,
  direct child visibility, parents, children, owner UUIDs, structural state,
  propagated status, and artist-facing breadcrumb paths.
- UUID lookup resolves uniquely to mesh objects in the current Scene, and
  object lookup resolves ownership through the canonical saved hierarchy.
- Explicit split, merge, assignment/move, lock, unlock, and free actions
  delegate to the existing allocator and commit only successful results.
- Transient editor state stores region identifiers, status text, and a refresh
  revision only; it contains no allocator nodes or Blender object pointers.
- Querying never initializes, repairs, repacks, or otherwise mutates project or
  object data. Invalid or mismatched saved state is reported non-destructively.

## Supported environment

- Blender 4.2 or newer, including Blender 5.x.
- Blender Extension installation through `blender_manifest.toml`.
- No external Python dependencies.

## Existing 0.2.0 behavior preserved

- Lazy modular registration and clean unregistration.
- `3D View > Sidebar > Adaptive Atlas` project/object controls.
- Persistent scene settings and object-owned allocation metadata.
- Pure-Python deterministic quadtree allocation.
- Largest-first packing, exact power-of-two sizes, structured failures,
  deallocation/collapse, fragmentation protection, and overlap validation.
- Locked exact-coordinate reservation and transactional preservation helpers
  used internally by the artist-facing Pack/Pack All workflow.
- Existing automatic placement order remains bottom-left deterministic. For a
  free 2048 atlas, requests 512, 256, and 128 still begin at `(0, 0)`,
  `(512, 0)`, and `(768, 0)` respectively.

## 0.2.1 foundation retrofit

### Distinct project settings

- **Atlas Size** is the final square pixel dimension.
- **Default Cell Size** builds the initial current leaf grid. A 2048 atlas with
  256 default cells exposes 64 real 256x256 leaf regions.
- **Minimum Cell Size** is the hard local subdivision floor.
- Legacy **Padding** data remains stored only for old-project compatibility. It
  is not shown as an active setting and never changes allocator or UV geometry.
- Invalid power-of-two, ordering, or divisibility combinations are reported and
  are not silently corrected.

The existing RNA storage name `minimum_region_size` is retained for 0.2.0
`.blend` compatibility, while its UI name and semantics are now
**Minimum Cell Size**.

### Stable region hierarchy

Each region stores a deterministic hierarchy-path identity such as
`region:r.0.3`, its parent identity, integer pixel geometry, structural state,
children, allocation owner, lock, and optional error state. IDs derive from the
quadtree path—not UI indexes, object names, or geometry alone—and are serialized
with the scene hierarchy.

Structural states remain:

- `FREE`
- `SPLIT`
- `OCCUPIED`

Calculated status is separate and reports `ERROR_DESCENDANT`,
`LOCKED_DESCENDANT`, `OCCUPIED_DESCENDANT`, or `FREE` in that priority order.

The core exposes editor-ready operations for lookup, parent/children/current
leaves, local split, explicit safe merge, exact leaf reservation, free,
transactional move, lock changes, and descendant status.

### Default-grid and larger allocations

Default cells are structural, not a UI overlay. A local cell can split without
globally subdividing neighboring cells. Automatic requests larger than the
default remain supported: the allocator may collapse a completely free
ancestor subtree, allocate the exact larger leaf, and restore the configured
default grid in that branch when the allocation is freed. Any occupied or
locked descendant blocks incompatible ancestor use.

### Object assignment

V1 ownership remains one object to one square leaf. Objects now persist
`assigned_region_id` alongside the canonical `assigned_x`, `assigned_y`,
`assigned_width`, and `assigned_height` pixel rectangle. The non-visual
`assign_object_to_region` bridge reserves or moves an object transactionally.
A locked allocation cannot move. Manual placement preserves an explicit
requested resolution and canonically adapts hierarchy at the selected location;
Every participating object uses an explicit numeric requested resolution;
automatic packing controls location through Allocation Mode, never size.

## Coordinate convention

The canonical layout uses integer pixels with origin `(0, 0)` at the atlas
bottom-left. `x` increases rightward and `y` upward. Allocations are square,
power-of-two leaf regions. Pixel geometry remains the source of truth;
`AdaptiveAtlasUV` coordinates are derived from it.

## Install

1. Open Blender 4.2 or newer.
2. Open **Edit > Preferences > Get Extensions**.
3. Open the upper-right menu and choose **Install from Disk**.
4. Select `adaptive_atlas-0.9.1.zip`.
5. Enable **Adaptive Texture Atlas** if necessary.

## Blender manual acceptance checklist

Run `scripts/blender_acceptance_0_5_3.py`, then perform its short printed
Normal alignment, shading, UI, and missing-source checklist.

## Automated tests

From the directory containing the extracted `adaptive_atlas` package:

```bash
python -m unittest discover -s adaptive_atlas/tests -v
```

The suite contains the unchanged Setup 3–5 allocator/locking regressions,
registration and object-data checks, R1–R19 retrofit acceptance tests, Blender
transaction-bridge tests, and a 600-operation deterministic randomized stress
sequence replayed twice from seed `20260902`. Every stress operation validates
hierarchy geometry, unique IDs/ownership, allocation overlap, bounds, node-state
rules, and lock validity.

## Module layout

- `__init__.py`: lazy registration orchestration.
- `properties.py`: persistent scene, hierarchy, and object RNA data.
- `operators/__init__.py`: validated project-setting operators and registration.
- `operators/allocation.py`: Blender-to-core transactional bridge.
- `operators/uv.py`: validated project-level AdaptiveAtlasUV generation action.
- `operators/canvas.py`: owning-context modal lifecycle and workspace
  detach/reattach, drawing, bidirectional selection, resolution-aware assignment,
  allocation/project actions, hierarchy navigation, Close handling, and
  viewport pass-through.
- `core/uv.py`: Source UV inspection and non-mutating UV data access.
- `core/uv_generation.py`: direct source-to-allocation mapping and transactional
  target UV-layer writes.
- `core/images.py`: output metadata, filenames/formats, save-state metadata,
  packed-map dependency resolution, and empty destination-image creation.
- `core/baking.py`: shared direct-image transfer, resampling, exact-region
  composition, missing-source preflight, destination rollback, texture-output
  validation, unsaved detection, and safe saving for Base Color, Roughness,
  Metallic, and tangent-space Normal.
- `operators/images.py`: persistent output settings, destination creation,
  selected supported-map generation, validation, save, and overwrite dialogs.
- `ui/__init__.py`: compact non-visual settings and allocation controls.
- `editor/layout.py`: canonical immutable canvas geometry and hit-testing.
- `editor/canvas.py`: pure selection synchronization, derived hierarchy labels,
  hierarchy navigation, and bridge-backed region action controller.
- `core/allocation_models.py`: request/result, structural state, and propagated
  status contracts.
- `core/allocator.py`: stable region quadtree, split/merge/reserve/move,
  serialization, automatic packing, collapse, and validation.
- `utils/validation.py`: independent project-setting validation.
- `tests/`: ordinary-Python regressions, R1–R19, Blender stubs, and stress tests.

## Intentional limitations

- The graphical Atlas Editor supports bidirectional object/region selection,
  exact manual assignment/move, allocation controls, Pack/Repack, explicit
  Enter/Back hierarchy navigation, and Split/Merge. Dragging, resizing,
  Compact/Expanded persistence, and keyboard shortcuts remain deferred.
- Auto resolution sizing is stored but not calculated; unlocked Auto requests
  report a clear packing error.
- V1 ownership is one object to one square leaf. Rectangular, disconnected,
  material-owned, and UV-island-owned allocations are not implemented.
- Legacy Padding is retained only for compatibility and has no effect on UV
  placement.
- Blender save/reopen persistence still requires the manual checklist above;
  ordinary-Python tests validate the serialized form and RNA property shape.
- Material analysis is intentionally limited to compatible Principled Image
  Texture paths. Core transfer supports Base Color, Roughness, Metallic, and
  tangent-space Normal only; secondary channel transfer and packed pixel
  generation remain later milestones.
