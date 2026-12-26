---
name: kicad-10-mcp
description: Use the extended kicad-mcp server for KiCad 10 (10.0.8) native colored schematics, netclass styling, schematic groups, dashed/tinted group frames, textboxes, tables, netclass directives, rule areas, buses, Design Variants, Design Blocks, symbol v10 features, custom DRC rules, jobset authoring, instance hygiene, field placement, and live kipy IPC bridge.
---

# KiCad 10 Extended MCP Tools (`kicad-mcp`)

This cloned fork of `mcp-server-kicad` (`GPL-3.0-or-later`, preserving `LICENSE` and `NOTICE`) extends the 109 upstream tools with native KiCad 10 (`10.0.8`) features while keeping lossless CST byte preservation (`_cst.py`) and `_atomic_write` safety.

## Bug Fixes Included
- `place_component`: fixes duplicate `(instances (project ...))` entries on sub-sheets when `project_path` is supplied.
- `place_component`: adds `preserve_lib_field_positions=True` to keep library-defined `Reference`/`Value` field offsets instead of forcing `(x, y +/- 3.81)`.

## Key KiCad 10 Tools

### 1. Instance Hygiene, Field Placement & Component Flags (`schematic.py`)
- `repair_schematic_instances`: deduplicate repeated `(instances (project ... (path ...)))` entries and clean orphaned/duplicate root `(symbol_instances ...)`.
- `set_component_field_placement`: position, rotate, justify, hide, resize, bold, italic, and color any symbol property (`Reference`, `Value`, custom fields).
- `set_component_flags`: set `dnp`, `in_bom`, `on_board`, `in_pos_files`, `exclude_from_sim`, and `body_style`.

### 2. Native Colored Schematics & Netclass Visual Styling (`project.py`, `pcb.py`, `schematic.py`)
- `set_project_netclass` / `list_project_netclasses`: author `.kicad_pro` `net_settings` (`meta.version = 5`) directly without needing a `.kicad_pcb`. Supports `schematic_color`, `pcb_color`, `wire_width` (in mils!), `bus_width` (in mils!), `line_style`, PCB rules (`track_width`, `clearance`, `via_diameter`, `via_drill`, `diff_pair_width`, `diff_pair_gap`), `nets`, `patterns`, and `net_colors`. Note: KiCad `10.0.8` requires `patterns` (`netclass_patterns`, exact net names or wildcards) -- not `nets` (`netclass_assignments`) alone -- for native `eeschema` and `kicad-cli sch export svg|pdf` wire coloring and `wire_width`.
- `set_net_class`: extended with optional `schematic_color`, `pcb_color`, `wire_width`, `patterns`.
- `set_schematic_wire_style`: apply per-wire/per-net `(stroke (width ...) (type ...) (color R G B A))` and junction coloring.
- `add_text` / `set_schematic_text_style`: font size, bold, italic, color, justify, `exclude_from_sim`.

### 3. Native KiCad 10 Groups, Shapes, Textboxes & Tables (`schematic.py`)
- `add_schematic_group` / `remove_schematic_group` / `list_schematic_groups`: native `(group "<name>" (uuid "...") (members ...))`. Automatically moves UUIDs out of any previous group to avoid KiCad `"Internal Group Data Error"`.
- `add_schematic_rectangle` / `add_schematic_polyline` / `list_schematic_graphics` / `remove_schematic_graphic`: background dashed/solid frames with translucent RGBA fills, spliced before `(symbol ...)` and `(wire ...)` for correct Z-order.
- `add_schematic_textbox`: native multi-line bordered/tinted `(text_box ...)`.
- `add_schematic_table` / `list_schematic_tables` / `remove_schematic_table`: native KiCad 9/10 `(table (column_count ...) (cells (table_cell ...)))` with custom `border_color` and `border_width`.
- `list_schematic_texts` / `remove_text` (by `text`, `uuid`, or `text_contains`).
- `set_title_block` / `get_title_block`: native KiCad `(title_block ...)` with `${VAR}` project variable support.
- `style_hierarchical_sheet`: native KiCad 10 `(sheet ... (stroke (color ...)) (fill (color ...)))` plus neat `Sheetname`/`Sheetfile` field anchoring.
- `set_project_text_variables` / `list_project_text_variables`: manage `.kicad_pro` `text_variables`.
- `upgrade_schematic`: atomic out-of-place `kicad-cli sch upgrade` to native KiCad 10 format (no leftover `.bak` by default).

### 4. Netclass Directives, Rule Areas & Buses (`schematic.py`)
- `add_netclass_directive`: native `(netclass_flag ...)` marker with `Netclass` and `Component Class` properties.
- `add_schematic_rule_area`: native `(rule_area (polyline ...))` with optional attached `(netclass_flag ...)`.
- `add_bus` / `list_buses` / `remove_bus` / `add_bus_entry` / `add_bus_alias` / `list_bus_aliases`.

### 5. KiCad 10 Design Variants & Variant/Theme CLI Exports (`project.py`, `schematic.py`)
- `manage_design_variants`: `list`, `add`, `remove`, `rename` variants in `.kicad_pro`.
- `set_component_variant`: write `(variant (name ...) (dnp ...) (in_bom ...) (on_board ...) (in_pos_files ...) (exclude_from_sim ...) (field (name ...) (value ...)))` inside symbol `(instances ...)`.
- `export_schematic`: extended with `variant`, `theme`, `black_and_white`, `draw_hop_over`, `no_background_color`, `pages`, `define_vars`.
- `export_bom`: extended with `variant`, `fields`, `labels`, `group_by`, `exclude_dnp`, `preset`.

### 6. KiCad 10 Symbol/Footprint Hygiene, PCB Creation, Design Blocks, `.kicad_dru`, `.kicad_jobset` & Checkers (`symbol.py`, `footprint.py`, `pcb.py`, `schematic.py`, `project.py`)
- `add_symbol`: extended with `is_local_power`, `hide_pin_names`, `hide_pin_numbers`, `duplicate_pin_numbers_are_jumpers`, `jumper_pin_groups`, and per-pin `alternates`.
- `export_symbol_pins_csv` / `import_symbol_pins_csv`.
- `normalize_footprints_klc`: CST-preserving KLC normalization (`F5.1`..`F9.3`) with `skip_anchor_recenter` and zero `.bak` files.
- `edit_footprint_pads`: CST-preserving pad mirroring (`mirror_pads_y`), targeted duplicate/spurious pad removal (`remove_pads_at`), and pad/drill resizing (`resize_pads`) with zero `.bak` files.
- `normalize_symbols_klc` / `sync_schematic_lib_symbols`: CST-preserving symbol KLC normalization (preserves all pin coordinates) and embedded schematic `(lib_symbols ...)` sync (supports both `Lib:Name` and bare unprefixed `Name` entries).
- `create_pcb` (native KiCad 10 `version 20260206` 2/4/6-layer board with Edge.Cuts, `aux_axis_origin`, and physical FR-4/ENIG stackup), `configure_pcb_stackup`, `upgrade_pcb`.
- `list_pcb_vias` (annular ring + IPC-4761 flags), `add_via` / `add_thermal_vias` with `ipc4761_type` (`default | tented | type_vii_filled_capped`).
- `add_pcb_group` / `list_pcb_groups` / `remove_pcb_group` (native KiCad 10 PCB groups).
- `run_drc` (`schematic_parity=True`, `all_track_errors=True`), `export_3d` (variant, perspective, rotate, floor, stackup colors, `no_dnp`, and automatic project-local `*.3dshapes` overlay via `extra_3dmodel_dirs`), `export_positions` (variant, `exclude_dnp`, `smd_only`, `use_drill_file_origin`), `export_ipc2581` (variant + BOM columns), `export_odb`, `export_ipcd356`.
- `run_klc_check` (supports `exclude_rules` and `exclude_dual_anchor_f6_2`), `run_kibot_preflight` (auto-populates `KICAD*`/`KICAD10_*` env dirs), and `export_interactive_bom` (handles empty PCB stubs cleanly).
- `export_design_block` / `place_design_block`: reusable sub-circuit stamps with `design_block.json` and optional native `(group ...)` wrapping.
- `add_custom_drc_rule` / `list_custom_drc_rules`: `.kicad_dru` `(version 1)` authoring.
- `create_jobset`: `.kicad_jobset` JSON authoring verified with `run_jobset`.

### 7. Live KiCad 10 IPC API Bridge (`ipc.py`)
- `get_kicad_ipc_status`: lazy `kipy` probe; reports live editor state or clean headless status without crashing.
- `live_kicad_variant_control`: control active/saved variants in a live KiCad 10 GUI session via `kipy.variants.VariantsCommandHandler`.
