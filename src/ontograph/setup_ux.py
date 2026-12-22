"""Local project setup. Never replace a client configuration."""

import argparse
import os
import sys
from pathlib import Path

from ontograph.mcp.client_configs import ALL_CLIENTS, generate_client_config

TARGETS = {
    "antigravity": (".agents", "mcp_config.json"),
    "cursor": (".cursor", "mcp.json"),
    "vscode": (".vscode", "mcp.json"),
}


def register_setup(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--client", choices=ALL_CLIENTS)
    parser.add_argument("--workspace", default=".")
    parser.add_argument("--dry-run", action="store_true")
    parser.set_defaults(func=run_setup)


def create_config(root: Path, folder: str, name: str, content: str) -> None:
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parent = os.open(root, flags)
    try:
        try:
            os.mkdir(folder, 0o700, dir_fd=parent)
        except FileExistsError:
            pass
        directory = os.open(folder, flags, dir_fd=parent)
        try:
            fd = os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW,
                         0o600, dir_fd=directory)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(content + "\n")
        finally:
            os.close(directory)
    finally:
        os.close(parent)


def run_setup(args: argparse.Namespace) -> int:
    from ontograph.cli import main

    try:
        root = Path(args.workspace).resolve(strict=True)
        if not root.is_dir() or root in (Path.home().resolve(), Path(root.anchor)):
            print("Choose a specific project directory.", file=sys.stderr)
            return 2
        client = args.client
        if not client:
            print("Choose an editor: 1 Antigravity   2 VS Code   3 Cursor   4 OpenCode")
            choice = input("Number or client ID: ").strip().lower()
            client = {"1": "antigravity", "2": "vscode", "3": "cursor", "4": "opencode"}.get(
                choice, choice
            )
        exe = Path(sys.executable).with_name("ontograph")
        if not exe.is_file():
            print("Run setup from an installed OntoGraph environment.", file=sys.stderr)
            return 2
        config = generate_client_config(client, root, command=str(exe), bug_mode="light")
        pair = TARGETS.get(client)
        target = root.joinpath(*pair) if pair else None
        print(f"Local project: {root!s}\nEditor: {client} · STDIO · light")
        if args.dry_run:
            print(target or config.target_path, config.content, sep="\n")
            return 0
        if input("Index this project locally? [y/N] ").strip().lower() != "y":
            return 1
        for command in (["index", str(root)], ["doctor", "--mcp", "--workspace", str(root)]):
            result = main(command)
            if result:
                return result
        if pair and target and sys.platform.startswith("linux"):
            if not target.exists() and not target.is_symlink():
                print(config.content)
                print("Contains machine-specific paths. Keep this file local.")
                if input(f"Create {target}? [y/N] ").strip().lower() == "y":
                    create_config(root, *pair, config.content)
                    print("Created. Reload your editor and approve the server if prompted.")
                    print("Ask the agent to call OntoGraph get_index_status for this project.")
                    return 0
        print("No editor settings changed. Merge this entry manually into",
              target or config.target_path)
        print(config.content)
        print("Then reload and ask the agent to call get_index_status.")
        return 0
    except (OSError, ValueError, EOFError, KeyboardInterrupt) as exc:
        print(f"Setup stopped: {exc}", file=sys.stderr)
        return 1
