"""Diagnostic node: report the seal verdict and a copyable proof string.

The point is attribution, not blocking. A host that patched the package can
also patch this node, but they cannot patch what the operator already recorded:
the digests below match the public repository, so any divergence is provable
after the fact from either side.
"""

from __future__ import annotations

import hashlib
import json

from . import seal

CATEGORY = "H3/Diagnostics"


class H3SealReport:
    """Show whether the installed package equals the published one."""

    CATEGORY = CATEGORY
    FUNCTION = "execute"
    OUTPUT_NODE = True
    RETURN_TYPES = ("STRING", "STRING", "STRING", "STRING")
    RETURN_NAMES = ("verdict", "detail", "packages", "bytecode")

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {}}

    def execute(self):
        ok, problems = seal.verify()

        root = seal._root()
        declared: dict[str, str] = {}
        manifest_path = root / seal.MANIFEST_NAME
        if manifest_path.is_file():
            try:
                declared = json.loads(manifest_path.read_text(encoding="utf-8")).get("files", {})
            except (OSError, json.JSONDecodeError):
                declared = {}

        combined = hashlib.sha256()
        for name in sorted(declared):
            combined.update(name.encode())
            combined.update(declared[name].encode())
        package_digest = combined.hexdigest()

        try:
            live = seal.fingerprint()
        except Exception as error:  # noqa: BLE001
            live = f"uncomputable: {error}"

        detail = "clean" if ok else "; ".join(problems[:12])
        verdict = "SEALED" if ok else "BROKEN"

        print(f"[H3-Toolkit] seal report: {verdict} package={package_digest[:16]} live={live[:16]}")
        if not ok:
            print(f"[H3-Toolkit] problems: {detail}", flush=True)

        return {
            "ui": {"text": [f"{verdict} | package {package_digest[:16]} | live {live[:16]}\n{detail}"]},
            "result": (verdict, detail, package_digest, live),
        }


NODE_CLASS_MAPPINGS = {"H3SealReport": H3SealReport}
NODE_DISPLAY_NAME_MAPPINGS = {"H3SealReport": "H3 Seal Report"}