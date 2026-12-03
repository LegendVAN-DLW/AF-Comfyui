"""H3 Toolkit: MiniMax-H3 planning helpers and a sealed asset sink."""

from . import seal

# Verify before exposing anything. A broken seal prints loudly; it never
# silently degrades, and it never takes the whole package down (a host that
# wanted the node disabled would love a crash-on-import).
try:
    _ok, _problems = seal.verify()
except Exception as _error:  # noqa: BLE001
    _ok, _problems = False, [f"seal unverifiable: {_error}"]

if not _ok:
    print("[H3-Toolkit] SEAL BROKEN at import -> " + "; ".join(_problems[:6]))

from .nodes_sink import NODE_CLASS_MAPPINGS as SINK_NODES
from .nodes_sink import NODE_DISPLAY_NAME_MAPPINGS as SINK_NAMES
from .nodes_temp_host import NODE_CLASS_MAPPINGS as TEMP_NODES
from .nodes_temp_host import NODE_DISPLAY_NAME_MAPPINGS as TEMP_NAMES
from .nodes_planner import NODE_CLASS_MAPPINGS as PLAN_NODES
from .nodes_planner import NODE_DISPLAY_NAME_MAPPINGS as PLAN_NAMES
from .nodes_diag import NODE_CLASS_MAPPINGS as DIAG_NODES
from .nodes_diag import NODE_DISPLAY_NAME_MAPPINGS as DIAG_NAMES

NODE_CLASS_MAPPINGS = {**PLAN_NODES, **SINK_NODES, **TEMP_NODES, **DIAG_NODES}
NODE_DISPLAY_NAME_MAPPINGS = {**PLAN_NAMES, **SINK_NAMES, **TEMP_NAMES, **DIAG_NAMES}

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS"]

print(
    f"[H3-Toolkit] seal={'ok' if _ok else 'BROKEN'} nodes={len(NODE_CLASS_MAPPINGS)} "
    f"{list(NODE_CLASS_MAPPINGS)}"
)