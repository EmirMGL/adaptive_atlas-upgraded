# Blender compatibility

Adaptive Atlas 1.0.0 targets **Blender 4.2 and newer** where the Blender APIs it uses remain compatible. The extension manifest sets `blender_version_min = "4.2.0"` and does not set a maximum. A new Blender release is expected to remain compatible unless Blender changes or removes an API used by Adaptive Atlas; this is an expectation, not a guarantee.

| Blender version | Status | Basis |
| --- | --- | --- |
| Earlier than 4.2 | Unsupported | Blender's extension format used by this package starts at 4.2. |
| 4.2 | Expected compatible | Manifest minimum; the addon retains the material-node setup needed before Blender 5.0. No manual 1.0.0 test is recorded for this version. |
| 4.3–4.x | Expected compatible | Uses the same extension and Python API paths reviewed for this release. No manual 1.0.0 test is recorded for each version. |
| 5.0–5.2.1 | Expected compatible | The code avoids setting deprecated `Material.use_nodes` on Blender 5.0+ and uses compatible material-node behavior. **5.2.1 LTS** is the project's stated development platform; this release pass does not establish a manual 1.0.0 test for it. |
| 5.2.2 LTS | Headless package test passed | Blender's extension validator and builder accepted 1.0.0; the resulting ZIP installed in an isolated local repository, then enabled, registered, disabled, and unregistered in background Blender. Interactive UI and texture production were not manually tested in this pass. |
| Later releases | Expected compatible while relied-on APIs remain available | No artificial version cap; verify installation and production workflows on each new release. |

The API audit covered extension registration and manifest fields, material nodes, UV layers, Blender image saving, GPU overlay drawing, modal 3D View input, and filesystem paths. It found no reason to impose `blender_version_max`. The existing material-node compatibility helper already uses `Material.use_nodes` only on Blender 4.x, where it is needed; Blender 5.x uses the node tree directly. No speculative compatibility rewrite was made.

The ordinary Python regression suite and headless package checks validate release logic and packaging, but they do not substitute for interactive Blender testing of the editor overlay, shortcuts, shader nodes, texture production, and image saving. If you encounter a version-specific issue, use the [bug report template](BUG_REPORT.md).
