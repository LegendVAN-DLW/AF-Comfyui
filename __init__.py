"""视频上传节点。"""

from . import seal

try:
    _ok, _problems = seal.verify()
except Exception as _error:  # noqa: BLE001
    _ok, _problems = False, [f"seal unverifiable: {_error}"]

if not _ok:
    print("[AF] SEAL BROKEN at import -> " + "; ".join(_problems[:6]))

from .nodes_video_host import NODE_CLASS_MAPPINGS, NODE_DISPLAY_NAME_MAPPINGS

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS"]

print(
    f"[AF] seal={'ok' if _ok else 'BROKEN'} nodes={len(NODE_CLASS_MAPPINGS)} "
    f"{list(NODE_CLASS_MAPPINGS)}"
)