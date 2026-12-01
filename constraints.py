"""Hard numeric constraints of MiniMax-H3, single source of truth.

Every constant here is traceable to a published source. Do not "round" them.
"""

from __future__ import annotations

# Frame rate is fixed by the model; there is no fps widget on H3.
FPS = 24

# Legal frame counts follow length = 17 * n + 5.
FRAME_BLOCK = 17
FRAME_OFFSET = 5

# Released checkpoints were trained inside this window.
# 124 == 17*7+5 (5.17s), 362 == 17*21+5 (15.08s).
TRAINED_MIN_FRAMES = 124
TRAINED_MAX_FRAMES = 362

# Width/height must be multiples of 32 (VisualVAE 16x spatial, patch 2x2).
SIZE_MULTIPLE = 32

# Temporal latent compression factor; use it to align segment boundaries.
TEMPORAL_STRIDE = 4

# 768p tier: the short edge is 768 and the total area is held near 1 MP so that
# wider aspect ratios trade height for width. 1344x768 and 1536x672 both equal
# this area exactly, which is how the official shapes are produced.
AREA_768P = 1_032_192

# 2K tier: the short edge is pinned at 1440 and the long edge follows the ratio.
SHORT_EDGE_2K = 1440

# Aspect ratios the model documents as supported.
SUPPORTED_RATIOS = ("21:9", "16:9", "4:3", "1:1", "3:4", "9:16")

# Prompt length ceiling on the serving path.
MAX_PROMPT_CHARS = 7000


def snap_area(size: float) -> int:
    """Round a pixel edge to the nearest legal multiple, never below 32."""
    return max(SIZE_MULTIPLE, int(round(size / SIZE_MULTIPLE)) * SIZE_MULTIPLE)


def snap_area_floor(size: float) -> int:
    """Round down to a legal multiple; used where overshooting would break a cap."""
    return max(SIZE_MULTIPLE, int(size // SIZE_MULTIPLE) * SIZE_MULTIPLE)


def is_legal_frame_count(frames: int) -> bool:
    return frames >= FRAME_OFFSET and (frames - FRAME_OFFSET) % FRAME_BLOCK == 0


def snap_frames_up(frames: float) -> int:
    """Snap upward onto the 17n+5 grid, which is what the model expects."""
    if frames <= FRAME_OFFSET:
        return FRAME_OFFSET
    blocks = -(-int(round(frames)) - FRAME_OFFSET) // FRAME_BLOCK  # ceil division
    return FRAME_BLOCK * blocks + FRAME_OFFSET


def ratio_parts(ratio: str) -> tuple[int, int]:
    left, _, right = ratio.partition(":")
    return int(left), int(right)


def resolve_768p(ratio: str) -> tuple[int, int]:
    """Official 768p tier: constant area, short edge lands on 768 for 16:9."""
    w, h = ratio_parts(ratio)
    span = max(w, h) / min(w, h)
    long_edge = snap_area((AREA_768P * span) ** 0.5)
    short_edge = snap_area(AREA_768P / long_edge)
    return (long_edge, short_edge) if w >= h else (short_edge, long_edge)


def resolve_2k(ratio: str) -> tuple[int, int]:
    """Official 2K tier: short edge pinned at 1440, long edge follows the ratio."""
    w, h = ratio_parts(ratio)
    long_edge = snap_area(SHORT_EDGE_2K * max(w, h) / min(w, h))
    return (long_edge, SHORT_EDGE_2K) if w >= h else (SHORT_EDGE_2K, long_edge)