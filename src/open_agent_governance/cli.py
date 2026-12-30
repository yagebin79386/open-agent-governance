"""Command line access to provenance and file checks."""
import argparse
import json
from pathlib import Path

from . import build, check


def main(argv: list[str] | None = None) -> int:
    """Print a provenance record or report drift with exit status one."""
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    stamp = commands.add_parser("provenance")
    stamp.add_argument("--manifest", type=Path, required=True)
    stamp.add_argument("--repo-root", type=Path, default=Path.cwd())
    stamp.add_argument("--model")
    stamp.add_argument("--substrate")
    stamp.add_argument("--profile")
    stamp.add_argument("--run-id")
    stamp.add_argument("--out", type=Path)
    verify = commands.add_parser("check")
    verify.add_argument("--deploy-clone", type=Path, default=Path.cwd())
    verify.add_argument("--agent-clone")
    verify.add_argument("--manifest-glob", default="*.manifest.json")
    verify.add_argument("--map", nargs=2, action="append", default=[])
    verify.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "provenance":
        record = build(json.loads(args.manifest.read_text()), repo_root=args.repo_root,
                       model=args.model, substrate=args.substrate, profile=args.profile,
                       run_id=args.run_id)
        output = json.dumps(record, ensure_ascii=False, indent=2)
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(output + "\n")
        print(output)
        return 0

    agent = args.deploy_clone
    if args.agent_clone is not None:
        agent = Path(args.agent_clone) if args.agent_clone else None
    mapping = [(prefix, Path(directory)) for prefix, directory in args.map]
    result = check(args.deploy_clone, agent, args.manifest_glob, mapping)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"Declared protected files: {result['surfaces_declared']}, "
              f"Checked deployed files: {result['files_checked']}, "
              f"{'CLEAN' if result['clean'] else 'DRIFT FOUND'}")
        for item in result["findings"] + result["notes"]:
            print(f"[{item['kind']}] {item['surface']}: {item['detail']}")
    return 0 if result["clean"] else 1
