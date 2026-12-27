"""KiCad footprint library MCP server."""

from pathlib import Path
import math
import re
import uuid

from mcp.server.mcpserver.exceptions import ToolError

import mcp_server_kicad._cst as _cst
from mcp_server_kicad._cst import _numish
from mcp_server_kicad._shared import (
    _DESTRUCTIVE,
    _EXPORT,
    _READ_ONLY,
    FP_LIB_PATH,
    OUTPUT_DIR,
    _atomic_write,
    _backup_for_external_write,
    _courtyard_bbox_cst,
    _ensure_dir,
    _keepout_dict,
    _read_kicad_bytes,
    _require_kicad_path,
    _run_cli,
    _upgrade_out_of_place,
    build_server,
)
from mcp_server_kicad.models import MultiFileExportResult

mcp = build_server(
    "kicad-footprint",
    instructions=(
        "KiCad footprint library tools for browsing, inspecting, exporting,"
        " and upgrading footprint libraries.\n\n"
        "CRITICAL RULES:\n"
        "- NEVER read, edit, or write .kicad_mod files directly. Use these"
        " MCP tools for all footprint library operations.\n"
        "- NEVER run kicad-cli commands directly. Use export_footprint_svg"
        " and upgrade_footprint_lib instead.\n"
        "- Use list_lib_footprints to browse, get_footprint_info to"
        " inspect. Do NOT grep inside .pretty directories."
    ),
)


# ── CST substrate ─────────────────────────────────────────────────

# Graphic heads the summary counts, and the noun each prints as. fp_text and
# the KiCad 9 (property ...) fields are absent on purpose: they were never
# counted.
_GRAPHIC_NAMES = {
    "fp_line": "line",
    "fp_rect": "rect",
    "fp_circle": "circle",
    "fp_arc": "arc",
    "fp_poly": "poly",
}


def _open_footprint(footprint_path: str):
    """Root node of a .kicad_mod, which IS the footprint node. Guard-free."""
    tree = _cst.parse(_read_kicad_bytes(footprint_path, "footprint"))
    root = tree.lists[0] if tree.lists else None
    if root is None or root.head != "footprint":
        raise ToolError(f"{footprint_path} is not a KiCad footprint.")
    return root


def _layer_list(node) -> list[str]:
    """Layer names of a (layers ...) or (layer ...) node, quoted or bare."""
    return [a.text for a in node.atoms[1:]] if node is not None else []


# ── Library browsing ──────────────────────────────────────────────


@mcp.tool(annotations=_READ_ONLY)
def list_lib_footprints(pretty_dir: str = FP_LIB_PATH) -> str:
    """List all footprints in a .pretty library directory.

    Args:
        pretty_dir: Path to .pretty directory containing .kicad_mod files
    """
    p = Path(pretty_dir)
    if not p.is_dir():
        raise ToolError(f"'{pretty_dir}' is not a directory.")
    mods = sorted(p.glob("*.kicad_mod"))
    if not mods:
        return "No footprints found."
    lines = [f.stem for f in mods]
    return "\n".join(lines)


@mcp.tool(annotations=_READ_ONLY, title="Footprint details from a .kicad_mod file")
def get_footprint_info(footprint_path: str) -> str:
    """Get pad and outline details for a footprint .kicad_mod file.

    Args:
        footprint_path: Path to .kicad_mod file. Optional; omit to use the configured default.
    """
    fp = _open_footprint(footprint_path)
    layer = fp.find("layer")
    lines = [f"Footprint: {fp.atoms[1].text}"]
    lines.append(f"  Layer: {layer.atoms[1].text if layer is not None else 'F.Cu'}")
    for pad in fp.find_all("pad"):
        at, size, layers = pad.find("at"), pad.find("size"), pad.find("layers")
        lines.append(
            f"  Pad {pad.atoms[1].text}: {pad.atoms[2].text} {pad.atoms[3].text} "
            f"@ ({_numish(at.atoms[1].text)}, {_numish(at.atoms[2].text)}) "
            f"size=({_numish(size.atoms[1].text)}, {_numish(size.atoms[2].text)}) "
            f"layers={_layer_list(layers)}"
        )

    # Courtyard bounding box
    crtyd = _courtyard_bbox_cst(fp)
    if crtyd is not None:
        lines.append(
            f"  Courtyard: {crtyd['layer']} {crtyd['width']:.1f} x {crtyd['height']:.1f} mm "
            f"(bbox: {crtyd['min_x']:.1f}, {crtyd['min_y']:.1f} to "
            f"{crtyd['max_x']:.1f}, {crtyd['max_y']:.1f})"
        )

    # Keep-out zones
    for zone in fp.find_all("zone"):
        ko = zone.find("keepout")
        if ko is None:
            continue
        ks = _keepout_dict(ko)
        zone_layers = _layer_list(zone.find("layers") or zone.find("layer"))
        layer_str = ", ".join(zone_layers) if zone_layers else "none"
        lines.append(
            f"  Keep-out zone: layers=[{layer_str}] "
            f"footprints={ks['footprints']} tracks={ks['tracks']} "
            f"vias={ks['vias']} pads={ks['pads']} copperpour={ks['copperpour']}"
        )
        polygon = zone.find("polygon")
        if polygon is not None:
            pts = polygon.find("pts")
            coords = [
                (round(_numish(p.atoms[1].text), 3), round(_numish(p.atoms[2].text), 3))
                for p in (pts.find_all("xy") if pts is not None else [])
            ]
            lines.append(f"    polygon: {coords}")

    # Graphics summary — group non-CrtYd, non-text items by layer
    layer_counts: dict[str, dict[str, int]] = {}
    for item in fp.lists:
        name = _GRAPHIC_NAMES.get(item.head)
        if name is None:
            continue
        item_layer = item.find("layer")
        if item_layer is None or item_layer.atoms[1].text.endswith(".CrtYd"):
            continue
        counts = layer_counts.setdefault(item_layer.atoms[1].text, {})
        counts[name] = counts.get(name, 0) + 1

    if layer_counts:
        parts: list[str] = []
        for layer_name, counts in layer_counts.items():
            items_str = ", ".join(f"{c} {n}{'s' if c > 1 else ''}" for n, c in counts.items())
            parts.append(f"{layer_name} ({items_str})")
        lines.append(f"  Graphics: {', '.join(parts)}")

    return "\n".join(lines)


# ── Export & upgrade (wraps kicad-cli) ────────────────────────────


@mcp.tool(annotations=_EXPORT)
def export_footprint_svg(
    footprint_path: str, output_dir: str = OUTPUT_DIR
) -> MultiFileExportResult:
    """Export footprint to SVG.

    Args:
        footprint_path: Path to a .kicad_mod file, or a .pretty library directory.
            Optional; omit to use the configured default.
        output_dir: Output directory. Optional; omit to use the configured default.
    """
    _require_kicad_path(footprint_path, "footprint", allow_dir=True)
    src = Path(footprint_path)
    out = output_dir or str(src.parent)
    _ensure_dir(out)
    # kicad-cli takes the library directory, never the .kicad_mod itself, so a
    # single file means "point at the parent and name the footprint".
    args = ["fp", "export", "svg", "--output", out]
    if src.is_file():
        args += ["--fp", src.stem, str(src.parent)]
    else:
        args.append(str(src))
    _run_cli(args)
    svgs = sorted(Path(out).glob("*.svg"))
    return MultiFileExportResult(
        path=out,
        format="svg",
        files=[f.name for f in svgs],
        count=len(svgs),
    )


@mcp.tool(annotations=_DESTRUCTIVE)
def upgrade_footprint_lib(footprint_path: str) -> str:
    """Upgrade a footprint library to current KiCad format.

    Rewrites every footprint in the library, so this takes the library
    directory.  kicad-cli has no per-footprint option here, and a single
    .kicad_mod path is rejected. So is a library that is, or holds, a link or
    anything other than plain files and folders, before anything is copied.

    KiCad performs the migration, as it should, but it performs it on a copy and
    each result lands through the server's atomic write, so no footprint file can
    be left truncated. Only files whose content actually changed are written, so
    an upgrade that touches three footprints leaves the rest of the library
    alone. The whole library is still copied to ``<name>.pretty.bak`` first and
    the result names it, because that is the undo for an upgrade that SUCCEEDED.
    There is exactly one, and every run overwrites it.

    Each file is atomic; the library as a whole is not a transaction. An upgrade
    interrupted midway leaves some footprints migrated and some not, and no file
    damaged. Version control is still the better answer for a library you care
    about.

    Args:
        footprint_path: Path to a .pretty library directory.
            Optional; omit to use the configured default.
    """
    _require_kicad_path(footprint_path, "footprint", allow_dir=True)
    # Before the backup, or a .kicad_mod gains a .bak for an upgrade that
    # kicad-cli then refuses.
    if not Path(footprint_path).is_dir():
        raise ToolError(
            f"'{footprint_path}' is not a directory. upgrade_footprint_lib upgrades a"
            " whole .pretty library, so pass the library's directory."
        )
    backup = _backup_for_external_write(footprint_path, "footprint library")
    changed = _upgrade_out_of_place(footprint_path, "footprint library", ["fp", "upgrade"])
    if not changed:
        return f"{footprint_path} is already in the current format; nothing was written."
    return (
        f"Successfully upgraded {footprint_path}: {len(changed)} footprint"
        f"{'s' if len(changed) != 1 else ''} rewritten. Previous version saved to {backup}"
    )


def _fmt_mm(val: float) -> str:
    s = f"{val:.4f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _snap_outward_001(val: float) -> float:
    if abs(val) < 1e-9:
        return 0.0
    if val > 0:
        return math.ceil(round(val * 100.0, 6)) / 100.0
    return math.floor(round(val * 100.0, 6)) / 100.0


def _set_stroke_width(node, width_str: str) -> bool:
    stroke = node.find("stroke")
    if stroke is not None:
        w = stroke.find("width")
        if w is not None and len(w.atoms) >= 2 and w.atoms[1].text != width_str:
            w.atoms[1].set_text(width_str)
            return True
    w = node.find("width")
    if w is not None and len(w.atoms) >= 2 and w.atoms[1].text != width_str:
        w.atoms[1].set_text(width_str)
        return True
    return False


def _shift_xy_node(node, dx: float, dy: float) -> None:
    if node is None or len(node.atoms) < 3:
        return
    try:
        x = float(node.atoms[1].text) + dx
        y = float(node.atoms[2].text) + dy
    except ValueError:
        return
    node.atoms[1].set_text(_fmt_mm(x))
    node.atoms[2].set_text(_fmt_mm(y))


def _translate_footprint_items(fp, dx: float, dy: float) -> None:
    if abs(dx) < 1e-6 and abs(dy) < 1e-6:
        return
    for child in fp.lists:
        if child.head in ("pad", "property", "fp_text"):
            _shift_xy_node(child.find("at"), dx, dy)
        elif child.head in ("fp_line", "fp_rect", "fp_circle", "fp_arc"):
            for k in ("start", "mid", "end", "center"):
                _shift_xy_node(child.find(k), dx, dy)
        elif child.head == "fp_poly":
            pts = child.find("pts")
            if pts is not None:
                for xy in pts.find_all("xy"):
                    _shift_xy_node(xy, dx, dy)
        elif child.head == "zone":
            poly = child.find("polygon")
            if poly is not None:
                pts = poly.find("pts")
                if pts is not None:
                    for xy in pts.find_all("xy"):
                        _shift_xy_node(xy, dx, dy)


def _pad_bbox_center(fp) -> tuple[float, float] | None:
    xs: list[float] = []
    ys: list[float] = []
    for pad in fp.find_all("pad"):
        layers = _layer_list(pad.find("layers"))
        if layers and all(lyr.endswith(".Paste") for lyr in layers):
            continue
        at = pad.find("at")
        sz = pad.find("size")
        if at is None or sz is None or len(at.atoms) < 3 or len(sz.atoms) < 3:
            continue
        x, y = float(at.atoms[1].text), float(at.atoms[2].text)
        w, h = float(sz.atoms[1].text), float(sz.atoms[2].text)
        rot = 0.0
        if len(at.atoms) >= 4:
            try:
                rot = float(at.atoms[3].text)
            except ValueError:
                rot = 0.0
        rad = math.radians(rot)
        hw = (abs(w * math.cos(rad)) + abs(h * math.sin(rad))) / 2.0
        hh = (abs(w * math.sin(rad)) + abs(h * math.cos(rad))) / 2.0
        xs.extend([x - hw, x + hw])
        ys.extend([y - hh, y + hh])
    if not xs:
        return None
    return ((min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0)


@mcp.tool(annotations=_DESTRUCTIVE)
def normalize_footprints_klc(
    footprint_dir: str = FP_LIB_PATH,
    default_datasheet_url: str = "https://www.kicad.org/",
    skip_anchor_recenter: list[str] | None = None,
    add_missing_3d_models: bool = True,
    round_rect_ratio: float = 0.25,
) -> dict:
    """Normalize .kicad_mod files in a .pretty library for KLC compliance via lossless CST.

    Applies F5.1 (0.12 mm silkscreen width & locked REF**), F5.2 (0.10 mm fab width &
    ${REFERENCE} on F.Fab), F5.3 (0.05 mm courtyard snapped outward to 0.01 mm grid),
    F6.2 (recenter single-package SMD footprints not in skip_anchor_recenter),
    F6.3 (roundrect on pasted SMD rect pads), F7.2/F7.3 (THT pad 1 at origin & rect),
    F7.5 (minimum 0.15 mm annular ring on thru_hole pads), F9.1 (descr URL & tags),
    and F9.3 (KiCad 10 .step model reference). Writes atomically with zero .bak files.

    Args:
        footprint_dir: Path to .pretty directory containing .kicad_mod files
        default_datasheet_url: Fallback URL appended to descr lacking http(s)://
        skip_anchor_recenter: Footprint stems whose anchor must not move (e.g. dual packages)
        add_missing_3d_models: Append ${KICAD10_3DMODEL_DIR}/<lib>.3dshapes/<stem>.step if missing
        round_rect_ratio: Corner radius ratio for converted roundrect SMD pads
    """
    pretty_p = Path(footprint_dir).resolve()
    if not pretty_p.is_dir():
        raise ToolError(f"'{footprint_dir}' is not a directory.")
    mods = sorted(pretty_p.glob("*.kicad_mod"))
    if not mods:
        raise ToolError(f"No .kicad_mod files found in {pretty_p}")

    skip_set = set(skip_anchor_recenter or [])
    lib_stem = pretty_p.stem
    updated: list[str] = []
    actions_log: dict[str, list[str]] = {}

    for mod in mods:
        orig_bytes = _read_kicad_bytes(str(mod), "footprint")
        tree = _cst.parse(orig_bytes)
        fp = tree.lists[0] if tree.lists else None
        if fp is None or fp.head != "footprint":
            continue
        stem = mod.stem
        acts: list[str] = []

        # Ensure footprint name matches stem (F9.1)
        if len(fp.atoms) >= 2 and fp.atoms[1].text != stem:
            fp.atoms[1].set_text(stem)
            acts.append("fp_name")

        # F5.1 / F5.2 / F5.3 graphic widths & courtyard grid
        for item in fp.lists:
            if item.head not in _GRAPHIC_NAMES:
                continue
            lyr_node = item.find("layer")
            if lyr_node is None or len(lyr_node.atoms) < 2:
                continue
            lyr = lyr_node.atoms[1].text
            if lyr in ("F.SilkS", "B.SilkS"):
                if _set_stroke_width(item, "0.12"):
                    acts.append("F5.1_width")
            elif lyr in ("F.Fab", "B.Fab"):
                if _set_stroke_width(item, "0.1"):
                    acts.append("F5.2_width")
            elif lyr in ("F.CrtYd", "B.CrtYd"):
                if _set_stroke_width(item, "0.05"):
                    acts.append("F5.3_width")
                for key in ("start", "end", "mid", "center"):
                    pt = item.find(key)
                    if pt is not None and len(pt.atoms) >= 3:
                        try:
                            ox, oy = float(pt.atoms[1].text), float(pt.atoms[2].text)
                            nx, ny = _snap_outward_001(ox), _snap_outward_001(oy)
                            if abs(nx - ox) > 1e-9 or abs(ny - oy) > 1e-9:
                                pt.atoms[1].set_text(_fmt_mm(nx))
                                pt.atoms[2].set_text(_fmt_mm(ny))
                                acts.append("F5.3_grid")
                        except ValueError:
                            pass
                pts = item.find("pts")
                if pts is not None:
                    for xy in pts.find_all("xy"):
                        if len(xy.atoms) >= 3:
                            try:
                                ox, oy = float(xy.atoms[1].text), float(xy.atoms[2].text)
                                nx, ny = _snap_outward_001(ox), _snap_outward_001(oy)
                                if abs(nx - ox) > 1e-9 or abs(ny - oy) > 1e-9:
                                    xy.atoms[1].set_text(_fmt_mm(nx))
                                    xy.atoms[2].set_text(_fmt_mm(ny))
                                    acts.append("F5.3_grid")
                            except ValueError:
                                pass

        # Detect footprint type (through_hole vs smd)
        attr_node = fp.find("attr")
        fp_type = attr_node.atoms[1].text if (attr_node is not None and len(attr_node.atoms) >= 2) else ""
        if not fp_type:
            pad_types = {p.atoms[2].text for p in fp.find_all("pad") if len(p.atoms) >= 3}
            fp_type = "smd" if "smd" in pad_types else ("through_hole" if "thru_hole" in pad_types else "")

        # F7.2 & F7.3 for through-hole footprints
        if fp_type == "through_hole":
            p1 = None
            for pname in ("1", "A", "A1", "P1", "PAD1"):
                for p in fp.find_all("pad"):
                    if len(p.atoms) >= 4 and p.atoms[1].text == pname:
                        p1 = p
                        break
                if p1 is not None:
                    break
            if p1 is not None:
                if stem not in skip_set:
                    at = p1.find("at")
                    if at is not None and len(at.atoms) >= 3:
                        px, py = float(at.atoms[1].text), float(at.atoms[2].text)
                        if abs(px) > 1e-4 or abs(py) > 1e-4:
                            _translate_footprint_items(fp, -px, -py)
                            acts.append("F7.2_origin")
                if p1.atoms[3].text not in ("rect", "roundrect"):
                    p1.atoms[3].set_text("roundrect")
                    if p1.find("roundrect_rratio") is None:
                        rr = _cst.parse(f"(roundrect_rratio {round_rect_ratio:g})".encode()).lists[0]
                        p1.append_child(rr, b" ")
                    acts.append("F7.3_pad1")

        # F6.2 recenter single-package SMD footprints
        if fp_type == "smd" and stem not in skip_set:
            ctr = _pad_bbox_center(fp)
            if ctr is not None and (abs(ctr[0]) > 0.002 or abs(ctr[1]) > 0.002):
                _translate_footprint_items(fp, -round(ctr[0], 4), -round(ctr[1], 4))
                acts.append("F6.2_center")

        # Re-snap courtyard to 0.01 mm grid after any F6.2/F7.2 translation
        for item in fp.lists:
            if item.head not in _GRAPHIC_NAMES:
                continue
            lyr_node = item.find("layer")
            if lyr_node is None or len(lyr_node.atoms) < 2 or lyr_node.atoms[1].text not in ("F.CrtYd", "B.CrtYd"):
                continue
            for key in ("start", "end", "mid", "center"):
                pt = item.find(key)
                if pt is not None and len(pt.atoms) >= 3:
                    try:
                        ox, oy = float(pt.atoms[1].text), float(pt.atoms[2].text)
                        nx, ny = _snap_outward_001(ox), _snap_outward_001(oy)
                        if abs(nx - ox) > 1e-9 or abs(ny - oy) > 1e-9:
                            pt.atoms[1].set_text(_fmt_mm(nx))
                            pt.atoms[2].set_text(_fmt_mm(ny))
                            acts.append("F5.3_grid")
                    except ValueError:
                        pass
            pts = item.find("pts")
            if pts is not None:
                for xy in pts.find_all("xy"):
                    if len(xy.atoms) >= 3:
                        try:
                            ox, oy = float(xy.atoms[1].text), float(xy.atoms[2].text)
                            nx, ny = _snap_outward_001(ox), _snap_outward_001(oy)
                            if abs(nx - ox) > 1e-9 or abs(ny - oy) > 1e-9:
                                xy.atoms[1].set_text(_fmt_mm(nx))
                                xy.atoms[2].set_text(_fmt_mm(ny))
                                acts.append("F5.3_grid")
                        except ValueError:
                            pass

        # F6.3 roundrect on standard pasted SMD rect pads & F7.5 annular ring >= 0.15 mm
        for pad in fp.find_all("pad"):
            if len(pad.atoms) < 4:
                continue
            ptype, pshape = pad.atoms[2].text, pad.atoms[3].text
            layers = _layer_list(pad.find("layers"))
            if ptype == "smd" and pshape == "rect":
                has_paste = any(lyr.endswith(".Paste") for lyr in layers)
                is_stencil_only = bool(layers) and all(lyr.endswith(".Paste") for lyr in layers)
                if has_paste and not is_stencil_only:
                    pad.atoms[3].set_text("roundrect")
                    if pad.find("roundrect_rratio") is None:
                        rr = _cst.parse(f"(roundrect_rratio {round_rect_ratio:g})".encode()).lists[0]
                        pad.append_child(rr, b" ")
                    acts.append("F6.3_roundrect")
            if ptype == "thru_hole":
                drill = pad.find("drill")
                sz = pad.find("size")
                if drill is not None and sz is not None and len(sz.atoms) >= 3:
                    d_nums: list[float] = []
                    for a in drill.atoms[1:]:
                        try:
                            d_nums.append(float(a.text))
                        except ValueError:
                            pass
                    if d_nums:
                        dx_d = d_nums[0]
                        dy_d = d_nums[1] if len(d_nums) >= 2 else dx_d
                        sx, sy = float(sz.atoms[1].text), float(sz.atoms[2].text)
                        nsx = max(sx, round(dx_d + 0.30, 3)) if (sx - dx_d) / 2.0 < 0.1499 else sx
                        nsy = max(sy, round(dy_d + 0.30, 3)) if (sy - dy_d) / 2.0 < 0.1499 else sy
                        if nsx > sx or nsy > sy:
                            sz.atoms[1].set_text(_fmt_mm(nsx))
                            sz.atoms[2].set_text(_fmt_mm(nsy))
                            acts.append("F7.5_annular")

        # F5.2 ensure Value matches stem and Reference is locked REF** on F.SilkS
        for prop in fp.find_all("property"):
            if len(prop.atoms) < 3:
                continue
            pname = prop.atoms[1].text
            if pname == "Value" and prop.atoms[2].text != stem:
                prop.atoms[2].set_text(stem)
                acts.append("F5.2_value")
            if pname == "Reference":
                if prop.atoms[2].text != "REF**":
                    prop.atoms[2].set_text("REF**")
                    acts.append("F5.1_ref")
                at = prop.find("at")
                if at is not None:
                    for a in list(at.atoms):
                        if a.text == "unlocked":
                            at.children.remove(a)
                            acts.append("F5.1_lock")
        for ftxt in fp.find_all("fp_text"):
            if len(ftxt.atoms) >= 3 and ftxt.atoms[1].text == "value" and ftxt.atoms[2].text != stem:
                ftxt.atoms[2].set_text(stem)
                acts.append("F5.2_value")

        # F5.2 ensure second ${REFERENCE} user text on F.Fab
        has_sec_ref = any(
            len(t.atoms) >= 3 and t.atoms[1].text == "user" and t.atoms[2].text == "${REFERENCE}"
            for t in fp.find_all("fp_text")
        )
        if not has_sec_ref:
            crtyd = _courtyard_bbox_cst(fp)
            if crtyd is not None:
                cx = round((crtyd["min_x"] + crtyd["max_x"]) / 2.0, 3)
                cy = round((crtyd["min_y"] + crtyd["max_y"]) / 2.0, 3)
                span = min(crtyd["width"], crtyd["height"])
                tsize = max(0.5, min(1.0, round(span * 0.25, 1)))
            else:
                cx, cy, tsize = 0.0, 0.0, 1.0
            tthick = round(max(0.08, min(0.15, 0.15 * tsize)), 3)
            ref_txt = _cst.parse(
                f'(fp_text user "${{REFERENCE}}"\n'
                f'\t\t(at {_fmt_mm(cx)} {_fmt_mm(cy)} 0)\n'
                f'\t\t(layer "F.Fab")\n'
                f'\t\t(uuid "{uuid.uuid4()}")\n'
                f'\t\t(effects\n'
                f'\t\t\t(font\n'
                f'\t\t\t\t(size {_fmt_mm(tsize)} {_fmt_mm(tsize)})\n'
                f'\t\t\t\t(thickness {_fmt_mm(tthick)})\n'
                f'\t\t\t)\n'
                f'\t\t)\n'
                f'\t)'.encode()
            ).lists[0]
            ref_txt.sep = b"\n\t"
            emb = fp.find("embedded_fonts")
            idx = fp.children.index(emb) if emb is not None else len(fp.children)
            fp.children.insert(idx, ref_txt)
            acts.append("F5.2_sec_ref")

        # F9.1 descr URL & tags
        descr = fp.find("descr")
        if descr is None:
            dnode = _cst.parse(f'(descr "{stem} custom footprint, {default_datasheet_url}")'.encode()).lists[0]
            dnode.sep = b"\n\t"
            lyr_n = fp.find("layer")
            idx = (fp.children.index(lyr_n) + 1) if lyr_n is not None else 2
            fp.children.insert(idx, dnode)
            acts.append("F9.1_descr")
        elif len(descr.atoms) >= 2:
            dtxt = descr.atoms[1].text.strip()
            if not dtxt:
                descr.atoms[1].set_text(f"{stem} custom footprint, {default_datasheet_url}")
                acts.append("F9.1_descr")
            elif not re.search(r"https?://", dtxt):
                descr.atoms[1].set_text(f"{dtxt}, {default_datasheet_url}")
                acts.append("F9.1_descr_url")
            elif re.match(r"https?://", dtxt):
                descr.atoms[1].set_text(f"{stem} custom footprint, {dtxt}")
                acts.append("F9.1_descr_url")

        tags = fp.find("tags")
        tag_tokens = " ".join(t for t in re.split(r"[^A-Za-z0-9.+-]+", stem) if t)
        if tags is None:
            tnode = _cst.parse(f'(tags "{tag_tokens}")'.encode()).lists[0]
            tnode.sep = b"\n\t"
            d_n = fp.find("descr")
            idx = (fp.children.index(d_n) + 1) if d_n is not None else 2
            fp.children.insert(idx, tnode)
            acts.append("F9.1_tags")
        elif len(tags.atoms) >= 2:
            cleaned = re.sub(r"[,;:]+", " ", tags.atoms[1].text).strip()
            if not cleaned:
                cleaned = tag_tokens
            if cleaned != tags.atoms[1].text:
                tags.atoms[1].set_text(cleaned)
                acts.append("F9.1_tags")

        # F9.3 3D model path
        if add_missing_3d_models and fp.find("model") is None:
            mpath = f"${{KICAD10_3DMODEL_DIR}}/{lib_stem}.3dshapes/{stem}.step"
            mnode = _cst.parse(
                f'(model "{mpath}"\n'
                f'\t\t(offset (xyz 0 0 0))\n'
                f'\t\t(scale (xyz 1 1 1))\n'
                f'\t\t(rotate (xyz 0 0 0))\n'
                f'\t)'.encode()
            ).lists[0]
            mnode.sep = b"\n\t"
            emb = fp.find("embedded_fonts")
            idx = fp.children.index(emb) if emb is not None else len(fp.children)
            fp.children.insert(idx, mnode)
            acts.append("F9.3_model")

        new_bytes = _cst.serialize(tree)
        if new_bytes != orig_bytes:
            _atomic_write(mod, new_bytes)
            updated.append(stem)
            actions_log[stem] = sorted(set(acts))

    return {
        "footprint_dir": str(pretty_p),
        "total_footprints": len(mods),
        "updated_count": len(updated),
        "updated": updated,
        "actions": actions_log,
    }


@mcp.tool(annotations=_DESTRUCTIVE)
def edit_footprint_pads(
    footprint_path: str,
    mirror_pads_y: bool = False,
    remove_pads_at: list[dict] | None = None,
    resize_pads: list[dict] | None = None,
    set_pads: list[dict] | None = None,
    courtyard_bbox: dict | None = None,
) -> dict:
    """Edit pads inside a .kicad_mod file via lossless CST without creating .bak files.

    Args:
        footprint_path: Path to .kicad_mod file
        mirror_pads_y: Negate Y coordinate of every pad (and Pin-1 fp_circle marker)
        remove_pads_at: List of {"number": str, "x": float, "y": float, "tol": float}
        resize_pads: List of {"numbers": [str], "pad_type": str, "size_x": float, "size_y": float, "drill": float|None}
        set_pads: List of {"number": str, "x": float, "y": float, "size_x": float, "size_y": float}
        courtyard_bbox: Optional {"x1": float, "y1": float, "x2": float, "y2": float, "width": float} replacing F.CrtYd
    """
    fp_p = Path(footprint_path).resolve()
    orig_bytes = _read_kicad_bytes(str(fp_p), "footprint")
    tree = _cst.parse(orig_bytes)
    fp = tree.lists[0] if tree.lists else None
    if fp is None or fp.head != "footprint":
        raise ToolError(f"{footprint_path} is not a KiCad footprint.")

    removed_count = 0
    mirrored_count = 0
    resized_count = 0
    updated_pads_count = 0

    for spec in remove_pads_at or []:
        target_num = str(spec["number"])
        tx = float(spec["x"])
        ty = float(spec["y"])
        tol = float(spec.get("tol", 0.02))
        for pad in list(fp.find_all("pad")):
            if len(pad.atoms) < 2 or pad.atoms[1].text != target_num:
                continue
            at = pad.find("at")
            if at is None or len(at.atoms) < 3:
                continue
            px, py = float(at.atoms[1].text), float(at.atoms[2].text)
            if abs(px - tx) <= tol and abs(py - ty) <= tol:
                fp.remove_child(pad)
                removed_count += 1

    if mirror_pads_y:
        for pad in fp.find_all("pad"):
            at = pad.find("at")
            if at is not None and len(at.atoms) >= 3:
                py = float(at.atoms[2].text)
                at.atoms[2].set_text(_fmt_mm(-py))
                mirrored_count += 1
        for circ in fp.find_all("fp_circle"):
            lyr_n = circ.find("layer")
            if lyr_n is None or len(lyr_n.atoms) < 2:
                continue
            if lyr_n.atoms[1].text not in ("F.SilkS", "B.SilkS", "F.Fab"):
                continue
            for key in ("center", "end"):
                pt = circ.find(key)
                if pt is not None and len(pt.atoms) >= 3:
                    pt.atoms[2].set_text(_fmt_mm(-float(pt.atoms[2].text)))

    for spec in resize_pads or []:
        target_nums = {str(n) for n in spec.get("numbers", [])}
        pad_type = str(spec.get("pad_type", ""))
        sx = _fmt_mm(float(spec["size_x"]))
        sy = _fmt_mm(float(spec["size_y"]))
        drill_val = spec.get("drill")
        for pad in fp.find_all("pad"):
            if len(pad.atoms) < 3 or pad.atoms[1].text not in target_nums:
                continue
            if pad_type and pad.atoms[2].text != pad_type:
                continue
            sz = pad.find("size")
            if sz is not None and len(sz.atoms) >= 3:
                sz.atoms[1].set_text(sx)
                sz.atoms[2].set_text(sy)
            if drill_val is not None:
                d_str = _fmt_mm(float(drill_val))
                dr = pad.find("drill")
                if dr is not None and len(dr.atoms) >= 2:
                    if dr.atoms[1].text == "oval" and len(dr.atoms) >= 4:
                        dr.atoms[2].set_text(d_str)
                        dr.atoms[3].set_text(d_str)
                    else:
                        dr.atoms[1].set_text(d_str)
                else:
                    new_dr = _cst.parse(f"(drill {d_str})".encode()).lists[0]
                    pad.append_child(new_dr, b" ")
            resized_count += 1

    for spec in set_pads or []:
        target_num = str(spec["number"])
        nx = _fmt_mm(float(spec["x"]))
        ny = _fmt_mm(float(spec["y"]))
        sx = _fmt_mm(float(spec["size_x"]))
        sy = _fmt_mm(float(spec["size_y"]))
        for pad in fp.find_all("pad"):
            if len(pad.atoms) < 2 or pad.atoms[1].text != target_num:
                continue
            at = pad.find("at")
            if at is not None and len(at.atoms) >= 3:
                at.atoms[1].set_text(nx)
                at.atoms[2].set_text(ny)
            sz = pad.find("size")
            if sz is not None and len(sz.atoms) >= 3:
                sz.atoms[1].set_text(sx)
                sz.atoms[2].set_text(sy)
            updated_pads_count += 1

    courtyard_updated = False
    if courtyard_bbox is not None:
        x1 = _fmt_mm(float(courtyard_bbox["x1"]))
        y1 = _fmt_mm(float(courtyard_bbox["y1"]))
        x2 = _fmt_mm(float(courtyard_bbox["x2"]))
        y2 = _fmt_mm(float(courtyard_bbox["y2"]))
        w = _fmt_mm(float(courtyard_bbox.get("width", 0.05)))
        for ch in list(fp.lists):
            if ch.head in ("fp_line", "fp_rect", "fp_poly"):
                ln = ch.find("layer")
                if ln is not None and len(ln.atoms) > 1 and ln.atoms[1].text == "F.CrtYd":
                    fp.remove_child(ch)
        rect_node = _cst.parse(
            f'(fp_rect (start {x1} {y1}) (end {x2} {y2}) (stroke (width {w}) (type solid)) (fill no) (layer "F.CrtYd"))'.encode("utf-8")
        ).lists[0]
        first_pad = fp.find("pad")
        if first_pad is not None:
            fp.insert_before(first_pad, rect_node)
        else:
            fp.append_child(rect_node, b"\n\t")
        courtyard_updated = True

    new_bytes = _cst.serialize(tree)
    if new_bytes != orig_bytes:
        _atomic_write(fp_p, new_bytes)

    return {
        "footprint_path": str(fp_p),
        "removed_count": removed_count,
        "mirrored_count": mirrored_count,
        "resized_count": resized_count,
        "updated_pads_count": updated_pads_count,
        "courtyard_updated": courtyard_updated,
        "remaining_pads": len(fp.find_all("pad")),
    }


@mcp.tool(annotations=_DESTRUCTIVE)
def create_or_replace_footprint(
    pretty_dir: str,
    name: str,
    pads: list[dict],
    courtyard_bbox: dict,
    fab_bbox: dict,
    descr: str = "",
    tags: str = "",
    attr: str = "smd",
    silkscreen_lines: list[dict] | None = None,
    silkscreen_circles: list[dict] | None = None,
    model_path: str = "",
    ref_pos: list[float] | None = None,
    value_pos: list[float] | None = None,
    replace_existing: bool = True,
) -> dict:
    """Create or replace a native KiCad 10 .kicad_mod footprint inside a .pretty library.

    Args:
        pretty_dir: Path to .pretty directory
        name: Footprint stem (file will be <pretty_dir>/<name>.kicad_mod)
        pads: List of pad dicts: {number, type, shape, x, y, size_x, size_y, layers, rratio?, drill?, rot?}
        courtyard_bbox: {x1, y1, x2, y2, width?} for F.CrtYd rect
        fab_bbox: {x1, y1, x2, y2, width?} for F.Fab rect
        descr: Footprint description (include datasheet URL for KLC F9.1)
        tags: Space-separated tags
        attr: Footprint attribute (e.g. "smd", "through_hole")
        silkscreen_lines: Optional list of {x1, y1, x2, y2, width?} on F.SilkS
        silkscreen_circles: Optional list of {cx, cy, r, width?, fill?} on F.SilkS
        model_path: Optional 3D model path (e.g. ${KICAD10_3DMODEL_DIR}/Lib.3dshapes/Name.step)
        ref_pos: Optional [x, y] for Reference on F.SilkS
        value_pos: Optional [x, y] for Value on F.Fab
        replace_existing: Allow overwriting an existing file with the same name
    """
    pretty_p = Path(pretty_dir).resolve()
    if not pretty_p.is_dir():
        raise ToolError(f"'{pretty_dir}' is not a directory.")
    if not re.fullmatch(r"[A-Za-z0-9._+-]+", name):
        raise ToolError(f"Invalid footprint name: '{name}'")
    fp_p = pretty_p / f"{name}.kicad_mod"
    if fp_p.exists() and not replace_existing:
        raise ToolError(f"Footprint already exists: {fp_p}")

    def _q(s: str) -> str:
        return s.replace("\\", "\\\\").replace('"', '\\"')

    cx1, cy1, cx2, cy2 = (
        float(courtyard_bbox["x1"]),
        float(courtyard_bbox["y1"]),
        float(courtyard_bbox["x2"]),
        float(courtyard_bbox["y2"]),
    )
    cw = _fmt_mm(float(courtyard_bbox.get("width", 0.05)))
    fx1, fy1, fx2, fy2 = (
        float(fab_bbox["x1"]),
        float(fab_bbox["y1"]),
        float(fab_bbox["x2"]),
        float(fab_bbox["y2"]),
    )
    fw = _fmt_mm(float(fab_bbox.get("width", 0.1)))
    rx, ry = (ref_pos[0], ref_pos[1]) if ref_pos and len(ref_pos) >= 2 else (0.0, cy1 - 1.0)
    vx, vy = (value_pos[0], value_pos[1]) if value_pos and len(value_pos) >= 2 else (0.0, cy2 + 1.0)
    fcx = (fx1 + fx2) / 2.0
    fcy = (fy1 + fy2) / 2.0

    lines: list[str] = [
        f'(footprint "{_q(name)}"',
        "\t(version 20260206)",
        '\t(generator "pcbnew")',
        '\t(generator_version "10.0")',
        '\t(layer "F.Cu")',
    ]
    if descr:
        lines.append(f'\t(descr "{_q(descr)}")')
    if tags:
        lines.append(f'\t(tags "{_q(tags)}")')
    lines.extend([
        '\t(property "Reference" "REF**"',
        f"\t\t(at {_fmt_mm(rx)} {_fmt_mm(ry)} 0)",
        '\t\t(layer "F.SilkS")',
        f'\t\t(uuid "{uuid.uuid4()}")',
        "\t\t(effects",
        "\t\t\t(font",
        "\t\t\t\t(size 1 1)",
        "\t\t\t\t(thickness 0.15)",
        "\t\t\t)",
        "\t\t)",
        "\t)",
        f'\t(property "Value" "{_q(name)}"',
        f"\t\t(at {_fmt_mm(vx)} {_fmt_mm(vy)} 0)",
        '\t\t(layer "F.Fab")',
        f'\t\t(uuid "{uuid.uuid4()}")',
        "\t\t(effects",
        "\t\t\t(font",
        "\t\t\t\t(size 1 1)",
        "\t\t\t\t(thickness 0.15)",
        "\t\t\t)",
        "\t\t)",
        "\t)",
        '\t(property "Datasheet" ""',
        "\t\t(at 0 0 0)",
        '\t\t(layer "F.Fab")',
        "\t\t(hide yes)",
        f'\t\t(uuid "{uuid.uuid4()}")',
        "\t\t(effects (font (size 1.27 1.27) (thickness 0.15)))",
        "\t)",
        '\t(property "Description" ""',
        "\t\t(at 0 0 0)",
        '\t\t(layer "F.Fab")',
        "\t\t(hide yes)",
        f'\t\t(uuid "{uuid.uuid4()}")',
        "\t\t(effects (font (size 1.27 1.27) (thickness 0.15)))",
        "\t)",
    ])
    if attr:
        lines.append(f"\t(attr {attr})")

    for sl in silkscreen_lines or []:
        sw = _fmt_mm(float(sl.get("width", 0.12)))
        lines.extend([
            "\t(fp_line",
            f"\t\t(start {_fmt_mm(float(sl['x1']))} {_fmt_mm(float(sl['y1']))})",
            f"\t\t(end {_fmt_mm(float(sl['x2']))} {_fmt_mm(float(sl['y2']))})",
            f"\t\t(stroke (width {sw}) (type solid))",
            '\t\t(layer "F.SilkS")',
            f'\t\t(uuid "{uuid.uuid4()}")',
            "\t)",
        ])
    for sc in silkscreen_circles or []:
        scx, scy, sr = float(sc["cx"]), float(sc["cy"]), float(sc["r"])
        sw = _fmt_mm(float(sc.get("width", 0.12)))
        sfill = str(sc.get("fill", "yes"))
        lines.extend([
            "\t(fp_circle",
            f"\t\t(center {_fmt_mm(scx)} {_fmt_mm(scy)})",
            f"\t\t(end {_fmt_mm(scx + sr)} {_fmt_mm(scy)})",
            f"\t\t(stroke (width {sw}) (type solid))",
            f"\t\t(fill {sfill})",
            '\t\t(layer "F.SilkS")',
            f'\t\t(uuid "{uuid.uuid4()}")',
            "\t)",
        ])

    lines.extend([
        "\t(fp_rect",
        f"\t\t(start {_fmt_mm(_snap_outward_001(cx1))} {_fmt_mm(_snap_outward_001(cy1))})",
        f"\t\t(end {_fmt_mm(_snap_outward_001(cx2))} {_fmt_mm(_snap_outward_001(cy2))})",
        f"\t\t(stroke (width {cw}) (type solid))",
        "\t\t(fill no)",
        '\t\t(layer "F.CrtYd")',
        f'\t\t(uuid "{uuid.uuid4()}")',
        "\t)",
        "\t(fp_rect",
        f"\t\t(start {_fmt_mm(fx1)} {_fmt_mm(fy1)})",
        f"\t\t(end {_fmt_mm(fx2)} {_fmt_mm(fy2)})",
        f"\t\t(stroke (width {fw}) (type solid))",
        "\t\t(fill no)",
        '\t\t(layer "F.Fab")',
        f'\t\t(uuid "{uuid.uuid4()}")',
        "\t)",
        '\t(fp_text user "${REFERENCE}"',
        f"\t\t(at {_fmt_mm(fcx)} {_fmt_mm(fcy)} 0)",
        '\t\t(layer "F.Fab")',
        f'\t\t(uuid "{uuid.uuid4()}")',
        "\t\t(effects (font (size 1 1) (thickness 0.15)))",
        "\t)",
    ])

    for p in pads:
        pnum = str(p.get("number", ""))
        ptype = str(p["type"])
        pshape = str(p["shape"])
        px, py = float(p["x"]), float(p["y"])
        prot = float(p.get("rot", 0.0))
        sx, sy = float(p["size_x"]), float(p["size_y"])
        plyrs = " ".join(f'"{_q(l)}"' for l in p["layers"])
        at_str = f"{_fmt_mm(px)} {_fmt_mm(py)}" + (f" {_fmt_mm(prot)}" if abs(prot) > 1e-6 else "")
        lines.append(f'\t(pad "{_q(pnum)}" {ptype} {pshape}')
        lines.append(f"\t\t(at {at_str})")
        lines.append(f"\t\t(size {_fmt_mm(sx)} {_fmt_mm(sy)})")
        if p.get("drill") is not None:
            lines.append(f"\t\t(drill {_fmt_mm(float(p['drill']))})")
        lines.append(f"\t\t(layers {plyrs})")
        if pshape == "roundrect":
            lines.append(f"\t\t(roundrect_rratio {_fmt_mm(float(p.get('rratio', 0.25)))})")
        lines.append(f'\t\t(uuid "{uuid.uuid4()}")')
        lines.append("\t)")

    if model_path:
        lines.extend([
            f'\t(model "{_q(model_path)}"',
            "\t\t(offset (xyz 0 0 0))",
            "\t\t(scale (xyz 1 1 1))",
            "\t\t(rotate (xyz 0 0 0))",
            "\t)",
        ])
    lines.append("\t(embedded_fonts no)")
    lines.append(")")
    raw = ("\n".join(lines) + "\n").encode("utf-8")
    tree = _cst.parse(raw)
    if not tree.lists or tree.lists[0].head != "footprint":
        raise ToolError("Generated footprint failed CST parse validation.")
    _atomic_write(fp_p, raw)
    return {
        "footprint_path": str(fp_p),
        "name": name,
        "pad_count": len(pads),
    }


@mcp.tool(annotations=_DESTRUCTIVE)
def remove_footprint(pretty_dir: str, name: str) -> dict:
    """Remove a .kicad_mod file from a .pretty library directory.

    Args:
        pretty_dir: Path to .pretty directory
        name: Footprint stem (without .kicad_mod extension)
    """
    pretty_p = Path(pretty_dir).resolve()
    if not pretty_p.is_dir():
        raise ToolError(f"'{pretty_dir}' is not a directory.")
    if not re.fullmatch(r"[A-Za-z0-9._+-]+", name):
        raise ToolError(f"Invalid footprint name: '{name}'")
    fp_p = pretty_p / f"{name}.kicad_mod"
    if not fp_p.exists():
        return {"removed": False, "footprint_path": str(fp_p)}
    fp_p.unlink()
    return {"removed": True, "footprint_path": str(fp_p)}


# ── Entry point ───────────────────────────────────────────────────


def main():
    """Entry point for mcp-server-kicad-footprint console script."""
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
