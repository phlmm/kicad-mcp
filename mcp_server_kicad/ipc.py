"""Optional KiCad 10 live IPC API bridge (kipy / kicad-python).

Connects lazily to a running KiCad 10 GUI IPC socket when available, and
reports clean headless status when no GUI editor is active.
"""

from __future__ import annotations

import os
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _dist_version
from typing import Any, Literal

from mcp.server.mcpserver.exceptions import ToolError

from mcp_server_kicad._shared import (
    _ADDITIVE,
    _READ_ONLY,
    _run_cli,
    build_server,
)

mcp = build_server(
    "kicad-ipc",
    instructions=(
        "Optional live KiCad 10 IPC API bridge (kipy / kicad-python).\n\n"
        "Use get_kicad_ipc_status to probe whether a live KiCad GUI editor is"
        " reachable, and live_kicad_variant_control to query or switch variants"
        " on an open document. When running headless, use the schematic, project,"
        " symbol, and pcb tools instead."
    ),
)


def _probe_kipy() -> tuple[bool, str | None, Any | None]:
    try:
        import kipy  # type: ignore[import-not-found]
    except Exception:
        return False, None, None
    try:
        ver = _dist_version("kicad-python")
    except PackageNotFoundError:
        ver = getattr(kipy, "__version__", "unknown")
    return True, ver, kipy


def _connect_kicad(socket_path: str = ""):
    installed, ver, kipy = _probe_kipy()
    if not installed or kipy is None:
        raise ToolError("kicad-python (kipy) is not installed in this Python environment.")
    from kipy.kicad import KiCad  # type: ignore[import-not-found]

    sock = socket_path or os.environ.get("KICAD_API_SOCKET", "")
    if sock:
        return KiCad(socket_path=sock), ver
    return KiCad(), ver


def _cli_version_str() -> str | None:
    try:
        out = _run_cli(["version"], check=False).stdout.strip()
        return out or None
    except Exception:
        return None


@mcp.tool(annotations=_READ_ONLY)
def get_kicad_ipc_status(socket_path: str = "") -> dict:
    """Probe the KiCad 10 live IPC API socket via kipy (non-failing when headless).

    Args:
        socket_path: Optional IPC socket URI (default: KICAD_API_SOCKET or KiCad default).
    """
    installed, kipy_ver, _kipy = _probe_kipy()
    cli_ver = _cli_version_str()
    if not installed:
        return {
            "connected": False,
            "headless_mode": True,
            "kipy_installed": False,
            "kipy_version": None,
            "kicad_cli_version": cli_ver,
        }
    try:
        kicad, _ = _connect_kicad(socket_path)
        ver = kicad.get_version()
        docs: list[str] = []
        try:
            for doc in kicad.get_open_documents(doc_type=None):
                docs.append(str(doc))
        except Exception:
            pass
        return {
            "connected": True,
            "headless_mode": False,
            "kipy_installed": True,
            "kipy_version": kipy_ver,
            "kicad_cli_version": cli_ver,
            "live_kicad_version": str(ver),
            "open_documents": docs,
        }
    except Exception as exc:
        return {
            "connected": False,
            "headless_mode": True,
            "kipy_installed": True,
            "kipy_version": kipy_ver,
            "kicad_cli_version": cli_ver,
            "reason": str(exc)[:240],
        }


@mcp.tool(annotations=_ADDITIVE)
def live_kicad_variant_control(
    action: Literal["list", "get_current", "set_current", "add", "delete"],
    variant_name: str = "",
    description: str = "",
    socket_path: str = "",
) -> dict:
    """Query or control design variants in a live open KiCad 10 board via kipy IPC.

    Args:
        action: One of 'list', 'get_current', 'set_current', 'add', 'delete'
        variant_name: Variant name (empty selects Default for 'set_current')
        description: Optional description for 'add'
        socket_path: Optional IPC socket URI
    """
    kicad, _ = _connect_kicad(socket_path)
    board = kicad.get_board()
    if action == "list":
        variants = board.get_variants()
        return {
            "action": action,
            "variants": [
                {"name": v.name, "description": getattr(v, "description", "")}
                for v in variants
            ],
        }
    if action == "get_current":
        cur = board.get_current_variant()
        return {"action": action, "current_variant": cur}
    if action == "set_current":
        board.set_current_variant(variant_name or None)
        return {"action": action, "current_variant": variant_name or None}
    if action == "add":
        if not variant_name:
            raise ToolError("variant_name is required for action='add'.")
        board.add_variant(variant_name, description or None)
        return {"action": action, "added": variant_name}
    if action == "delete":
        if not variant_name:
            raise ToolError("variant_name is required for action='delete'.")
        board.delete_variant(variant_name)
        return {"action": action, "deleted": variant_name}
    raise ToolError(f"Unsupported action '{action}'.")


@mcp.tool(annotations=_ADDITIVE)
def live_kicad_board_control(
    action: Literal["summary", "selection", "save"],
    socket_path: str = "",
) -> dict:
    """Inspect or save a live open KiCad 10 board via kipy IPC."""
    kicad, _ = _connect_kicad(socket_path)
    board = kicad.get_board()
    if action == "summary":
        fps = board.get_footprints()
        trks = board.get_tracks()
        zones = board.get_zones()
        return {
            "action": action,
            "name": getattr(board, "name", ""),
            "footprints": len(fps),
            "tracks": len(trks),
            "zones": len(zones),
        }
    if action == "selection":
        sel = board.get_selection()
        return {
            "action": action,
            "count": len(sel),
            "items": [type(it).__name__ for it in sel[:100]],
        }
    if action == "save":
        board.save()
        return {"action": action, "saved": True}
    raise ToolError(f"Unsupported action '{action}'.")


def main() -> None:
    """Entry point for mcp-server-kicad-ipc console script."""
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
