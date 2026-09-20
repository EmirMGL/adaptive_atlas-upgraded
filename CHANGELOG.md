# Changelog

Public releases of Adaptive Atlas are listed here. Development milestones before 1.0.0 are not separate public releases.

## 1.0.0 — First public production release

- Create deterministic, mixed-resolution square atlas layouts with editable region hierarchy, object participation, exact requested sizes, packing, manual placement, locking, and Atlas Undo/Redo.
- Inspect and edit allocations in the 3D View Atlas Editor, including hierarchy navigation, region states, multi-object selection, validation, and messages.
- Use the Quick Pie and configurable shortcuts for editing, packing, and incremental locked-layout work.
- Analyze Source UVs and supported image-backed material paths, then generate `AdaptiveAtlasUV` from the single shared layout.
- Generate standalone Base Color, Roughness, Metallic, Normal, Ambient Occlusion, Emission, and Alpha maps, plus optional packed ORM.
- Create a shared atlas material and non-destructive output-object copies; save selected generated maps as PNG or TIFF (ORM as PNG).
- Run Complete Preflight before texture generation or export, with categorized blocking issues and warnings.
- Publish the user guide, compatibility policy, privacy disclosure, bug-report template, and GPL license.
