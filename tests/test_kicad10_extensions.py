"""End-to-end tests for KiCad 10 (10.0.8) extensions, validated with kicad-cli."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from mcp_server_kicad import _cst, ipc, project, schematic, symbol


def _cli_ok(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["kicad-cli", *args],
        capture_output=True,
        text=True,
        check=True,
    )


def _create_subsheet_project(tmp_path: Path):
    project.create_project(str(tmp_path), "demo")
    pro = tmp_path / "demo.kicad_pro"
    root = tmp_path / "demo.kicad_sch"
    sub = tmp_path / "sub.kicad_sch"
    project.create_schematic(str(sub))
    project.add_hierarchical_sheet(
        parent_schematic_path=str(root),
        sheet_name="Sub",
        sheet_file=str(sub),
        pins=[],
        x=50,
        y=50,
    )
    return pro, root, sub


def test_place_component_no_duplicate_instances_and_repair(tmp_path: Path):
    pro, _root, sub = _create_subsheet_project(tmp_path)
    schematic.place_component(
        lib_id="Device:R",
        reference="R1",
        value="10k",
        x=100,
        y=100,
        schematic_path=str(sub),
        project_path=str(pro),
    )
    tree = _cst.parse(sub.read_bytes()).lists[0]
    sym = next(s for s in tree.find_all("symbol"))
    inst = sym.find("instances")
    paths = [p.atoms[1].text for pr in inst.find_all("project") for p in pr.find_all("path")]
    assert len(paths) == 1, f"Expected 1 instance path, got {paths}"

    # Inject a duplicate (path ...) and verify repair_schematic_instances cleans it
    pr = inst.find("project")
    pr.insert_after(pr.find("path"), pr.find("path").copy())
    sub.write_bytes(_cst.serialize(tree))
    rep = schematic.repair_schematic_instances(str(sub))
    assert rep["symbols_repaired"] == 1
    assert rep["duplicate_paths_removed"] == 1
    tree2 = _cst.parse(sub.read_bytes()).lists[0]
    sym2 = next(s for s in tree2.find_all("symbol"))
    inst2 = sym2.find("instances")
    paths2 = [p.atoms[1].text for pr2 in inst2.find_all("project") for p in pr2.find_all("path")]
    assert len(paths2) == 1


def test_field_placement_and_component_flags(tmp_path: Path):
    project.create_project(str(tmp_path), "flags")
    sch = tmp_path / "flags.kicad_sch"
    schematic.place_component("Device:R", "R1", "10k", 100, 100, schematic_path=str(sch))
    schematic.set_component_field_placement(
        "R1",
        "Reference",
        x=104.14,
        y=96.52,
        rotation=0,
        font_size=1.5,
        bold=True,
        color="#C62828",
        schematic_path=str(sch),
    )
    schematic.set_component_flags(
        "R1",
        dnp=True,
        in_bom=True,
        on_board=True,
        in_pos_files=False,
        exclude_from_sim=True,
        body_style=1,
        schematic_path=str(sch),
    )
    out_svg = tmp_path / "out_svg"
    out_svg.mkdir()
    _cli_ok(["sch", "export", "svg", "--output", str(out_svg), str(sch)])
    assert list(out_svg.glob("*.svg"))


def test_project_netclass_colors_and_wire_style(tmp_path: Path):
    project.create_project(str(tmp_path), "colors")
    pro = tmp_path / "colors.kicad_pro"
    sch = tmp_path / "colors.kicad_sch"
    project.set_project_netclass(
        project_path=str(pro),
        name="PWR_HV_BUS",
        schematic_color="#C62828",
        pcb_color="#D32F2F",
        wire_width=10,
        bus_width=16,
        track_width=0.6,
        clearance=0.4,
        nets=["VBUS_24V"],
        patterns=["/*VBUS*"],
        net_colors={"VBUS_24V": "#C62828"},
    )
    listed = project.list_project_netclasses(str(pro))
    hv = next(c for c in listed["classes"] if c["name"] == "PWR_HV_BUS")
    assert hv["schematic_color"] == "rgba(198, 40, 40, 1.000)"
    assert hv["wire_width"] == 10
    assert listed["netclass_assignments"]["VBUS_24V"] == "PWR_HV_BUS"

    schematic.add_wires([{"x1": 50, "y1": 50, "x2": 100, "y2": 50}], schematic_path=str(sch))
    schematic.add_label("VBUS_24V", 50, 50, schematic_path=str(sch))
    schematic.set_schematic_wire_style(
        net_name="VBUS_24V",
        width=0.35,
        stroke_type="solid",
        color="#C62828",
        schematic_path=str(sch),
    )
    out_svg = tmp_path / "svg"
    out_svg.mkdir()
    _cli_ok(["sch", "export", "svg", "--output", str(out_svg), str(sch)])
    svg_txt = (out_svg / "colors.svg").read_text(encoding="utf-8")
    assert "#C62828" in svg_txt.upper()


def test_groups_rectangles_textbox_table_and_directives(tmp_path: Path):
    project.create_project(str(tmp_path), "visual")
    sch = tmp_path / "visual.kicad_sch"
    schematic.place_component("Device:R", "R1", "10k", 100, 100, schematic_path=str(sch))
    rect = schematic.add_schematic_rectangle(
        80,
        80,
        140,
        125,
        stroke_width=0.28,
        stroke_type="dash",
        stroke_color="#1565C0",
        fill_type="color",
        fill_color="rgba(21, 101, 192, 0.06)",
        background=True,
        schematic_path=str(sch),
    )
    # Verify background rectangle sits before symbol in file order
    raw = sch.read_text(encoding="utf-8")
    assert raw.index("(rectangle") < raw.index('\n\t(symbol\n') or raw.index("(rectangle") < raw.index("(symbol\n\t(lib_name")

    schematic.add_text(
        "[GRP_TEST] TEST STAGE\nAnnotated group header",
        82,
        83,
        font_size=1.8,
        bold=True,
        color="#1565C0",
        justify="left top",
        schematic_path=str(sch),
    )
    schematic.add_schematic_textbox(
        "Design Note: 50 Ohm controlled impedance.",
        150,
        80,
        55,
        20,
        stroke_color="#455A64",
        fill_type="color",
        fill_color="rgba(240, 244, 248, 0.9)",
        schematic_path=str(sch),
    )
    schematic.add_schematic_table(
        rows=[["Rail", "Nom", "Imax"], ["+3V3", "3.3V", "1.0A"], ["+1V8", "1.8V", "0.5A"]],
        x=150,
        y=110,
        column_widths=[20, 15, 15],
        header_fill_color="rgba(21, 101, 192, 0.15)",
        schematic_path=str(sch),
    )
    assert len(schematic.list_schematic_tables(str(sch))) == 1

    schematic.add_schematic_rule_area(
        80,
        135,
        140,
        165,
        netclass="HS_LVDS_CLK",
        component_class="DIFF_PAIR",
        schematic_path=str(sch),
    )
    schematic.add_bus(20, 60, 60, 60, schematic_path=str(sch))
    schematic.add_bus_entry(60, 60, 2.54, 2.54, schematic_path=str(sch))
    schematic.add_bus_alias("LVDS_ADC", ["D0_P", "D0_N", "D1_P", "D1_N"], schematic_path=str(sch))
    assert len(schematic.list_bus_aliases(str(sch))) == 1

    grp = schematic.add_schematic_group(
        "GRP_TEST",
        member_uuids=[rect["uuid"]],
        references=["R1"],
        schematic_path=str(sch),
    )
    assert grp["member_count"] == 2
    assert len(schematic.list_schematic_groups(str(sch))) == 1

    erc_out = tmp_path / "erc.json"
    subprocess.run(
        ["kicad-cli", "sch", "erc", "--format", "json", "--output", str(erc_out), str(sch)],
        check=False,
        capture_output=True,
    )
    assert erc_out.exists()
    out_svg = tmp_path / "svg"
    out_svg.mkdir()
    _cli_ok(["sch", "export", "svg", "--output", str(out_svg), str(sch)])
    svg_txt = (out_svg / "visual.svg").read_text(encoding="utf-8")
    assert "dasharray" in svg_txt.lower()


def test_design_variants_and_variant_exports(tmp_path: Path):
    project.create_project(str(tmp_path), "vars")
    pro = tmp_path / "vars.kicad_pro"
    sch = tmp_path / "vars.kicad_sch"
    schematic.place_component("Device:R", "R1", "10k", 100, 100, schematic_path=str(sch), project_path=str(pro))
    schematic.set_component_property("R1", "Footprint", "Resistor_SMD:R_0603_1608Metric", str(sch))
    project.manage_design_variants(str(pro), "add", name="PRO", description="Commercial grade")
    project.manage_design_variants(str(pro), "add", name="FOSS", description="Builder grade")
    schematic.set_component_variant(
        "R1",
        "FOSS",
        dnp=True,
        fields={"Value": "4k7"},
        schematic_path=str(sch),
    )
    bom_pro = schematic.export_bom(str(sch), str(tmp_path), variant="PRO", exclude_dnp=True)
    bom_foss = schematic.export_bom(str(sch), str(tmp_path), variant="FOSS", exclude_dnp=True)
    assert bom_pro.component_count == 1
    assert bom_foss.component_count == 0
    svg_res = schematic.export_schematic(
        format="svg",
        schematic_path=str(sch),
        output_dir=str(tmp_path / "svg_foss"),
        variant="FOSS",
        draw_hop_over=True,
    )
    assert svg_res.count == 1


def test_symbol_v10_csv_design_block_dru_jobset_and_ipc(tmp_path: Path):
    lib = tmp_path / "v10.kicad_sym"
    symbol.add_symbol(
        name="TEST_MCU",
        pins=[
            {
                "number": "1",
                "name": "PA0",
                "type": "bidirectional",
                "x": -7.62,
                "y": 0,
                "rotation": 0,
                "alternates": [{"name": "SPI1_SCK", "type": "bidirectional", "shape": "line"}],
            },
            {"number": "2", "name": "PB0", "type": "passive", "x": 7.62, "y": 0, "rotation": 180},
        ],
        hide_pin_numbers=False,
        duplicate_pin_numbers_are_jumpers=True,
        jumper_pin_groups=[["1", "2"]],
        symbol_lib_path=str(lib),
    )
    symbol.add_symbol(
        name="GND_LOCAL",
        pins=[{"number": "1", "name": "GND", "type": "power_in", "x": 0, "y": 0, "rotation": 90}],
        is_local_power=True,
        reference_prefix="#PWR",
        symbol_lib_path=str(lib),
    )
    csv_out = tmp_path / "pins.csv"
    symbol.export_symbol_pins_csv("TEST_MCU", str(csv_out), str(lib))
    symbol.import_symbol_pins_csv("TEST_MCU_CLONE", str(csv_out), symbol_lib_path=str(lib))
    assert "TEST_MCU_CLONE" in symbol.list_lib_symbols(str(lib))
    _cli_ok(["sym", "upgrade", "--force", str(lib)])

    project.create_project(str(tmp_path), "blk")
    sch = tmp_path / "blk.kicad_sch"
    schematic.place_component("Device:R", "R1", "10k", 80, 80, schematic_path=str(sch))
    exported = project.export_design_block(str(tmp_path / "blocks"), "pullup", references=["R1"], schematic_path=str(sch))
    assert (Path(exported["block_path"]) / "design_block.json").is_file()
    placed = project.place_design_block(exported["block_path"], dx=40, dy=0, ref_offset=10, as_group=True, schematic_path=str(sch))
    assert placed["placed_refs"] == ["R11"]
    assert placed["group_name"] == "GRP_PULLUP"

    dru = tmp_path / "blk.kicad_dru"
    project.add_custom_drc_rule(str(dru), "hv_clear", "(A.NetClass == 'PWR_HV_BUS')", [{"type": "clearance", "min": "1.2mm"}])
    rules = project.list_custom_drc_rules(str(dru))
    assert len(rules) == 1 and rules[0]["name"] == "hv_clear"

    js = tmp_path / "blk.kicad_jobset"
    project.create_jobset(str(js), outputs=[{"id": "j1", "type": "sch_pdf", "settings": {}}], description="test")
    assert json.loads(js.read_text(encoding="utf-8"))["meta"]["version"] == 0

    status = ipc.get_kicad_ipc_status()
    assert "connected" in status and "headless_mode" in status


def test_title_block_text_vars_sheet_style_upgrade_and_crud(tmp_path: Path):
    pro, root, sub = _create_subsheet_project(tmp_path)

    # Project text variables
    project.set_project_text_variables(
        str(pro),
        {"PROJECT_REV": "1.0", "ISSUE_DATE": "2026-12-26", "EDITION_SPEC": "0-28V nom (30V max)"},
    )
    tv = project.list_project_text_variables(str(pro))["text_variables"]
    assert tv["PROJECT_REV"] == "1.0"
    assert tv["EDITION_SPEC"] == "0-28V nom (30V max)"

    # Native title_block using text variables
    tb = schematic.set_title_block(
        title="Demo ${EDITION_SPEC}",
        date="${ISSUE_DATE}",
        rev="${PROJECT_REV}",
        company="PulseSMU",
        comments={"1": "License: CERN-OHL-S-2.0 OR Commercial"},
        schematic_path=str(root),
    )
    assert tb["title"] == "Demo ${EDITION_SPEC}"
    assert schematic.get_title_block(str(root))["comments"]["1"] == "License: CERN-OHL-S-2.0 OR Commercial"

    # list_schematic_texts + remove_text by uuid / substring
    schematic.add_text("LEGACY | 7-bit ASCII", 20, 20, schematic_path=str(root))
    schematic.add_text("Keep me", 20, 30, schematic_path=str(root))
    txts = schematic.list_schematic_texts(str(root))
    assert len(txts) == 2
    schematic.remove_text(text_contains="7-bit ASCII", schematic_path=str(root))
    txts_after = schematic.list_schematic_texts(str(root))
    assert len(txts_after) == 1 and txts_after[0]["text"] == "Keep me"
    schematic.remove_text(uuid=txts_after[0]["uuid"], schematic_path=str(root))
    assert schematic.list_schematic_texts(str(root)) == []

    # list_buses + remove_bus
    bus = schematic.add_bus(20, 50, 40, 50, schematic_path=str(root))
    assert len(schematic.list_buses(str(root))) == 1
    schematic.remove_bus(uuid=bus["uuid"], schematic_path=str(root))
    assert schematic.list_buses(str(root)) == []

    # add_schematic_table border_color + remove_schematic_table
    schematic.add_schematic_table(
        rows=[["ColA", "ColB"], ["1", "2"]],
        x=20,
        y=80,
        border_color="#4A5568",
        border_width=0.18,
        schematic_path=str(root),
    )
    assert len(schematic.list_schematic_tables(str(root))) == 1
    schematic.remove_schematic_table(all_tables=True, schematic_path=str(root))
    assert schematic.list_schematic_tables(str(root)) == []

    # style_hierarchical_sheet native stroke & fill color
    sheets = project.list_hierarchy(str(root))
    sheet_list = schematic.list_schematic_sheets(str(root))
    assert len(sheet_list) == 1
    project.style_hierarchical_sheet(
        sheet_uuid=sheet_list[0].uuid,
        schematic_path=str(root),
        stroke_width=0.38,
        stroke_type="solid",
        stroke_color="#195FD2",
        fill_color="rgba(25, 95, 210, 0.06)",
        anchor_fields=True,
    )
    out_svg = tmp_path / "svg_styled"
    out_svg.mkdir()
    _cli_ok(["sch", "export", "svg", "--output", str(out_svg), str(root)])
    svg_txt = (out_svg / "demo.svg").read_text(encoding="utf-8")
    assert "#195FD2" in svg_txt.upper()
    assert "0-28V nom (30V max)" in svg_txt
    assert sheets is not None

    # upgrade_schematic out-of-place to KiCad 10 (version 20260306) & strips legacy symbol_instances
    raw_root = root.read_text(encoding="utf-8")
    injected = raw_root[:-2] + '\n\t(symbol_instances\n\t\t(path "/deadbeef" (reference "R99") (unit 1) (value "1k") (footprint ""))\n\t)\n)\n'
    root.write_text(injected, encoding="utf-8")
    upg = schematic.upgrade_schematic(str(root), force=True, create_backup=False)
    assert upg["upgraded"] is True
    assert upg["after_version"] >= 20260101
    after_txt = root.read_text(encoding="utf-8")
    assert "(symbol_instances" not in after_txt
    assert not root.with_name(root.name + ".bak").exists()
    # Child sheet stays untouched when upgrading single root file
    assert sub.exists()
    upg_sub = schematic.upgrade_schematic(str(sub), force=True, create_backup=False)
    assert upg_sub["after_version"] >= 20260101


def test_set_component_property_updates_all_units(tmp_path: Path):
    project.create_project(str(tmp_path), "multi")
    sch = tmp_path / "multi.kicad_sch"
    schematic.place_component("Amplifier_Operational:LM2904", "U1", "OPA2145IDR", 80, 80, schematic_path=str(sch))
    schematic.place_component("Amplifier_Operational:LM2904", "U2", "OPA2145IDR", 120, 80, schematic_path=str(sch))
    raw = sch.read_text(encoding="utf-8")
    raw = raw.replace('(property "Reference" "U2"', '(property "Reference" "U1"')
    raw = raw.replace('(reference "U2")', '(reference "U1")')
    # Make the second symbol node unit 2 so KiCad accepts it as one multi-unit part
    idx = raw.rfind("(unit 1)")
    if idx != -1:
        raw = raw[:idx] + "(unit 2)" + raw[idx + len("(unit 1)"):]
    sch.write_text(raw, encoding="utf-8")
    msg = schematic.set_component_property("U1", "Value", "OPA2192IDR", schematic_path=str(sch))
    assert "2 units" in msg
    schematic.set_component_property("U1", "MPN", "OPA2192IDR", schematic_path=str(sch))
    comps = schematic.list_schematic_components(str(sch))
    assert len(comps) == 2
    assert all(c.value == "OPA2192IDR" for c in comps)
    after = sch.read_text(encoding="utf-8")
    assert after.count('"OPA2192IDR"') >= 4
    assert "OPA2145IDR" not in after


def test_run_klc_check_and_ibom_stub_and_kibot(tmp_path: Path):
    # 1. KLC check against a tiny minimal .kicad_sym library
    sym_dir = tmp_path / "sym"
    sym_dir.mkdir()
    sym_file = sym_dir / "Mini.kicad_sym"
    sym_file.write_text(
        '(kicad_symbol_lib (version 20251024) (generator "kicad_symbol_editor")\n'
        '  (symbol "R_TEST" (pin_names (offset 0)) (in_bom yes) (on_board yes)\n'
        '    (property "Reference" "R" (at 0 2.54 0) (effects (font (size 1.27 1.27))))\n'
        '    (property "Value" "R_TEST" (at 0 -2.54 0) (effects (font (size 1.27 1.27))))\n'
        '    (property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))\n'
        '    (property "Datasheet" "https://example.com" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))\n'
        '    (symbol "R_TEST_1_1"\n'
        '      (pin passive line (at -5.08 0 0) (length 2.54) (name "1" (effects (font (size 1.27 1.27)))) (number "1" (effects (font (size 1.27 1.27)))))\n'
        '      (pin passive line (at 5.08 0 180) (length 2.54) (name "2" (effects (font (size 1.27 1.27)))) (number "2" (effects (font (size 1.27 1.27)))))\n'
        '    )\n'
        '  )\n'
        ')\n',
        encoding="utf-8",
    )
    out_json = tmp_path / "klc_out.json"
    klc = project.run_klc_check(symbol_lib_path=str(sym_file), output_json_path=str(out_json))
    assert out_json.exists()
    assert klc["symbol_count"] >= 1

    # 2. export_interactive_bom gracefully handles empty PCB stub
    from mcp_server_kicad import pcb

    project.create_project(str(tmp_path), "mini")
    pcb_file = tmp_path / "mini.kicad_pcb"
    pcb_file.write_text('(kicad_pcb (version 20260306) (generator "pcbnew"))\n', encoding="utf-8")
    pcb_res = pcb.export_interactive_bom(pcb_path=str(pcb_file), output_dir=str(tmp_path / "ibom"))
    assert pcb_res["empty_pcb_stub"] is True
    assert pcb_res["returncode"] == 0

    # 3. run_kibot_preflight invokes KiBot and generates default YAML
    sch_file = tmp_path / "mini.kicad_sch"
    kb = project.run_kibot_preflight(str(sch_file), str(tmp_path / "kibot"), run_erc=True, run_drc=False)
    assert Path(kb["config_yaml"]).exists()
    assert kb["kibot_bin"].endswith("/kibot")

    # 4. create_pcb creates a native KiCad 10 (20260206) 6-layer PCB with closed Edge.Cuts + stackup
    six_pcb = tmp_path / "six_layer.kicad_pcb"
    cp = pcb.create_pcb(
        str(six_pcb),
        width_mm=80.0,
        height_mm=50.0,
        copper_layers=6,
        overwrite=True,
        aux_origin_x=20.0,
        aux_origin_y=70.0,
    )
    assert cp["copper_layers"] == 6 and cp["edge_cuts_segments"] == 4 and cp["version"] == 20260206
    pcb_txt = six_pcb.read_text(encoding="utf-8")
    assert "(version 20260206)" in pcb_txt and "(dielectric_constraints yes)" in pcb_txt
    assert "(aux_axis_origin 20 70)" in pcb_txt

    # IPC-4761 via attributes + list_pcb_vias + native PCB groups + DRC schematic_parity
    pcb.add_via(40.0, 40.0, size=0.6, drill=0.3, ipc4761_type="type_vii_filled_capped", pcb_path=str(six_pcb))
    pcb.add_via(42.0, 40.0, size=0.45, drill=0.2, ipc4761_type="tented", pcb_path=str(six_pcb))
    vias = pcb.list_pcb_vias(str(six_pcb))
    assert len(vias) == 2
    assert any(v["is_type_vii"] for v in vias)
    assert any(v["annular_ring"] == 0.125 and not v["is_type_vii"] for v in vias)
    pcb.add_pcb_group("PWR_STAGE", member_uuids=[vias[0]["uuid"]], pcb_path=str(six_pcb))
    grps = pcb.list_pcb_groups(str(six_pcb))
    assert len(grps) == 1 and grps[0]["name"] == "PWR_STAGE"
    pcb.remove_pcb_group("PWR_STAGE", pcb_path=str(six_pcb))
    assert pcb.list_pcb_groups(str(six_pcb)) == []
    drc_p = pcb.run_drc(str(six_pcb), output_dir=str(tmp_path), schematic_parity=True, all_track_errors=True)
    assert drc_p.parity_violations is not None
    assert not any(v.get("type") == "invalid_outline" for v in drc_p.violations)

    # 5. normalize_symbols_klc + sync_schematic_lib_symbols + normalize_footprints_klc
    from mcp_server_kicad import footprint, symbol

    ns = symbol.normalize_symbols_klc(str(sym_file))
    assert ns["updated_count"] >= 1
    assert "ki_fp_filters" in sym_file.read_text(encoding="utf-8")

    fp_dir = tmp_path / "Mini.pretty"
    fp_dir.mkdir()
    mod_file = fp_dir / "SMD_TEST.kicad_mod"
    mod_file.write_text(
        '(footprint "SMD_TEST"\n'
        '\t(layer "F.Cu")\n'
        '\t(property "Reference" "REF**" (at 0 -2 0) (layer "F.SilkS") (effects (font (size 1 1) (thickness 0.15))))\n'
        '\t(property "Value" "OLD" (at 0 2 0) (layer "F.Fab") (effects (font (size 1 1) (thickness 0.15))))\n'
        '\t(fp_line (start -1.005 -1.005) (end 1.005 -1.005) (stroke (width 0.1) (type solid)) (layer "F.SilkS"))\n'
        '\t(fp_rect (start -1.005 -1.005) (end 1.005 1.005) (stroke (width 0.1) (type solid)) (layer "F.CrtYd"))\n'
        '\t(pad "1" smd rect (at -0.5 0) (size 0.5 0.5) (layers "F.Cu" "F.Paste" "F.Mask"))\n'
        '\t(pad "2" smd rect (at 0.5 0) (size 0.5 0.5) (layers "F.Cu" "F.Paste" "F.Mask"))\n'
        ')\n',
        encoding="utf-8",
    )
    nf = footprint.normalize_footprints_klc(str(fp_dir))
    assert nf["updated_count"] == 1
    mod_txt = mod_file.read_text(encoding="utf-8")
    assert "${REFERENCE}" in mod_txt
    assert "roundrect" in mod_txt
    assert "${KICAD10_3DMODEL_DIR}/Mini.3dshapes/SMD_TEST.step" in mod_txt

    # sync_schematic_lib_symbols replaces both prefixed and bare unprefixed entries
    sync_sch = tmp_path / "sync.kicad_sch"
    sync_sch.write_text(
        '(kicad_sch (version 20260306) (generator "eeschema") (uuid "00000000-0000-0000-0000-000000000001")\n'
        '  (lib_symbols\n'
        '    (symbol "PulseSMU:R_TEST" (in_bom yes) (on_board yes))\n'
        '  )\n'
        ')\n',
        encoding="utf-8",
    )
    sr = schematic.sync_schematic_lib_symbols(str(sync_sch), str(sym_file), lib_prefix="PulseSMU")
    assert sr["replaced_count"] == 1
    assert "ki_fp_filters" in sync_sch.read_text(encoding="utf-8")

    sync_bare = tmp_path / "sync_bare.kicad_sch"
    sync_bare.write_text(
        '(kicad_sch (version 20260306) (generator "eeschema") (uuid "00000000-0000-0000-0000-000000000002")\n'
        '  (lib_symbols\n'
        '    (symbol "R_TEST" (in_bom yes) (on_board yes))\n'
        '  )\n'
        ')\n',
        encoding="utf-8",
    )
    sr_bare = schematic.sync_schematic_lib_symbols(str(sync_bare), str(sym_file), lib_prefix="PulseSMU")
    assert sr_bare["replaced_count"] == 1
    assert "ki_fp_filters" in sync_bare.read_text(encoding="utf-8")

    # run_klc_check supports exclude_rules
    klc_ex = project.run_klc_check(symbol_lib_path=str(sym_file), exclude_rules="S6.2,S5.2,S4.1")
    assert klc_ex["error_count"] == 0


def test_edit_footprint_pads_and_export_3d_overlay(tmp_path: Path):
    from mcp_server_kicad import footprint, pcb

    fp_dir = tmp_path / "Custom.pretty"
    fp_dir.mkdir()
    mod = fp_dir / "PAIR_TEST.kicad_mod"
    mod.write_text(
        '(footprint "PAIR_TEST"\n'
        '\t(layer "F.Cu")\n'
        '\t(fp_circle (center -1.0 -2.0) (end -0.8 -2.0) (stroke (width 0.12) (type solid)) (layer "F.SilkS"))\n'
        '\t(pad "1" smd roundrect (at -1.0 -2.4) (size 0.4 1.2) (layers "F.Cu" "F.Mask" "F.Paste") (roundrect_rratio 0.25))\n'
        '\t(pad "2" smd roundrect (at -1.0 2.4) (size 0.4 1.2) (layers "F.Cu" "F.Mask" "F.Paste") (roundrect_rratio 0.25))\n'
        '\t(pad "B1" thru_hole circle (at 2.0 -2.54) (size 0.7 0.7) (drill 0.35) (layers "*.Cu" "*.Mask"))\n'
        '\t(pad "B1" thru_hole circle (at 2.8 -2.54) (size 0.7 0.7) (drill 0.4) (layers "*.Cu" "*.Mask"))\n'
        ')\n',
        encoding="utf-8",
    )
    res = footprint.edit_footprint_pads(
        str(mod),
        mirror_pads_y=True,
        remove_pads_at=[{"number": "B1", "x": 2.0, "y": -2.54}],
        resize_pads=[{"numbers": ["B1"], "pad_type": "thru_hole", "size_x": 0.65, "size_y": 0.65, "drill": 0.35}],
        set_pads=[{"number": "2", "x": -1.0, "y": -2.95, "size_x": 0.2, "size_y": 0.8}],
    )
    assert res["removed_count"] == 1
    assert res["mirrored_count"] == 3
    assert res["resized_count"] == 1
    assert res["updated_pads_count"] == 1
    assert res["remaining_pads"] == 3
    info = footprint.get_footprint_info(str(mod))
    assert "Pad 1: smd roundrect @ (-1, 2.4)" in info
    assert "Pad 2: smd roundrect @ (-1, -2.95) size=(0.2, 0.8)" in info
    assert "Pad B1: thru_hole circle @ (2.8, 2.54) size=(0.65, 0.65)" in info

    # Verify export_3d local *.3dshapes discovery and STEP export
    shapes_dir = tmp_path / "libs" / "Custom.3dshapes"
    shapes_dir.mkdir(parents=True)
    board_dir = tmp_path / "board"
    board_dir.mkdir()
    bpcb = board_dir / "ovl.kicad_pcb"
    pcb.create_pcb(str(bpcb), width_mm=20.0, height_mm=20.0, copper_layers=2, overwrite=True)
    assert shapes_dir in pcb._collect_local_3dshapes(str(bpcb))
    step_res = pcb.export_3d(format="step", pcb_path=str(bpcb), output_dir=str(board_dir))
    assert step_res.format == "step" and step_res.size_bytes > 0


def test_delete_custom_dnp_property_unshadows_variant_bom(tmp_path: Path):
    import csv

    project.create_project(str(tmp_path), "dnpvar")
    pro = tmp_path / "dnpvar.kicad_pro"
    sch = tmp_path / "dnpvar.kicad_sch"
    project.manage_design_variants(action="add", name="FOSS", project_path=str(pro))
    project.manage_design_variants(action="add", name="PRO", project_path=str(pro))

    schematic.place_component("Device:R", "R1", "10k", 80, 80, schematic_path=str(sch), project_path=str(pro))
    schematic.set_component_property("R1", "DNP", "1", schematic_path=str(sch))
    # Note: In KiCad 10.0.8, passing in_bom inside (variant ...) triggers an upstream
    # kicad-cli BOM export bug; keep base (in_bom yes) and control DNP via dnp=True/False.
    schematic.set_component_variant("R1", "FOSS", dnp=True, schematic_path=str(sch))
    schematic.set_component_variant("R1", "PRO", dnp=False, schematic_path=str(sch))

    # Delete custom DNP property so KiCad native ${DNP} resolves per-variant
    msg = schematic.set_component_property("R1", "DNP", "", schematic_path=str(sch), delete_if_empty=True)
    assert "Removed 1 'DNP'" in msg
    assert '(property "DNP"' not in sch.read_text(encoding="utf-8")

    # Verify protected standard property is NOT removed
    schematic.set_component_property("R1", "Value", "", schematic_path=str(sch), delete_if_empty=True)
    assert '(property "Value"' in sch.read_text(encoding="utf-8")
    schematic.set_component_property("R1", "Value", "10k", schematic_path=str(sch))

    out_dir = tmp_path / "bom"
    bom_pro = schematic.export_bom(
        schematic_path=str(sch),
        output_dir=str(out_dir),
        variant="PRO",
        fields="Reference,Value,${DNP}",
        labels="Refs,Value,DNP",
    )
    with Path(bom_pro.path).open(encoding="utf-8") as f:
        rows_pro = list(csv.DictReader(f))
    assert len(rows_pro) == 1 and rows_pro[0]["DNP"] == ""

    bom_foss = schematic.export_bom(
        schematic_path=str(sch),
        output_dir=str(out_dir),
        variant="FOSS",
        fields="Reference,Value,${DNP}",
        labels="Refs,Value,DNP",
        exclude_dnp=True,
    )
    with Path(bom_foss.path).open(encoding="utf-8") as f:
        rows_foss = list(csv.DictReader(f))
    assert len(rows_foss) == 0


def test_m5_batch_move_circle_rules_and_silkscreen(tmp_path: Path):
    from mcp_server_kicad import pcb

    project.create_project(str(tmp_path), "m5test")
    pro = tmp_path / "m5test.kicad_pro"
    r_res = project.set_project_board_design_rules(
        str(pro),
        min_through_hole_diameter=0.20,
        min_via_diameter=0.45,
        min_track_width=0.10,
        min_clearance=0.10,
    )
    assert r_res["rules"]["min_through_hole_diameter"] == 0.20

    pcb_p = tmp_path / "m5test.kicad_pcb"
    pcb.create_pcb(str(pcb_p), width_mm=60.0, height_mm=40.0, origin_x=10.0, origin_y=10.0, copper_layers=6, overwrite=True)
    pcb.add_pcb_circle(15.0, 15.0, 1.6, layer="Edge.Cuts", width=0.05, pcb_path=str(pcb_p))
    assert "gr_circle" in pcb_p.read_text(encoding="utf-8")

    # Place two stock footprints via minimal injected library
    pretty = tmp_path / "T.pretty"
    pretty.mkdir()
    (pretty / "R0402.kicad_mod").write_text(
        '(footprint "R0402" (version 20240108) (generator "t") (layer "F.Cu")\n'
        '  (property "Reference" "REF**" (at 0 -1.2 0) (layer "F.SilkS") (effects (font (size 1 1) (thickness 0.15))))\n'
        '  (property "Value" "R" (at 0 1.2 0) (layer "F.Fab") (effects (font (size 1 1) (thickness 0.15))))\n'
        '  (fp_line (start -0.5 -0.25) (end 0.5 -0.25) (stroke (width 0.12) (type solid)) (layer "F.SilkS"))\n'
        '  (pad "1" smd roundrect (at -0.5 0) (size 0.6 0.6) (layers "F.Cu" "F.Mask" "F.Paste") (roundrect_rratio 0.25))\n'
        '  (pad "2" smd roundrect (at 0.5 0) (size 0.6 0.6) (layers "F.Cu" "F.Mask" "F.Paste") (roundrect_rratio 0.25))\n'
        ')\n',
        encoding="utf-8",
    )
    pcb.place_footprint("R1", "10k", 25.0, 25.0, library=str(pretty), footprint="R0402", pcb_path=str(pcb_p))
    pcb.place_footprint("R2", "20k", 28.0, 25.0, library=str(pretty), footprint="R0402", pcb_path=str(pcb_p))

    bm = pcb.batch_move_footprints(
        [
            {"reference": "R1", "x": 30.0, "y": 25.0, "rotation": 90.0, "layer": "F.Cu"},
            {"reference": "R2", "x": 35.0, "y": 25.0, "rotation": 0.0, "layer": "B.Cu"},
        ],
        pcb_path=str(pcb_p),
    )
    assert bm["moved_count"] == 2
    ns = pcb.normalize_pcb_silkscreen_and_fields(str(pcb_p))
    assert ns["refs_updated"] == 2
    assert ns["trimmed_silk_items"] >= 1
    drc = pcb.run_drc(str(pcb_p), output_dir=str(tmp_path))
    silk_v = [v for v in drc.violations if "silk" in str(v.get("type", ""))]
    assert silk_v == []

    # clear_custom_drc_rules resets .kicad_dru deterministically
    project.add_custom_drc_rule(
        str(pro),
        "tmp_rule",
        "A.Type == 'Track'",
        [{"type": "track_width", "min": "0.15mm"}],
    )
    assert len(project.list_custom_drc_rules(str(pro))) == 1
    project.clear_custom_drc_rules(str(pro))
    assert project.list_custom_drc_rules(str(pro)) == []

    # KiCad 10 unconnected-(...) '/' -> '{slash}' normalization in _netlist_import
    from mcp_server_kicad import _netlist_import

    xml_p = tmp_path / "slash_net.xml"
    xml_p.write_text(
        '<export version="E">'
        '  <design><tool>Eeschema 10.0.8</tool></design>'
        '  <components><comp ref="U1"><value>IC</value><footprint>T:R0402</footprint></comp></components>'
        '  <nets><net code="1" name="unconnected-(U1-ON/OFF-Pad4)"><node ref="U1" pin="1"/></net></nets>'
        '</export>',
        encoding="utf-8",
    )
    _, nets = _netlist_import.parse_netlist(str(xml_p))
    assert nets[0]["name"] == "unconnected-(U1-ON{slash}OFF-Pad4)"

    # Multi-unit letter-suffix BOM healing (U26B?,U26B?,U26B? -> U26B, Qty=1)
    healed_dir = tmp_path / "heal"
    healed_dir.mkdir()
    project.create_project(str(healed_dir), "hu")
    hpro = healed_dir / "hu.kicad_pro"
    hsch = healed_dir / "hu.kicad_sch"
    project.manage_design_variants(action="add", name="FOSS", project_path=str(hpro))
    project.manage_design_variants(action="add", name="PRO", project_path=str(hpro))
    schematic.place_component("Device:R", "U26B", "10k", 80, 80, schematic_path=str(hsch), project_path=str(hpro))
    schematic.set_component_property("U26B", "Footprint", "Resistor_SMD:R_0402_1005Metric", schematic_path=str(hsch))
    schematic.place_component("Device:R", "R501", "1k", 90, 80, schematic_path=str(hsch), project_path=str(hpro))
    schematic.set_component_property("R501", "Footprint", "Resistor_SMD:R_0402_1005Metric", schematic_path=str(hsch))
    schematic.set_component_variant("R501", "FOSS", dnp=True, schematic_path=str(hsch))
    schematic.set_component_variant("R501", "PRO", dnp=False, fields={"Value": "1k_PRO"}, schematic_path=str(hsch))
    hbom = schematic.export_bom(
        schematic_path=str(hsch),
        output_dir=str(healed_dir / "bom"),
        variant="PRO",
        fields="Reference,Value,${QUANTITY}",
        labels="Refs,Value,Qty",
        group_by="Value",
    )
    assert "U26B?" not in Path(hbom.path).read_text(encoding="utf-8")

    # update_pcb_from_schematic syncs KiCad 10 (variant (name ...) (dnp yes|no) (field ...)) onto PCB footprints
    hpcb = healed_dir / "hu.kicad_pcb"
    pcb.create_pcb(str(hpcb), width_mm=30.0, height_mm=30.0, copper_layers=2, overwrite=True)
    pcb.update_pcb_from_schematic(schematic_path=str(hsch), pcb_path=str(hpcb), project_path=str(hpro))
    hpcb_txt = hpcb.read_text(encoding="utf-8")
    assert '(variant (name "FOSS") (dnp yes))' in hpcb_txt
    assert '(variant (name "PRO") (dnp no) (field (name "Value") (value "1k_PRO")))' in hpcb_txt
    pos_foss = pcb.export_positions(pcb_path=str(hpcb), output_dir=str(healed_dir), variant="FOSS", exclude_dnp=True, smd_only=False)
    assert "R501" not in Path(pos_foss.path).read_text(encoding="utf-8")
    pos_pro = pcb.export_positions(pcb_path=str(hpcb), output_dir=str(healed_dir), variant="PRO", exclude_dnp=True, smd_only=False)
    pos_pro_txt = Path(pos_pro.path).read_text(encoding="utf-8")
    assert "R501" in pos_pro_txt and "1k_PRO" in pos_pro_txt





