# KiCad 10 (`10.0.8`) Gap Analysis vs Upstream `mcp-server-kicad 0.21.1`

This document maps native KiCad 9/10 (`10.0.8`) capabilities against upstream
`mcp-server-kicad 0.21.1` (109 tools, `GPL-3.0-or-later`), notes the exact
`.kicad_sch` / `.kicad_pro` / `.kicad_sym` / `.kicad_dru` formats verified
against KiCad `10.0.8` demos and `kicad-cli 10.0.8`, and records the extensions
implemented in this project fork.

## Summary Matrix

| Area | Upstream `0.21.1` | KiCad `10.0.8` Native Support | Implemented Here |
| --- | --- | --- | --- |
| A. Instance & field hygiene | `place_component` duplicates sub-sheet `(instances ...)`; forces `y +/- 3.81` field offsets | Single `(project ... (path ...))` per sheet; library field anchors; `in_pos_files`, `body_style` | Bug #1 & #2 fixed; `repair_schematic_instances`, `set_component_field_placement`, `set_component_flags` |
| B. Colored schematics & netclasses | `set_net_class` requires `.kicad_pcb` and only writes track/clearance/via | `.kicad_pro` `net_settings` (`meta.version: 5`) with `schematic_color`, `pcb_color`, `wire_width` (mils), `bus_width` (mils), `line_style`, `netclass_patterns`, `net_colors`; per-wire stroke RGBA | `set_project_netclass`, `list_project_netclasses`, extended `set_net_class`, `set_schematic_wire_style`, styled `add_text` & `set_schematic_text_style` |
| C. Groups, frames, textboxes, tables | No group/graphic/textbox/table authoring (only `_leave_groups` cleanup) | `(group "<name>" (uuid ...) (members ...))`, `(rectangle ...)`, `(polyline ...)`, `(text_box ...)`, `(table ...)`, `(sheet ... (stroke ...) (fill ...))`, `(title_block ...)` | `add/remove/list_schematic_group`, `add_schematic_rectangle`, `add_schematic_polyline`, `list/remove_schematic_graphic`, `add_schematic_textbox`, `add/list/remove_schematic_table`, `list_schematic_texts`, `set/get_title_block`, `style_hierarchical_sheet`, `set/list_project_text_variables`, `upgrade_schematic` |
| D. Netclass directives, rule areas, buses | Only `list_schematic_bus_entries` | `(netclass_flag ...)`, `(rule_area (polyline ...))`, `(bus ...)`, `(bus_entry ...)`, `(bus_alias "<name>" (members ...))` | `add_netclass_directive`, `add_schematic_rule_area`, `add/list/remove_bus`, `add_bus_entry`, `add_bus_alias`, `list_bus_aliases` |
| E. Design variants & CLI v10 flags | No variant tools; `export_schematic`/`export_bom` lack `--variant`, `--theme`, `--draw-hop-over`, etc. | `.kicad_pro` `schematic.variants`, `.kicad_sch` `(variant (name ...) (dnp ...) (in_bom ...) (on_board ...) (in_pos_files ...) (exclude_from_sim ...) (field (name ...) (value ...)))` | `manage_design_variants`, `set_component_variant`, extended `export_schematic` & `export_bom` |
| F. Symbols v10, design blocks, DRU, jobset | Basic `add_symbol`; `run_jobset` only | `(power local)`, `(pin_names ... (hide yes))`, `(pin_numbers (hide yes))`, `duplicate_pin_numbers_are_jumpers`, `(jumper_pin_groups ...)`, `(alternate ...)`, `.kicad_block` + `design_block.json`, `.kicad_dru` `(version 1)`, `.kicad_jobset` | Extended `add_symbol`, `export/import_symbol_pins_csv`, `export/place_design_block`, `add/list_custom_drc_rule`, `create_jobset` |
| G. Live IPC API (`kipy`) | None | `kipy` (`kicad-python 0.9.3`) NNG+Protobuf IPC socket (live board/variant control; schematic IPC mutations are KiCad 11) | `ipc.py`: `get_kicad_ipc_status`, `live_kicad_variant_control` |

## Key Format Details Verified Against KiCad `10.0.8`

1. **Netclass width units & wire coloring (`.kicad_pro`):**
   - `wire_width` and `bus_width` are in **mils** (default `6` and `12`).
   - `track_width`, `clearance`, `via_diameter`, `via_drill`, `diff_pair_width`, `diff_pair_gap` are in **mm**.
   - `schematic_color` and `pcb_color` use `"rgba(R, G, B, A.AAA)"`; `net_colors` entries use `"rgb(R, G, B)"`.
   - **KiCad `10.0.8` requirement:** `netclass_patterns` (exact net names / hierarchical paths or wildcards) drives native `eeschema` and `kicad-cli sch export svg|pdf` wire coloring and `wire_width`; `netclass_assignments` alone is ignored by `kicad-cli 10.0.8` SVG export.
2. **Background `(rectangle ...)` Z-order (`.kicad_sch`):**
   - Must be inserted right after `(lib_symbols ...)` and before `(symbol ...)` / `(wire ...)` so translucent RGBA fills render behind circuit symbols and text.
3. **Native `(group ...)` invariant:**
   - Every member UUID must exist in the same `.kicad_sch` file and belong to at most one direct parent group. Empty groups are omitted.
4. **Design variants (verified with `kicad-cli 10.0.8 sch export bom --variant`):**
   - Stored per symbol instance path as `(variant (name "<V>") (dnp yes|no) (in_bom yes|no) (on_board yes|no) (in_pos_files yes|no) (exclude_from_sim yes|no) (field (name "Value") (value "...")))`.
   - `kicad-cli sch upgrade` accepts and preserves these nodes with exit code `0`.
5. **`.kicad_sch` `netclass_flag` & `rule_area`:**
   - Verified directly in `/usr/share/kicad/demos/jetson-agx-thor-baseboard/csi.kicad_sch`.
6. **`.kicad_sch` `table` & `bus_alias`:**
   - Verified directly in `jetson-agx-thor-baseboard/power.kicad_sch` and `cm5_minima/CM5.kicad_sch`.
7. **`.kicad_dru` custom DRC rules:**
   - Verified directly in `jetson-agx-thor-baseboard/jetson-agx-thor-baseboard.kicad_dru`.
8. **`kipy` (`0.9.3`) scope:**
   - In KiCad `10.0.8`, `kipy.schematic_types` annotations indicate KiCad 11 for full headless/IPC schematic authoring, so this fork keeps lossless CST + `_atomic_write` + `kicad-cli 10.0.8` as the primary path and adds `ipc.py` as an optional live-editor bridge.
