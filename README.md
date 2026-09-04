# Adaptive Texture Atlas

Blender Extension foundation for controlled, mixed-resolution game texture
atlases. Version 0.2.6 adds allocator-backed Split and Merge actions to the
compact graphical Atlas canvas.

No graphical object synchronization or assignment, UV processing,
material processing, image creation, baking, atlas material, or optimized mesh
output is included in this release.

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
- Locked exact-coordinate reservation and transactional **Repack Unlocked**.
- Existing automatic placement order remains bottom-left deterministic. For a
  free 2048 atlas, requests 512, 256, and 128 still begin at `(0, 0)`,
  `(512, 0)`, and `(768, 0)` respectively.

## 0.2.1 foundation retrofit

### Distinct project settings

- **Atlas Size** is the final square pixel dimension.
- **Default Cell Size** builds the initial current leaf grid. A 2048 atlas with
  256 default cells exposes 64 real 256x256 leaf regions.
- **Minimum Cell Size** is the hard local subdivision floor.
- **Padding** remains pixel metadata inside an assigned region and never changes
  allocator geometry.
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
A locked allocation cannot move. A successful manual assignment synchronizes
the object's requested resolution to the target leaf size.

## Coordinate convention

The canonical layout uses integer pixels with origin `(0, 0)` at the atlas
bottom-left. `x` increases rightward and `y` upward. Allocations are square,
power-of-two leaf regions. Pixel geometry is the source of truth; normalized UV
coordinates are not stored or calculated.

## Install

1. Open Blender 4.2 or newer.
2. Open **Edit > Preferences > Get Extensions**.
3. Open the upper-right menu and choose **Install from Disk**.
4. Select `adaptive_atlas-0.2.6.zip`.
5. Enable **Adaptive Texture Atlas** if necessary.

## Blender manual acceptance checklist

1. Install 0.2.1 separately over an existing 0.2.0 test `.blend`; confirm the
   extension registers and previous project/object values remain readable.
2. Open `3D View > Sidebar > Adaptive Atlas`. Confirm the labels **Atlas
   Size**, **Default Cell Size**, **Minimum Cell Size**, and **Padding**.
3. Set Atlas 2048, Default 256, Minimum 32; initialize. Save, close, reopen,
   and confirm those three independent values persist.
4. Enable mesh objects A, B, and C and request 512, 256, and 128. Pack and
   confirm their rectangles begin at `(0,0)`, `(512,0)`, and `(768,0)` with
   exact requested sizes and non-empty region IDs.
5. Lock B, record its region ID and rectangle, repack, and confirm every value
   for B remains unchanged.
6. Add enabled objects and repack around locked regions. Confirm failures do not
   partially rewrite any object's prior metadata.
7. Unlock and free one selected allocation. Confirm its rectangle and region ID
   clear while other objects remain allocated.
8. Save/reopen and verify allocation UUIDs, assigned region IDs, pixel
   rectangles, locks, and packed hierarchy persist.
9. Change one project setting to a combination incompatible with the others;
   confirm the operation reports the error rather than changing another value.
10. Disable and re-enable the extension twice and confirm no registration errors
    appear in Blender's system console.

The ordinary-widget inspector retains its accepted split/merge/lock/free
controls. The graphical canvas adds Split and Merge only in 0.2.6; object
selection synchronization and assignment remain deferred.
The existing object **Locked** checkbox and **Lock Selected** / **Unlock
Selected** operators share the same transactional hierarchy update, and an
open canvas redraws immediately after those authoritative lock changes.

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
- `operators/canvas.py`: owning-context modal lifecycle, drawing, selection,
  hierarchy navigation, Split/Merge dispatch, Close handling, and viewport
  pass-through.
- `ui/__init__.py`: compact non-visual settings and allocation controls.
- `editor/layout.py`: canonical immutable canvas geometry and hit-testing.
- `editor/canvas.py`: pure selection, hierarchy navigation, and bridge-backed
  Split/Merge controller.
- `core/allocation_models.py`: request/result, structural state, and propagated
  status contracts.
- `core/allocator.py`: stable region quadtree, split/merge/reserve/move,
  serialization, automatic packing, collapse, and validation.
- `utils/validation.py`: independent project-setting validation.
- `tests/`: ordinary-Python regressions, R1–R19, Blender stubs, and stress tests.

## Intentional limitations

- The graphical Atlas Editor supports selection, explicit Enter/Back hierarchy
  navigation, and Split/Merge. Object synchronization, assignment,
  double-click actions, dragging, resizing, and keyboard shortcuts are not
  implemented yet.
- Manual assignment currently has a non-visual Blender bridge but no canvas
  control; it remains deferred to its later Roadmap milestone.
- Auto resolution sizing is stored but not calculated; unlocked Auto requests
  report a clear packing error.
- V1 ownership is one object to one square leaf. Rectangular, disconnected,
  material-owned, and UV-island-owned allocations are not implemented.
- Padding is stored only; UV/padding math is intentionally deferred.
- Blender save/reopen persistence still requires the manual checklist above;
  ordinary-Python tests validate the serialized form and RNA property shape.
- No UVs, materials, images, textures, baking, atlas materials, or geometry are
  created or modified.
