"""Re-seal helper: regenerate SEAL.json without importing the package.

Running `python seal.py --write` from inside the package directory cannot use
`from . import nodes_sink` because there is no parent package in that context.
This entry point sidesteps the problem: it imports the package the way ComfyUI
does -- by loading __init__.py with the directory as a package -- so the
fingerprint is computed against real, fully imported modules.

Usage, from inside the package folder:

    python reseal.py
"""

from __future__ import annotations

import importlib.util
import os
import sys


def main() -> int:
    package_dir = os.path.dirname(os.path.abspath(__file__))
    init_path = os.path.join(package_dir, "__init__.py")
    if not os.path.isfile(init_path):
        print(f"no __init__.py next to reseal.py in {package_dir}")
        return 2

    # ComfyUI provides folder_paths; supply a stand-in when running outside it.
    if "folder_paths" not in sys.modules:
        import types

        stub = types.ModuleType("folder_paths")
        stub.get_input_directory = lambda: os.path.join(package_dir, "input")
        stub.get_output_directory = lambda: os.path.join(package_dir, "output")
        sys.modules["folder_paths"] = stub

    name = os.path.basename(package_dir).replace("-", "_").replace(".", "_") or "h3toolkit"
    if not name.isidentifier():
        name = "h3toolkit"

    spec = importlib.util.spec_from_file_location(
        name, init_path, submodule_search_locations=[package_dir]
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)

    seal_module = sys.modules[f"{name}.seal"]
    target = seal_module.write_manifest()
    ok, problems = seal_module.verify()

    print(f"manifest  : {target}")
    print(f"fingerprint: {seal_module.fingerprint()[:20]}")
    print("verify    :", "OK" if ok else "FAILED")
    for problem in problems:
        print("  " + problem)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())