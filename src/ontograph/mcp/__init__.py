"""OntoGraph Phase 4E universal, client-independent MCP server package (`mcp==2.4.0`).

Server/transport modules (`ontograph.mcp.server`, `ontograph.mcp.auth`, `ontograph.mcp.lifecycle`)
depend on the optional `ontograph[mcp]` extra and are imported lazily so `ontograph` core,
`ontograph mcp-config`, and `ontograph doctor --mcp` remain runnable without `mcp` installed.
"""

from __future__ import annotations

from ontograph.mcp.client_configs import ALL_CLIENTS, ClientConfigOutput, generate_client_config
from ontograph.mcp.config import MCPServerConfig, OutputMode, TransportKind, is_loopback_host

__all__ = [
    "ALL_CLIENTS",
    "ClientConfigOutput",
    "MCPServerConfig",
    "OutputMode",
    "TransportKind",
    "generate_client_config",
    "is_loopback_host",
]
