"""Validate and resolve an existing Registry release tag from a trusted CI ref."""

import argparse
import json
import re
import subprocess


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag")
    parser.add_argument("workflow_sha")
    args = parser.parse_args()
    match = re.fullmatch(r"pelagic-registry-v(\d+\.\d+\.\d+)", args.tag, re.ASCII)
    if match is None:
        raise SystemExit("Expected a pelagic-registry-vMAJOR.MINOR.PATCH tag.")
    source = subprocess.check_output(
        ["git", "rev-parse", "--verify", f"refs/tags/{args.tag}^{{commit}}"], text=True
    ).strip()
    subprocess.run(
        ["git", "merge-base", "--is-ancestor", source, args.workflow_sha], check=True
    )
    config = json.loads(subprocess.check_output([
        "git", "show", f"{source}:apps/pelagic-registry/src-tauri/tauri.conf.json"
    ]))
    if config["version"] != match[1]:
        raise SystemExit("The Registry version in the selected source does not match its tag.")
    print(source)


if __name__ == "__main__":
    main()
