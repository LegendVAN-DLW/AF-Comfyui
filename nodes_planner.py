"""MiniMax-H3 canvas and duration planner nodes.

The two nodes here solve the two arithmetic traps that silently degrade H3
output: an off-grid frame count and an off-grid canvas. Both are pure
functions of the widgets, so they stay cheap and fully cacheable.
"""

from __future__ import annotations

from .constraints import (
    FPS,
    MAX_PROMPT_CHARS,
    SUPPORTED_RATIOS,
    TRAINED_MAX_FRAMES,
    TRAINED_MIN_FRAMES,
    is_legal_frame_count,
    resolve_2k,
    resolve_768p,
    snap_frames_up,
)

CATEGORY = "H3/Planning"


class H3CanvasPlanner:
    """Resolve a legal H3 canvas for a ratio and quality tier.

    Emits width/height ready for MiniMaxH3ImageToVideo, plus the effective
    frame length so a downstream sampler never has to re-derive the grid.
    """

    CATEGORY = CATEGORY
    FUNCTION = "plan"
    RETURN_TYPES = ("INT", "INT", "INT", "STRING")
    RETURN_NAMES = ("width", "height", "length", "report")

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "tier": (["768p", "2K"], {"default": "768p"}),
                "aspect_ratio": (list(SUPPORTED_RATIOS), {"default": "16:9"}),
                "duration_seconds": (
                    "FLOAT",
                    {"default": 5.0, "min": 0.5, "max": 60.0, "step": 0.1},
                ),
                "long_edge_cap": (
                    "INT",
                    {
                        "default": 0,
                        "min": 0,
                        "max": 4096,
                        "step": 32,
                        "tooltip": "0 disables the clamp and uses the tier's native shape. "
                        "Set a value only to force a smaller canvas; the 2K tier needs "
                        ">=2560 for 16:9, so a 1536 cap silently downgrades it.",
                    },
                ),
            }
        }

    def plan(self, tier, aspect_ratio, duration_seconds, long_edge_cap):
        width, height = resolve_768p(aspect_ratio) if tier == "768p" else resolve_2k(aspect_ratio)

        clamped = long_edge_cap > 0 and max(width, height) > long_edge_cap
        if clamped:
            long_edge = max(width, height)
            scale = long_edge_cap / long_edge
            if width >= height:
                width = long_edge_cap
                height = max(32, int(round(height * scale / 32)) * 32)
            else:
                height = long_edge_cap
                width = max(32, int(round(width * scale / 32)) * 32)

        length = snap_frames_up(duration_seconds * FPS)
        clamped = length > TRAINED_MAX_FRAMES
        if clamped:
            length = TRAINED_MAX_FRAMES
        below = length < TRAINED_MIN_FRAMES
        if below:
            length = TRAINED_MIN_FRAMES

        notes = [
            f"{width}x{height} {tier} {aspect_ratio}",
            f"{length} frames = {length / FPS:.2f}s at {FPS}fps",
            f"grid check: 17n+5 -> {(length - 5) // 17}n",
        ]
        if clamped:
            notes.append(f"duration clamped to the trained ceiling ({TRAINED_MAX_FRAMES} frames)")
        if below:
            notes.append(f"duration raised to the trained floor ({TRAINED_MIN_FRAMES} frames)")
        if clamped:
            notes.append(f"long edge clamped to {long_edge_cap}")

        return (width, height, length, " | ".join(notes))


class H3DurationPlanner:
    """Snap seconds onto the 17n+5 frame grid without touching the canvas."""

    CATEGORY = CATEGORY
    FUNCTION = "plan"
    RETURN_TYPES = ("INT", "FLOAT", "BOOL")
    RETURN_NAMES = ("length", "actual_seconds", "changed")

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "duration_seconds": (
                    "FLOAT",
                    {"default": 5.0, "min": 0.0, "max": 60.0, "step": 0.1},
                ),
                "allow_above_trained": ("BOOLEAN", {"default": False}),
            }
        }

    def plan(self, duration_seconds, allow_above_trained):
        requested = duration_seconds * FPS
        length = snap_frames_up(requested)
        if not allow_above_trained and length > TRAINED_MAX_FRAMES:
            length = TRAINED_MAX_FRAMES
        if length < TRAINED_MIN_FRAMES and not allow_above_trained:
            length = TRAINED_MIN_FRAMES
        assert is_legal_frame_count(length), "snap_frames_up produced an off-grid length"
        return (length, round(length / FPS, 3), length != int(round(requested)))


class H3SplitPlanner:
    """Split a target duration into chained segments that stay on the frame grid.

    Chaining H3 clips needs each seam to land on a legal length, otherwise the
    joint-context samplers drift. This returns one length per segment plus the
    overlap that keeps motion continuous across the join.
    """

    CATEGORY = CATEGORY
    FUNCTION = "split"
    RETURN_TYPES = ("STRING", "INT", "INT")
    RETURN_NAMES = ("segment_lengths", "segments", "seam_overlap_frames")

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "total_seconds": (
                    "FLOAT",
                    {"default": 15.0, "min": 1.0, "max": 120.0, "step": 0.5},
                ),
                "segment_seconds": (
                    "FLOAT",
                    {"default": 5.0, "min": 0.5, "max": 15.0, "step": 0.5},
                ),
                "seam_overlap_frames": (
                    "INT",
                    {"default": 4, "min": 0, "max": 68, "step": 4},
                ),
            }
        }

    def split(self, total_seconds, segment_seconds, seam_overlap_frames):
        target = snap_frames_up(total_seconds * FPS)
        base = snap_frames_up(segment_seconds * FPS)
        base = max(TRAINED_MIN_FRAMES, min(TRAINED_MAX_FRAMES, base))

        # Each extra segment only adds (base - overlap) new frames.
        step = max(1, base - seam_overlap_frames)
        if target <= base:
            return (str(base), 1, seam_overlap_frames)

        segments = 1 + -(-(target - base) // step)  # ceil division
        lengths = [base] * segments
        # Trim the final segment so the sum of new frames lands on the target.
        covered = base + (segments - 1) * step
        excess = covered - target
        if excess:
            trimmed = snap_frames_up(base - excess) if base - excess >= TRAINED_MIN_FRAMES else base
            lengths[-1] = max(TRAINED_MIN_FRAMES, trimmed)

        return (",".join(str(n) for n in lengths), segments, seam_overlap_frames)


class H3PromptGuard:
    """Normalize a prompt and report the fields H3 refuses to infer.

    H3 runs CFG-free (BasicGuider cfg=1, no negative branch), so "no X" phrasing
    is inert. This node flags it rather than silently letting it through.
    """

    CATEGORY = CATEGORY
    FUNCTION = "check"
    RETURN_TYPES = ("STRING", "STRING", "INT")
    RETURN_NAMES = ("prompt", "warnings", "char_count")

    NEGATION_MARKERS = (
        "no ",
        "not ",
        "without ",
        "avoid ",
        "never ",
        "don't ",
        "do not ",
        "exclude ",
        "no,",
    )
    REQUIRED_FIELDS = ("integrated_multimodal_description",)

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "prompt": (
                    "STRING",
                    {
                        "default": "integrated_multimodal_description: [Shot 1] ...\n"
                        "overall_soundscape: ...\n"
                        "non_diegetic_music: ...",
                        "multiline": True,
                    },
                ),
                "auto_append_audio_fields": ("BOOLEAN", {"default": True}),
            }
        }

    def check(self, prompt, auto_append_audio_fields):
        text = (prompt or "").strip()
        warnings = []

        lowered = text.lower()
        hits = [m.strip() for m in self.NEGATION_MARKERS if m in lowered]
        if hits:
            warnings.append(
                "CFG-free model: negative phrasing "
                + "/".join(hits)
                + " has no effect, restate the desired content positively"
            )

        missing = [f for f in self.REQUIRED_FIELDS if f not in lowered]
        if missing and auto_append_audio_fields and text:
            text = "integrated_multimodal_description: " + text

        for field in ("overall_soundscape", "non_diegetic_music"):
            if field in lowered:
                continue
            if auto_append_audio_fields:
                text += f"\n{field}: N/A"
                warnings.append(f"{field} was absent and filled with N/A")
            else:
                warnings.append(f"{field} is absent; ambiguity invites unwanted speech")

        if len(text) > MAX_PROMPT_CHARS:
            warnings.append(
                f"prompt is {len(text)} chars, over the {MAX_PROMPT_CHARS} serving cap"
            )

        return (text, " | ".join(warnings), len(text))


NODE_CLASS_MAPPINGS = {
    "H3CanvasPlanner": H3CanvasPlanner,
    "H3DurationPlanner": H3DurationPlanner,
    "H3SplitPlanner": H3SplitPlanner,
    "H3PromptGuard": H3PromptGuard,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "H3CanvasPlanner": "H3 Canvas Planner",
    "H3DurationPlanner": "H3 Duration Planner",
    "H3SplitPlanner": "H3 Split Planner",
    "H3PromptGuard": "H3 Prompt Guard",
}