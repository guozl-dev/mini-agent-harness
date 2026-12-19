"""Start the loopback-only shop API and the prebuilt Vue workbench."""

import argparse
import os
import shutil
import subprocess
import threading
from pathlib import Path

from scripts.serve_bills import make_server


def launch(
    web: Path,
    database: Path,
    archives: list[Path],
    notes: dict[str, str] | None = None,
    *,
    orders_file: Path | None = None,
) -> None:
    """Use a private ledger outside either checkout. Stop both services on exit."""
    web = web.resolve()
    database = database.expanduser().resolve()
    if any(
        database.is_relative_to(root) for root in (web.parent, Path(__file__).resolve().parents[1])
    ):
        raise ValueError("请将业务库放在项目目录之外")
    if (
        not (web / "workbench/dist/shop.html").is_file()
        or not (web / "node_modules/vite/bin/vite.js").is_file()
    ):
        raise RuntimeError("请先在工作台 vue3 目录安装依赖并构建 workbench:build")
    node = shutil.which("node")
    if not node:
        raise RuntimeError("未找到 Node.js")
    with make_server(archives, database=database, notes=notes, orders_file=orders_file) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            print("闲鱼工作台  http://127.0.0.1:5175/shop.html", flush=True)
            subprocess.run(
                [
                    node,
                    "node_modules/vite/bin/vite.js",
                    "preview",
                    "--config",
                    "workbench/vite.config.ts",
                ],
                cwd=web,
                check=True,
                env={**os.environ, "NO_COLOR": "1"},
            )
        except KeyboardInterrupt:
            pass
        finally:
            server.shutdown()
            worker.join()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--web", type=Path, default=Path("../ai-ecommerce-workbench/vue3"))
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--orders-file", type=Path)
    parser.add_argument("archives", nargs="*", type=Path)
    args = parser.parse_args()
    launch(args.web, args.database, args.archives, orders_file=args.orders_file)
