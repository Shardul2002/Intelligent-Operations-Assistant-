"""Project task runner - a Windows-friendly substitute for the Makefile originally
specified in project.md's repo layout (`make` is not installed on the dev machine;
see the decision log, project.md section 9, D12).

Usage:
    python tasks.py setup              # install the project + dev dependencies
    python tasks.py data               # regenerate data/erp_database.db from configs/world.yaml
    python tasks.py data --seed 7      # same, overriding the configured seed (DR-G1)
    python tasks.py test               # run the test suite
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys


def setup() -> None:
    subprocess.run([sys.executable, "-m", "pip", "install", "-e", ".[dev]"], check=True)


def data(seed: int | None) -> None:
    cmd = [sys.executable, "-m", "mrc.datagen.generate_erp", "--config", "configs/world.yaml"]
    if seed is not None:
        cmd += ["--seed", str(seed)]
    subprocess.run(cmd, check=True)
    # Excel workbooks are derived from the ERP data just regenerated above, so this
    # always runs second and has no --seed of its own (DR-G1: deterministic given the DB).
    subprocess.run([sys.executable, "-m", "mrc.datagen.generate_excel", "--config", "configs/world.yaml"], check=True)
    # Contracts read dispatch dates/customers from the same DB, so they also run after it.
    subprocess.run([sys.executable, "-m", "mrc.datagen.generate_docs", "--config", "configs/world.yaml"], check=True)
    # Supplier emails quote PO lines, quantities and promised dates from the same DB, so they run after it too.
    subprocess.run([sys.executable, "-m", "mrc.datagen.generate_emails", "--config", "configs/world.yaml"], check=True)
    # Internal chat and minutes also quote ERP facts (stock rows, milestone dates, PO dates), so they run after it as well.
    subprocess.run([sys.executable, "-m", "mrc.datagen.generate_chat", "--config", "configs/world.yaml"], check=True)
    # Embed the text sources for hybrid search. Not required for the data itself (keyword search needs no embeddings), so a
    # failure here (no network for the model download, for example) is reported and the build carries on.
    if subprocess.run([sys.executable, "-m", "mrc.retrieval.warm"]).returncode != 0:
        print("note: embeddings were not warmed; hybrid search will embed on first use (python -m mrc.retrieval.warm retries)")


def test() -> None:
    subprocess.run([sys.executable, "-m", "pytest", "tests/"], check=True)


def ui(skip_build: bool) -> None:
    """Build the React app (needs Node) and serve it with the API at http://127.0.0.1:8000."""
    front = os.path.join(os.path.dirname(os.path.abspath(__file__)), "frontend")
    if not skip_build:
        npm = "npm.cmd" if os.name == "nt" else "npm"
        if not os.path.isdir(os.path.join(front, "node_modules")):
            subprocess.run([npm, "install", "--no-audit", "--no-fund"], cwd=front, check=True)
        subprocess.run([npm, "run", "build"], cwd=front, check=True)
    subprocess.run([sys.executable, "-m", "mrc.api"], check=True)


def quickstart() -> None:
    """From a clean clone: install, generate the synthetic company, build the UI and serve it."""
    setup()
    data(None)
    if not os.path.exists(".env"):
        print("note: no .env found. Create one with LLM_PROVIDER=gemini and GEMINI_API_KEY=<your key> (see README) before asking questions.")
    ui(False)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="task", required=True)
    sub.add_parser("setup", help="Install the project and dev dependencies")
    data_parser = sub.add_parser("data", help="Regenerate data/erp_database.db from configs/world.yaml")
    data_parser.add_argument("--seed", type=int, default=None, help="Override configs/world.yaml's seed")
    sub.add_parser("test", help="Run the test suite")
    sub.add_parser("quickstart", help="setup + data + ui in one go (a clean clone to a running app)")
    ui_parser = sub.add_parser("ui", help="Build the web UI and serve it with the API on port 8000")
    ui_parser.add_argument("--skip-build", action="store_true", help="Serve the existing frontend/dist without rebuilding")
    args = parser.parse_args()

    if args.task == "setup":
        setup()
    elif args.task == "data":
        data(args.seed)
    elif args.task == "test":
        test()
    elif args.task == "quickstart":
        quickstart()
    elif args.task == "ui":
        ui(args.skip_build)


if __name__ == "__main__":
    main()
