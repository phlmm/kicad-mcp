"""KiCad symbol library MCP server."""

import csv
import math
from pathlib import Path

from mcp.server.mcpserver.exceptions import ToolError

import mcp_server_kicad._cst as _cst
from mcp_server_kicad._cst import SCH_IU_PER_MM, _fill_at, _num, _numish, _snap
from mcp_server_kicad._shared import (
    _ADDITIVE,
    _DESTRUCTIVE,
    _EXPORT,
    _READ_ONLY,
    OUTPUT_DIR,
    SYM_LIB_PATH,
    _atomic_write,
    _backup_for_external_write,
    _check_rotation,
    _ensure_dir,
    _open_sym_lib,
    _require_kicad_path,
    _run_cli,
    _upgrade_out_of_place,
    build_server,
)
from mcp_server_kicad.models import MultiFileExportResult, RectangleSpec, SymbolPinSpec

mcp = build_server(
    "kicad-symbol",
    instructions=(
        "KiCad symbol library tools for browsing, inspecting, exporting,"
        " upgrading, and authoring symbol libraries.\n\n"
        "CRITICAL RULES:\n"
        "- NEVER read, edit, or write .kicad_sym files directly. Use these"
        " MCP tools for all symbol library operations.\n"
        "- NEVER run kicad-cli commands directly. Use export_symbol_svg and"
        " upgrade_symbol_lib instead.\n"
        "- Use list_lib_symbols to browse, get_symbol_info to inspect pin"
        " details, add_symbol to create new symbols."
        " Do NOT grep inside .kicad_sym files."
    ),
)

_VALID_PIN_TYPES = {
    "input",
    "output",
    "bidirectional",
    "passive",
    "power_in",
    "power_out",
    "tri_state",
    "open_collector",
    "open_emitter",
    "unconnected",
    "free",
}


# ── CST substrate ─────────────────────────────────────────────────
#
# Both templates are verbatim `kicad-cli sym upgrade` output from KiCad
# 9.0.8, with only the parameter slots blanked (slice 17). What KiCad
# writes and kiutils did not: version 20241209 with a quoted generator and
# a (generator_version "9.0"), tab indent, properties with no (id N),
# (hide yes) inside effects instead of a bare hide, an (effects ...) block
# on every pin name and number, and the (exclude_from_sim no) /
# (embedded_fonts no) shape tokens.
#
# (pin_names (offset X)) is in the template because KiCad writes it
# whenever the offset differs from its 0.508 mm default, and strips it at
# the default; the builder does the same. kiutils emitted it only when its
# unused pinNames flag was set, so the pin_names_offset parameter was a
# silent no-op before this slice.

_SYM_LIB_TPL = (
    b"(kicad_symbol_lib\n"
    b"\t(version 20241209)\n"
    b'\t(generator "kicad_symbol_editor")\n'
    b'\t(generator_version "9.0")\n'
    b")\n"
)

_DEFAULT_PIN_NAMES_OFFSET = 0.508

_LIB_SYMBOL_TPL = _cst.parse(
    b'(symbol "NAME"\n'
    b"\t\t(power)\n"
    b"\t\t(pin_names\n"
    b"\t\t\t(offset 0.508)\n"
    b"\t\t)\n"
    b"\t\t(exclude_from_sim no)\n"
    b"\t\t(in_bom yes)\n"
    b"\t\t(on_board yes)\n"
    b'\t\t(property "Reference" "U"\n'
    b"\t\t\t(at 0 -1.27 0)\n"
    b"\t\t\t(effects\n"
    b"\t\t\t\t(font\n"
    b"\t\t\t\t\t(size 1.27 1.27)\n"
    b"\t\t\t\t)\n"
    b"\t\t\t)\n"
    b"\t\t)\n"
    b'\t\t(property "Value" "NAME"\n'
    b"\t\t\t(at 0 1.27 0)\n"
    b"\t\t\t(effects\n"
    b"\t\t\t\t(font\n"
    b"\t\t\t\t\t(size 1.27 1.27)\n"
    b"\t\t\t\t)\n"
    b"\t\t\t)\n"
    b"\t\t)\n"
    b'\t\t(property "Footprint" ""\n'
    b"\t\t\t(at 0 0 0)\n"
    b"\t\t\t(effects\n"
    b"\t\t\t\t(font\n"
    b"\t\t\t\t\t(size 1.27 1.27)\n"
    b"\t\t\t\t)\n"
    b"\t\t\t\t(hide yes)\n"
    b"\t\t\t)\n"
    b"\t\t)\n"
    b'\t\t(property "Datasheet" ""\n'
    b"\t\t\t(at 0 0 0)\n"
    b"\t\t\t(effects\n"
    b"\t\t\t\t(font\n"
    b"\t\t\t\t\t(size 1.27 1.27)\n"
    b"\t\t\t\t)\n"
    b"\t\t\t\t(hide yes)\n"
    b"\t\t\t)\n"
    b"\t\t)\n"
    b'\t\t(symbol "NAME_0_1"\n'
    b"\t\t\t(rectangle\n"
    b"\t\t\t\t(start 0 0)\n"
    b"\t\t\t\t(end 0 0)\n"
    b"\t\t\t\t(stroke\n"
    b"\t\t\t\t\t(width 0.254)\n"
    b"\t\t\t\t\t(type default)\n"
    b"\t\t\t\t)\n"
    b"\t\t\t\t(fill\n"
    b"\t\t\t\t\t(type background)\n"
    b"\t\t\t\t)\n"
    b"\t\t\t)\n"
    b"\t\t)\n"
    b'\t\t(symbol "NAME_1_1"\n'
    b"\t\t\t(pin passive line\n"
    b"\t\t\t\t(at 0 0 0)\n"
    b"\t\t\t\t(length 2.54)\n"
    b'\t\t\t\t(name "~"\n'
    b"\t\t\t\t\t(effects\n"
    b"\t\t\t\t\t\t(font\n"
    b"\t\t\t\t\t\t\t(size 1.27 1.27)\n"
    b"\t\t\t\t\t\t)\n"
    b"\t\t\t\t\t)\n"
    b"\t\t\t\t)\n"
    b'\t\t\t\t(number "1"\n'
    b"\t\t\t\t\t(effects\n"
    b"\t\t\t\t\t\t(font\n"
    b"\t\t\t\t\t\t\t(size 1.27 1.27)\n"
    b"\t\t\t\t\t\t)\n"
    b"\t\t\t\t\t)\n"
    b"\t\t\t\t)\n"
    b"\t\t\t)\n"
    b"\t\t)\n"
    b"\t\t(embedded_fonts no)\n"
    b"\t)"
).lists[0]


def _child_text(node, name: str) -> str:
    """Text of the first atom under child list *name*, or "" when absent."""
    child = node.find(name)
    return child.atoms[1].text if child is not None else ""


def _repeat(parent, model, count: int) -> list:
    """Replace *model* with *count* copies of itself, in place."""
    made = []
    ref = model
    for _ in range(count):
        clone = model.copy()
        parent.insert_after(ref, clone)
        made.append(clone)
        ref = clone
    parent.remove_child(model)
    return made


# ── Library browsing ──────────────────────────────────────────────


@mcp.tool(annotations=_READ_ONLY)
def list_lib_symbols(symbol_lib_path: str = SYM_LIB_PATH) -> str:
    """List all symbols in a .kicad_sym library file.

    Args:
        symbol_lib_path: Path to .kicad_sym file. Optional; omit to use the configured default.
    """
    _, root = _open_sym_lib(symbol_lib_path)
    lines = []
    for entry in root.find_all("symbol"):
        # Pins live in the unit sub-symbols, never on the entry itself.
        pin_count = sum(len(unit.find_all("pin")) for unit in entry.find_all("symbol"))
        lines.append(f"{entry.atoms[1].text} ({pin_count} pins)")
    return "\n".join(lines) if lines else "No symbols found."


@mcp.tool(annotations=_READ_ONLY, title="Symbol details from a library file")
def get_symbol_info(symbol_name: str, symbol_lib_path: str = SYM_LIB_PATH) -> str:
    """Get detailed pin and property info for a symbol in a library.

    Args:
        symbol_name: Symbol name (e.g. "LM7805")
        symbol_lib_path: Path to .kicad_sym file. Optional; omit to use the configured default.
    """
    _, root = _open_sym_lib(symbol_lib_path)
    for entry in root.find_all("symbol"):
        if entry.atoms[1].text != symbol_name:
            continue
        lines = [f"Symbol: {symbol_name}"]
        for prop in entry.find_all("property"):
            lines.append(f"  {prop.atoms[1].text}: {prop.atoms[2].text}")
        for unit in entry.find_all("symbol"):
            for pin in unit.find_all("pin"):
                at = pin.find("at")
                angle = _numish(at.atoms[3].text) if len(at.atoms) > 3 else 0
                lines.append(
                    f"  Pin {_child_text(pin, 'number')}: {_child_text(pin, 'name')} "
                    f"({pin.atoms[1].text}) "
                    f"@ ({_numish(at.atoms[1].text)}, {_numish(at.atoms[2].text)}) rot={angle}"
                )
        return "\n".join(lines)
    raise ToolError(
        f"'{symbol_name}' not found in {symbol_lib_path}."
        " Use list_lib_symbols to see what the library contains."
    )


# ── Symbol authoring ─────────────────────────────────────────────


def _auto_body_rect(pins_data: list[SymbolPinSpec]) -> tuple[float, float, float, float]:
    """Compute a body rectangle from pin body-attachment points.

    Each pin extends from its position toward the body.  The body-end
    coordinate is ``position + length`` in the direction of the pin angle.
    The rectangle encloses all body-end points with a minimum size guarantee.
    """
    body_xs: list[float] = []
    body_ys: list[float] = []
    for p in pins_data:
        x, y = float(p.get("x", 0)), float(p.get("y", 0))
        length = float(p.get("length", 2.54))
        angle_rad = math.radians(float(p.get("rotation", 0)))
        body_xs.append(x + length * math.cos(angle_rad))
        body_ys.append(y + length * math.sin(angle_rad))

    if not body_xs:
        return (-2.54, -2.54, 2.54, 2.54)

    min_x, max_x = min(body_xs), max(body_xs)
    min_y, max_y = min(body_ys), max(body_ys)

    # Ensure minimum 2.54 mm in each dimension
    if max_x - min_x < 2.54:
        cx = (min_x + max_x) / 2
        min_x, max_x = cx - 1.27, cx + 1.27
    if max_y - min_y < 2.54:
        cy = (min_y + max_y) / 2
        min_y, max_y = cy - 1.27, cy + 1.27

    return (round(min_x, 4), round(min_y, 4), round(max_x, 4), round(max_y, 4))


@mcp.tool(annotations=_ADDITIVE)
def add_symbol(
    name: str,
    pins: list[SymbolPinSpec],
    reference_prefix: str = "U",
    is_power: bool = False,
    is_local_power: bool = False,
    hide_pin_names: bool = False,
    hide_pin_numbers: bool = False,
    duplicate_pin_numbers_are_jumpers: bool = False,
    jumper_pin_groups: list[list[str]] | None = None,
    pin_names_offset: float = 0.508,
    in_bom: bool = True,
    on_board: bool = True,
    footprint: str = "",
    datasheet: str = "~",
    rectangles: list[RectangleSpec] | None = None,
    overwrite: bool = False,
    symbol_lib_path: str = SYM_LIB_PATH,
) -> str:
    """Add a new symbol definition to a .kicad_sym library.

    Creates a complete symbol with pins and body graphics.  If the library
    file does not exist it will be created.

    Args:
        name: Symbol name (e.g. "MP4572GQB-P", "TLV75733PDBVR")
        pins: Pin definitions -- list of dicts, each with keys:
            number (str): pin number, e.g. "1"
            name (str): pin name, e.g. "VIN" ("~" for unnamed)
            type (str): electrical type -- "input", "output", "bidirectional",
              "passive", "power_in", "power_out", "tri_state",
              "open_collector", "open_emitter", "unconnected", "free"
            x (float): X position in mm (default 0)
            y (float): Y position in mm (default 0)
            rotation (float): angle 0/90/180/270 (default 0)
            length (float): pin length in mm (default 2.54)
            shape (str): optional pin graphic shape (default "line")
            alternates (list[dict]): optional KiCad alternate pin functions
              [{"name": "SPI1_SCK", "type": "bidirectional", "shape": "line"}]
        reference_prefix: Reference prefix e.g. "U", "R", "C" (default "U")
        is_power: True for global power symbols (default False)
        is_local_power: True for KiCad 10 local power symbols (default False)
        hide_pin_names: Hide pin name labels (default False)
        hide_pin_numbers: Hide pin numbers (default False)
        duplicate_pin_numbers_are_jumpers: Treat duplicate pin numbers as jumpers
        jumper_pin_groups: Optional KiCad 10 jumper pin groups e.g. [["1", "2"]]
        pin_names_offset: Pin name label offset in mm (default 0.508)
        in_bom: Include in BOM (default True)
        on_board: Place on board (default True)
        footprint: Default footprint e.g. "Package_SO:SOIC-8" (default "")
        datasheet: Datasheet URL (default "~")
        rectangles: Optional body rectangle(s) -- list of dicts with keys:
            x1, y1, x2, y2 (float): corner coordinates in mm
            fill (str): "none", "background", or "outline" (default "background")
            If omitted, a rectangle is auto-computed from pin positions.
        symbol_lib_path: Path to .kicad_sym file. Optional; omit to use the configured default.
    """
    if not name:
        raise ToolError("symbol name is required.")
    if not pins:
        raise ToolError("at least one pin is required.")
    if not symbol_lib_path:
        raise ToolError("symbol_lib_path is required.")

    # Validate pins
    for i, p in enumerate(pins):
        for key in ("number", "name", "type"):
            if key not in p:
                raise ToolError(f"pin {i} missing required key '{key}'.")
        if p["type"] not in _VALID_PIN_TYPES:
            raise ToolError(
                f"pin {i} has invalid type '{p['type']}'. Valid: {sorted(_VALID_PIN_TYPES)}"
            )

    # Load or create the library. Existing bytes are never reformatted: the
    # new symbol is one spliced span and everything else reaches disk as-is.
    lib_path = Path(symbol_lib_path)
    if lib_path.exists():
        tree, root = _open_sym_lib(str(lib_path))
        for existing in list(root.find_all("symbol")):
            if existing.atoms[1].text == name:
                if overwrite:
                    root.remove_child(existing)
                else:
                    raise ToolError(f"symbol '{name}' already exists in {symbol_lib_path}.")
    else:
        _ensure_dir(lib_path.parent, "parent directory")
        tree = _cst.parse(_SYM_LIB_TPL)
        root = tree.lists[0]

    node = _LIB_SYMBOL_TPL.copy()
    node.atoms[1].set_text(name)
    power_node = node.find("power")
    if is_local_power:
        power_node.children.append(_cst.Atom(b"local", b" "))
    elif not is_power:
        node.remove_child(power_node)

    pin_numbers_anchor = node.find("pin_names")
    if hide_pin_numbers:
        pn_node = _cst.parse(b"(pin_numbers\n\t\t\t(hide yes)\n\t\t)").lists[0]
        node.insert_before(pin_numbers_anchor, pn_node, sep=b"\n\t\t")

    pin_names_offset = _snap(pin_names_offset, SCH_IU_PER_MM)
    pn_names = node.find("pin_names")
    if pin_names_offset == _DEFAULT_PIN_NAMES_OFFSET and not hide_pin_names:
        # KiCad omits the token at its own default; anything else it writes.
        node.remove_child(pn_names)
    else:
        if pin_names_offset == _DEFAULT_PIN_NAMES_OFFSET:
            pn_names.remove_child(pn_names.find("offset"))
        else:
            pn_names.find("offset").atoms[1].set_text(_num(pin_names_offset, SCH_IU_PER_MM))
        if hide_pin_names:
            pn_names.append_child(_cst.parse(b"(hide yes)").lists[0], b"\n\t\t\t")

    if duplicate_pin_numbers_are_jumpers:
        dup_node = _cst.parse(b"(duplicate_pin_numbers_are_jumpers yes)").lists[0]
        node.insert_before(node.find("exclude_from_sim"), dup_node, sep=b"\n\t\t")

    node.find("in_bom").atoms[1].set_text("yes" if in_bom else "no")
    node.find("on_board").atoms[1].set_text("yes" if on_board else "no")

    if jumper_pin_groups:
        jpg_parts = ["(jumper_pin_groups"]
        for grp in jumper_pin_groups:
            quoted = " ".join(
                '"' + str(pnum).replace("\\", "\\\\").replace('"', '\\"') + '"'
                for pnum in grp
            )
            jpg_parts.append(f"\n\t\t\t({quoted})")
        jpg_parts.append("\n\t\t)")
        jpg_node = _cst.parse("".join(jpg_parts).encode("utf-8")).lists[0]
        node.insert_after(node.find("on_board"), jpg_node)

    values = {
        "Reference": reference_prefix,
        "Value": name,
        "Footprint": footprint,
        "Datasheet": datasheet,
    }
    for prop in node.find_all("property"):
        prop.atoms[2].set_text(values[prop.atoms[1].text])

    unit0, unit1 = node.find_all("symbol")
    unit0.atoms[1].set_text(f"{name}_0_1")
    unit1.atoms[1].set_text(f"{name}_1_1")

    if rectangles:
        rects = rectangles
    else:
        auto_x1, auto_y1, auto_x2, auto_y2 = _auto_body_rect(pins)
        rects = [RectangleSpec(x1=auto_x1, y1=auto_y1, x2=auto_x2, y2=auto_y2)]
    for rect_node, r in zip(_repeat(unit0, unit0.find("rectangle"), len(rects)), rects):
        start, end = rect_node.find("start"), rect_node.find("end")
        start.atoms[1].set_text(_num(r["x1"], SCH_IU_PER_MM))
        start.atoms[2].set_text(_num(r["y1"], SCH_IU_PER_MM))
        end.atoms[1].set_text(_num(r["x2"], SCH_IU_PER_MM))
        end.atoms[2].set_text(_num(r["y2"], SCH_IU_PER_MM))
        rect_node.find("fill").find("type").atoms[1].set_text(r.get("fill", "background"))

    # Symbol pin angles are the same closed set as schematic rotations, and
    # were written verbatim the same way. Validate every pin before mutating
    # any of them, so a bad one in the middle cannot leave a half-built symbol.
    for p in pins:
        _check_rotation(float(p.get("rotation", 0)))

    for pin_node, p in zip(_repeat(unit1, unit1.find("pin"), len(pins)), pins):
        pin_node.atoms[1].set_text(p["type"])
        if p.get("shape"):
            pin_node.atoms[2].set_text(str(p["shape"]))
        _fill_at(
            pin_node,
            float(p.get("x", 0)),
            float(p.get("y", 0)),
            float(p.get("rotation", 0)),
            SCH_IU_PER_MM,
        )
        pin_node.find("length").atoms[1].set_text(_num(float(p.get("length", 2.54)), SCH_IU_PER_MM))
        pin_node.find("name").atoms[1].set_text(p["name"])
        pin_node.find("number").atoms[1].set_text(p["number"])
        for alt in p.get("alternates") or []:
            alt_name = str(alt.get("name", ""))
            alt_type = str(alt.get("type", p["type"]))
            alt_shape = str(alt.get("shape", "line"))
            if alt_name:
                if alt_type not in _VALID_PIN_TYPES:
                    raise ToolError(
                        f"alternate '{alt_name}' on pin {p['number']} has invalid type '{alt_type}'."
                    )
                alt_node = _cst.parse(b'(alternate "X" passive line)').lists[0]
                alt_node.atoms[1].set_text(alt_name)
                alt_node.atoms[2].set_text(alt_type)
                alt_node.atoms[3].set_text(alt_shape)
                pin_node.append_child(alt_node, b"\n\t\t\t\t")

    entries = root.find_all("symbol")
    if entries:
        root.insert_after(entries[-1], node)
    else:
        root.append_child(node, b"\n\t")
    _atomic_write(lib_path, _cst.serialize(tree))

    return f"Added symbol '{name}' ({len(pins)} pins) to {symbol_lib_path}"


@mcp.tool(annotations=_EXPORT)
def export_symbol_pins_csv(
    symbol_name: str,
    output_csv_path: str,
    symbol_lib_path: str = SYM_LIB_PATH,
) -> str:
    """Export a symbol's pins (including KiCad 10 alternates) to a CSV file.

    Args:
        symbol_name: Symbol name in the library
        output_csv_path: Destination CSV path
        symbol_lib_path: Path to .kicad_sym file. Optional; omit to use the configured default.
    """
    _, root = _open_sym_lib(symbol_lib_path)
    target = next((e for e in root.find_all("symbol") if e.atoms[1].text == symbol_name), None)
    if target is None:
        raise ToolError(f"'{symbol_name}' not found in {symbol_lib_path}.")

    rows: list[list[str]] = [
        ["number", "name", "type", "shape", "x", "y", "rotation", "length", "unit", "alternates"]
    ]
    for unit_node in target.find_all("symbol"):
        unit_label = unit_node.atoms[1].text
        unit_num = unit_label.rsplit("_", 2)[1] if unit_label.count("_") >= 2 else "1"
        for pin in unit_node.find_all("pin"):
            at = pin.find("at")
            length = pin.find("length")
            alts = [
                f"{a.atoms[1].text}:{a.atoms[2].text}:{a.atoms[3].text}"
                for a in pin.find_all("alternate")
                if len(a.atoms) >= 4
            ]
            rows.append(
                [
                    _child_text(pin, "number"),
                    _child_text(pin, "name"),
                    pin.atoms[1].text if len(pin.atoms) > 1 else "passive",
                    pin.atoms[2].text if len(pin.atoms) > 2 else "line",
                    str(_numish(at.atoms[1].text)) if at is not None else "0",
                    str(_numish(at.atoms[2].text)) if at is not None else "0",
                    str(_numish(at.atoms[3].text)) if at is not None and len(at.atoms) > 3 else "0",
                    str(_numish(length.atoms[1].text)) if length is not None else "2.54",
                    unit_num,
                    ";".join(alts),
                ]
            )

    out_path = Path(output_csv_path)
    _ensure_dir(out_path.parent, "parent directory")
    import io

    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerows(rows)
    _atomic_write(out_path, buf.getvalue().encode("utf-8"))
    return f"Exported {len(rows) - 1} pins of '{symbol_name}' to {out_path}"


@mcp.tool(annotations=_ADDITIVE)
def import_symbol_pins_csv(
    name: str,
    csv_path: str,
    reference_prefix: str = "U",
    footprint: str = "",
    datasheet: str = "~",
    symbol_lib_path: str = SYM_LIB_PATH,
) -> str:
    """Create a symbol in a .kicad_sym library from a CSV pin table.

    CSV columns: number,name,type,shape,x,y,rotation,length,unit,alternates
    where alternates is semicolon-separated 'ALT_NAME:type:shape'.

    Args:
        name: New symbol name
        csv_path: Source CSV pin table path
        reference_prefix: Reference prefix (default "U")
        footprint: Default footprint
        datasheet: Datasheet URL
        symbol_lib_path: Path to .kicad_sym file. Optional; omit to use the configured default.
    """
    src = Path(csv_path)
    if not src.is_file():
        raise ToolError(f"CSV file not found: {src}")
    pins: list[dict] = []
    with open(src, encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            alts = []
            raw_alts = (row.get("alternates") or "").strip()
            if raw_alts:
                for tok in raw_alts.split(";"):
                    tok = tok.strip()
                    if not tok:
                        continue
                    parts = tok.split(":")
                    alt_name = parts[0]
                    alt_type = parts[1] if len(parts) > 1 and parts[1] else row["type"]
                    alt_shape = parts[2] if len(parts) > 2 and parts[2] else "line"
                    alts.append({"name": alt_name, "type": alt_type, "shape": alt_shape})
            p_dict: dict = {
                "number": row["number"],
                "name": row["name"],
                "type": row["type"],
                "shape": (row.get("shape") or "line").strip() or "line",
                "x": float(row.get("x") or 0),
                "y": float(row.get("y") or 0),
                "rotation": float(row.get("rotation") or 0),
                "length": float(row.get("length") or 2.54),
            }
            if alts:
                p_dict["alternates"] = alts
            pins.append(p_dict)
    return add_symbol(
        name=name,
        pins=pins,
        reference_prefix=reference_prefix,
        footprint=footprint,
        datasheet=datasheet,
        symbol_lib_path=symbol_lib_path,
    )


# ── Export & upgrade (wraps kicad-cli) ────────────────────────────


@mcp.tool(annotations=_EXPORT)
def export_symbol_svg(
    symbol_lib_path: str = SYM_LIB_PATH, output_dir: str = OUTPUT_DIR
) -> MultiFileExportResult:
    """Export symbol library to SVG images.

    Args:
        symbol_lib_path: Path to .kicad_sym file. Optional; omit to use the configured default.
        output_dir: Output directory. Optional; omit to use the configured default.
    """
    _require_kicad_path(symbol_lib_path, "symbol library")
    out = output_dir or str(Path(symbol_lib_path).parent)
    _ensure_dir(out)
    _run_cli(["sym", "export", "svg", "--output", out, symbol_lib_path])
    svgs = sorted(Path(out).glob("*.svg"))
    return MultiFileExportResult(
        path=out,
        format="svg",
        files=[f.name for f in svgs],
        count=len(svgs),
    )


@mcp.tool(annotations=_DESTRUCTIVE)
def upgrade_symbol_lib(symbol_lib_path: str) -> str:
    """Upgrade a symbol library to current KiCad format.

    KiCad performs the migration, as it should, but it performs it on a copy:
    the result lands through the server's atomic write, so your library is
    replaced whole or not at all and can never be left truncated. A backup is
    still taken beside it at ``<name>.kicad_sym.bak``, and the result names it,
    because that is the undo for an upgrade that SUCCEEDED and is not something
    an atomic write can offer. There is exactly one, and every run overwrites it.

    Args:
        symbol_lib_path: Path to .kicad_sym file. Optional; omit to use the configured default.
    """
    _require_kicad_path(symbol_lib_path, "symbol library")
    backup = _backup_for_external_write(symbol_lib_path, "symbol library")
    changed = _upgrade_out_of_place(symbol_lib_path, "symbol library", ["sym", "upgrade"])
    if not changed:
        return f"{symbol_lib_path} is already in the current format; nothing was written."
    return f"Successfully upgraded {symbol_lib_path}. Previous version saved to {backup}"


def _ensure_prop_hidden(prop) -> bool:
    changed = False
    # KiCad 10 stores (hide yes) as a direct child of (property ...)
    direct_hide = prop.find("hide")
    if direct_hide is None:
        eff = prop.find("effects")
        hide_node = _cst.parse(b"(hide yes)").lists[0]
        if eff is not None:
            idx = prop.children.index(eff)
            hide_node.sep = b" "
            prop.children.insert(idx, hide_node)
        else:
            prop.append_child(hide_node, b" ")
        changed = True
    elif len(direct_hide.atoms) >= 2 and direct_hide.atoms[1].text != "yes":
        direct_hide.atoms[1].set_text("yes")
        changed = True
    effects = prop.find("effects")
    if effects is None:
        eff = _cst.parse(b"(effects (font (size 1.27 1.27)) (hide yes))").lists[0]
        prop.append_child(eff, b" ")
        return True
    hide = effects.find("hide")
    if hide is not None:
        if len(hide.atoms) >= 2 and hide.atoms[1].text == "no":
            hide.atoms[1].set_text("yes")
            changed = True
        return changed
    if any(c.kind == "atom" and c.text == "hide" for c in effects.children or ()):
        return changed
    effects.append_child(_cst.parse(b"(hide yes)").lists[0], b" ")
    return True


def _insert_hidden_prop(entry, prop_name: str, prop_val: str) -> None:
    pnode = _cst.parse(
        f'(property "{prop_name}" "{prop_val}"\n'
        f'\t\t\t(at 0 0 0)\n'
        f'\t\t\t(hide yes)\n'
        f'\t\t\t(effects\n'
        f'\t\t\t\t(font\n'
        f'\t\t\t\t\t(size 1.27 1.27)\n'
        f'\t\t\t\t)\n'
        f'\t\t\t\t(hide yes)\n'
        f'\t\t\t)\n'
        f'\t\t)'.encode()
    ).lists[0]
    pnode.sep = b"\n\t\t"
    units = entry.find_all("symbol")
    idx = entry.children.index(units[0]) if units else len(entry.children)
    entry.children.insert(idx, pnode)


@mcp.tool(annotations=_DESTRUCTIVE)
def normalize_symbols_klc(
    symbol_lib_path: str = SYM_LIB_PATH,
    default_datasheet: str = "~",
    datasheet_overrides: dict[str, str] | None = None,
    symbol_renames: dict[str, str] | None = None,
) -> dict:
    """Normalize symbols in a .kicad_sym library for KLC compliance via lossless CST.

    NEVER modifies any pin (at x y rot) coordinate, pin (length ...), graphic shape,
    or non-power pin visibility.

    - Power symbols ((power)): Reference="#PWR" hidden, Footprint="", no ki_fp_filters,
      single pin marked `hide`, pin name set to symbol name (without leading ~), empty
      pin number set to "1" (returned in pin_number_remaps so placed schematics can sync).
    - Non-power symbols: Footprint/Datasheet hidden, empty Datasheet filled with
      default_datasheet, missing ki_description/ki_keywords/ki_fp_filters populated,
      empty pin names replaced with "~" (KiCad blank display token, passes S4.1).

    Args:
        symbol_lib_path: Path to .kicad_sym library file
        default_datasheet: Fallback Datasheet value when empty (default "~")
    """
    import re

    sym_p = _require_kicad_path(symbol_lib_path, "symbol library")
    orig_bytes = Path(sym_p).read_bytes()
    tree, root = _open_sym_lib(sym_p)
    updated: list[str] = []
    pin_number_remaps: dict[str, dict[str, str]] = {}

    for entry in root.find_all("symbol"):
        name = entry.atoms[1].text
        is_power = entry.find("power") is not None
        props = {p.atoms[1].text: p for p in entry.find_all("property") if len(p.atoms) >= 3}
        changed = False
        if not is_power and symbol_renames and name in symbol_renames:
            new_name = symbol_renames[name]
            old_name = name
            entry.atoms[1].set_text(new_name)
            for unit in entry.find_all("symbol"):
                if len(unit.atoms) >= 2 and unit.atoms[1].text.startswith(f"{old_name}_"):
                    suffix = unit.atoms[1].text[len(old_name) + 1:]
                    unit.atoms[1].set_text(f"{new_name}_{suffix}")
            for pk in ("Value", "ki_keywords"):
                if pk in props and props[pk].atoms[2].text == old_name:
                    props[pk].atoms[2].set_text(new_name)
            name = new_name
            changed = True
        elif not is_power and symbol_renames and name in symbol_renames.values():
            old_names = [k for k, v in symbol_renames.items() if v == name]
            for pk in ("Value", "ki_keywords"):
                if pk in props and props[pk].atoms[2].text in old_names:
                    props[pk].atoms[2].set_text(name)
                    changed = True

        # Ensure Footprint & Datasheet exist and are hidden
        if "Footprint" in props:
            if _ensure_prop_hidden(props["Footprint"]):
                changed = True
            if is_power and props["Footprint"].atoms[2].text != "":
                props["Footprint"].atoms[2].set_text("")
                changed = True
        else:
            _insert_hidden_prop(entry, "Footprint", "")
            props = {p.atoms[1].text: p for p in entry.find_all("property") if len(p.atoms) >= 3}
            changed = True

        target_ds = (
            datasheet_overrides[name]
            if (not is_power and datasheet_overrides and name in datasheet_overrides)
            else None
        )
        if "Datasheet" in props:
            if _ensure_prop_hidden(props["Datasheet"]):
                changed = True
            if target_ds is not None and props["Datasheet"].atoms[2].text != target_ds:
                props["Datasheet"].atoms[2].set_text(target_ds)
                changed = True
            elif not is_power and props["Datasheet"].atoms[2].text == "":
                props["Datasheet"].atoms[2].set_text(default_datasheet)
                changed = True
        else:
            ds_val = "" if is_power else (target_ds if target_ds is not None else default_datasheet)
            _insert_hidden_prop(entry, "Datasheet", ds_val)
            props = {p.atoms[1].text: p for p in entry.find_all("property") if len(p.atoms) >= 3}
            changed = True

        # Ensure Description & ki_keywords
        clean_tokens = " ".join(
            t for t in re.split(r"[^A-Za-z0-9.+]+", name)
            if t and t.lower() not in {"and", "or", "the", "a", "an", "of", "in", "on", "at", "to", "with", "by", "for", "from"}
        ) or "PulseSMU"
        desc_text = "Power rail symbol" if is_power else "PulseSMU custom schematic symbol"
        if "Description" not in props:
            _insert_hidden_prop(entry, "Description", desc_text)
            changed = True
        elif props["Description"].atoms[2].text == "":
            props["Description"].atoms[2].set_text(desc_text)
            changed = True
        if "ki_keywords" not in props:
            _insert_hidden_prop(entry, "ki_keywords", clean_tokens if not is_power else "power rail")
            changed = True
        elif props["ki_keywords"].atoms[2].text == "":
            props["ki_keywords"].atoms[2].set_text(clean_tokens if not is_power else "power rail")
            changed = True

        if is_power:
            # Reference = #PWR hidden
            ref_p = props.get("Reference")
            if ref_p is not None:
                if ref_p.atoms[2].text != "#PWR":
                    ref_p.atoms[2].set_text("#PWR")
                    changed = True
                if _ensure_prop_hidden(ref_p):
                    changed = True
            # Strip ki_fp_filters if present
            for p in list(entry.find_all("property")):
                if len(p.atoms) >= 2 and p.atoms[1].text == "ki_fp_filters":
                    entry.children.remove(p)
                    changed = True
            # Single hidden power_in pin with matching name & number "1" if empty
            target_pname = name[1:] if name.startswith("~") else name
            pins = [pin for unit in entry.find_all("symbol") for pin in unit.find_all("pin")]
            if len(pins) == 1:
                pin = pins[0]
                # Replace bare atom `hide` with KiCad 10 `(hide yes)` list
                for c in list(pin.children or ()):
                    if c.kind == "atom" and c.text == "hide":
                        pin.children.remove(c)
                        changed = True
                pin_hide = pin.find("hide")
                if pin_hide is None:
                    name_node = pin.find("name")
                    hide_node = _cst.parse(b"(hide yes)").lists[0]
                    hide_node.sep = b" "
                    if name_node is not None:
                        pin.children.insert(pin.children.index(name_node), hide_node)
                    else:
                        pin.append_child(hide_node, b" ")
                    changed = True
                elif len(pin_hide.atoms) >= 2 and pin_hide.atoms[1].text != "yes":
                    pin_hide.atoms[1].set_text("yes")
                    changed = True
                p_name_node = pin.find("name")
                if p_name_node is not None and len(p_name_node.atoms) >= 2:
                    if p_name_node.atoms[1].text != target_pname:
                        p_name_node.atoms[1].set_text(target_pname)
                        changed = True
                p_num_node = pin.find("number")
                if p_num_node is not None and len(p_num_node.atoms) >= 2:
                    old_num = p_num_node.atoms[1].text
                    if old_num == "":
                        p_num_node.atoms[1].set_text("1")
                        pin_number_remaps[name] = {old_num: "1"}
                        changed = True
        else:
            # Populate ki_fp_filters when missing (S5.2); strip on GFX_ graphic symbols
            if name.startswith("GFX_"):
                for p in list(entry.find_all("property")):
                    if len(p.atoms) >= 2 and p.atoms[1].text == "ki_fp_filters":
                        entry.children.remove(p)
                        changed = True
            elif "ki_fp_filters" not in props:
                fp_val = props["Footprint"].atoms[2].text if "Footprint" in props else ""
                fp_base = fp_val.split(":", 1)[-1] if ":" in fp_val else fp_val
                if fp_base:
                    flt = re.sub(r"[-_]+", "*", fp_base).strip("*") + "*"
                else:
                    flt = "*"
                _insert_hidden_prop(entry, "ki_fp_filters", flt)
                changed = True
            # KiCad 10 renders a literal "~" glyph in SVG export; keep unnamed pins as ""
            for unit in entry.find_all("symbol"):
                for pin in unit.find_all("pin"):
                    p_name_node = pin.find("name")
                    if p_name_node is not None and len(p_name_node.atoms) >= 2 and p_name_node.atoms[1].text == "~":
                        p_name_node.atoms[1].set_text("")
                        changed = True

        if changed:
            updated.append(name)

    new_bytes = _cst.serialize(tree)
    if new_bytes != orig_bytes:
        _atomic_write(sym_p, new_bytes)

    return {
        "symbol_lib_path": str(sym_p),
        "updated_count": len(updated),
        "updated": updated,
        "pin_number_remaps": pin_number_remaps,
    }


# ── Entry point ───────────────────────────────────────────────────


def main():
    """Entry point for mcp-server-kicad-symbol console script."""
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
