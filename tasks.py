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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="task", required=True)
    sub.add_parser("setup", help="Install the project and dev dependencies")
    data_parser = sub.add_parser("data", help="Regenerate data/erp_database.db from configs/world.yaml")
    data_parser.add_argument("--seed", type=int, default=None, help="Override configs/world.yaml's seed")
    sub.add_parser("test", help="Run the test suite")
    args = parser.parse_args()

    if args.task == "setup":
        setup()
    elif args.task == "data":
        data(args.seed)
    elif args.task == "test":
        test()


if __name__ == "__main__":
    main()
