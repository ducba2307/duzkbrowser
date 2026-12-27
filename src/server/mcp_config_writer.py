"""1-click MCP client config writer & merger for DuzkBrowser Manager.

Supports Antigravity, Cursor, Claude Desktop, and Claude Code / project `.mcp.json`
with both `stdio` and Streamable HTTP (`http`) transports, automatic `.bak` backups,
and atomic ``os.replace`` writes.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
from typing import Any

import api_server
import manager_core as core


SUPPORTED_CLIENTS: tuple[str, ...] = (
    "antigravity",
    "cursor",
    "claude_desktop",
    "claude_code",
)

SUPPORTED_TRANSPORTS: tuple[str, ...] = ("stdio", "http")

DEFAULT_SERVER_NAMES: dict[str, str] = {
    "stdio": "duzkbrowser",
    "http": "duzkbrowser-http",
}

_CLIENT_ALIASES: dict[str, str] = {
    "antigravity": "antigravity",
    "cursor": "cursor",
    "claude_desktop": "claude_desktop",
    "claude-desktop": "claude_desktop",
    "claudedesktop": "claude_desktop",
    "claude_code": "claude_code",
    "claude-code": "claude_code",
    "claudecode": "claude_code",
    "project": "claude_code",
    "project_mcp": "claude_code",
}


def normalize_client_name(client: str) -> str:
    """Normalize and validate an MCP client identifier against SUPPORTED_CLIENTS."""
    raw = str(client or "").strip().lower().replace(" ", "_")
    normalized = _CLIENT_ALIASES.get(raw, raw)
    if normalized not in SUPPORTED_CLIENTS:
        raise ValueError(
            f"Unsupported MCP client {client!r}. Supported: {', '.join(SUPPORTED_CLIENTS)}"
        )
    return normalized


def normalize_transport(transport: str) -> str:
    """Normalize and validate an MCP transport ('stdio' or 'http')."""
    norm = str(transport or "stdio").strip().lower()
    if norm not in SUPPORTED_TRANSPORTS:
        raise ValueError(
            f"Unsupported MCP transport {transport!r}. Supported: {', '.join(SUPPORTED_TRANSPORTS)}"
        )
    return norm


def default_server_name(transport: str = "stdio") -> str:
    """Return canonical mcpServers key for the given transport."""
    return DEFAULT_SERVER_NAMES[normalize_transport(transport)]


def resolve_client_config_path(
    client: str,
    *,
    workspace_dir: str | Path | None = None,
    home_dir: str | Path | None = None,
) -> Path:
    """Resolve the target MCP JSON config path for a supported AI client."""
    client_key = normalize_client_name(client)
    home = Path(home_dir).expanduser() if home_dir is not None else Path.home()

    if client_key == "antigravity":
        modern = home / ".gemini" / "config" / "mcp_config.json"
        legacy = home / ".gemini" / "antigravity" / "mcp_config.json"
        if modern.exists() or (modern.parent.is_dir() and not legacy.exists()):
            return modern
        return legacy

    if client_key == "cursor":
        if workspace_dir is not None and str(workspace_dir).strip():
            return Path(workspace_dir).expanduser() / ".cursor" / "mcp.json"
        return home / ".cursor" / "mcp.json"

    if client_key == "claude_desktop":
        if sys.platform.startswith("win") or os.name == "nt":
            appdata = os.environ.get("APPDATA", "").strip()
            base = Path(appdata) if appdata else (home / "AppData" / "Roaming")
            return base / "Claude" / "claude_desktop_config.json"
        if sys.platform == "darwin":
            return home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
        xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
        base = Path(xdg) if xdg else (home / ".config")
        return base / "Claude" / "claude_desktop_config.json"

    # claude_code -> project-local .mcp.json
    base_dir = Path(workspace_dir).expanduser() if workspace_dir is not None and str(workspace_dir).strip() else Path.cwd()
    return base_dir / ".mcp.json"


def build_mcp_entry(
    transport: str = "stdio",
    *,
    python_exe: str | None = None,
    app_dir: str | None = None,
    exe_path: str | None = None,
    url: str | None = None,
    host: str = api_server.DEFAULT_HOST,
    port: int | None = None,
    token: str | None = None,
    api_config_loader: Any = None,
) -> dict[str, Any]:
    """Build a single MCP server entry dict for either 'stdio' or 'http' transport."""
    t_norm = normalize_transport(transport)
    if t_norm == "stdio":
        resolved_exe = exe_path
        if not resolved_exe and not python_exe and getattr(sys, "frozen", False):
            resolved_exe = sys.executable
        if resolved_exe:
            return {
                "command": str(Path(resolved_exe)),
                "args": ["--mcp"],
            }
        py = str(python_exe or sys.executable)
        root = Path(app_dir) if app_dir else core.APP_ROOT
        return {
            "command": py,
            "args": [str((root / "src" / "server" / "duzk_mcp_server.py").resolve())],
        }

    # Streamable HTTP (2025/2026 MCP)
    clean_url = str(url or "").strip()
    clean_token = None if token is None else str(token).strip()
    need_cfg = (not clean_url and port is None) or clean_token is None
    cfg: dict[str, Any] = {}
    if need_cfg:
        loader = api_config_loader if callable(api_config_loader) else core.load_api_config
        loaded = loader()
        if isinstance(loaded, dict):
            cfg = loaded

    if not clean_url:
        effective_port = int(port if port is not None else cfg.get("port") or api_server.DEFAULT_PORT)
        effective_host = str(host or api_server.DEFAULT_HOST).strip() or api_server.DEFAULT_HOST
        clean_url = f"http://{effective_host}:{effective_port}/mcp"

    if clean_token is None:
        clean_token = str(cfg.get("token") or "").strip()

    headers = {"Authorization": f"Bearer {clean_token}"} if clean_token else {}
    return {
        "type": "http",
        "url": clean_url,
        "headers": headers,
    }


def _atomic_write_text(dest: Path, text: str) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=str(dest.parent),
            prefix=f".{dest.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, dest)
    except Exception:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


def _load_existing_config(dest: Path) -> dict[str, Any]:
    if not dest.exists():
        return {}
    raw = dest.read_text(encoding="utf-8")
    if not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Existing MCP config at '{dest}' is not valid JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError(f"Existing MCP config at '{dest}' must be a JSON object")
    return dict(parsed)


def write_mcp_client_config(
    client: str,
    *,
    transport: str = "stdio",
    target_path: str | Path | None = None,
    workspace_dir: str | Path | None = None,
    home_dir: str | Path | None = None,
    server_name: str | None = None,
    dry_run: bool = False,
    python_exe: str | None = None,
    app_dir: str | None = None,
    exe_path: str | None = None,
    url: str | None = None,
    host: str = api_server.DEFAULT_HOST,
    port: int | None = None,
    token: str | None = None,
    api_config_loader: Any = None,
) -> dict[str, Any]:
    """Merge DuzkBrowser MCP server config into client's JSON file with .bak backup & atomic os.replace."""
    client_key = normalize_client_name(client)
    t_norm = normalize_transport(transport)
    srv_name = str(server_name or default_server_name(t_norm)).strip()
    if not srv_name:
        raise ValueError("server_name cannot be empty")

    dest = (
        Path(target_path).expanduser()
        if target_path is not None
        else resolve_client_config_path(client_key, workspace_dir=workspace_dir, home_dir=home_dir)
    )

    merged = _load_existing_config(dest)
    existing_servers = merged.get("mcpServers")
    if existing_servers is None:
        servers_map: dict[str, Any] = {}
    elif isinstance(existing_servers, dict):
        servers_map = dict(existing_servers)
    else:
        raise ValueError(f"Existing 'mcpServers' in '{dest}' must be a JSON object")

    entry = build_mcp_entry(
        t_norm,
        python_exe=python_exe,
        app_dir=app_dir,
        exe_path=exe_path,
        url=url,
        host=host,
        port=port,
        token=token,
        api_config_loader=api_config_loader,
    )
    # Clean up stale legacy 'cloakbrowser' entry if it pointed to the old CloakBrowserApp path
    if srv_name == "duzkbrowser" and "cloakbrowser" in servers_map:
        old_entry = servers_map.get("cloakbrowser")
        if isinstance(old_entry, dict):
            old_blob = json.dumps(old_entry, ensure_ascii=False)
            if "CloakBrowserApp" in old_blob or "cloak_mcp_server.py" in old_blob:
                servers_map.pop("cloakbrowser", None)
    servers_map[srv_name] = entry
    merged["mcpServers"] = servers_map

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "client": client_key,
            "transport": t_norm,
            "server_name": srv_name,
            "path": str(dest),
            "backup_path": None,
            "entry": entry,
            "config": merged,
            "servers_count": len(servers_map),
        }

    backup_path: Path | None = None
    if dest.exists():
        backup_path = dest.with_name(f"{dest.name}.bak")
        original_text = dest.read_text(encoding="utf-8")
        _atomic_write_text(backup_path, original_text)

    rendered = json.dumps(merged, ensure_ascii=False, indent=2) + "\n"
    _atomic_write_text(dest, rendered)

    return {
        "ok": True,
        "dry_run": False,
        "client": client_key,
        "transport": t_norm,
        "server_name": srv_name,
        "path": str(dest),
        "backup_path": str(backup_path) if backup_path else None,
        "entry": entry,
        "config": merged,
        "servers_count": len(servers_map),
    }
