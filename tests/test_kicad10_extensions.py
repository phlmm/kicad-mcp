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
