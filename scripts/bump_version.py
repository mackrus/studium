import argparse
import re
import subprocess
import sys
from pathlib import Path


def run(cmd: list[str]) -> None:
    subprocess.run(cmd, check=True)


def compute_next_version(current: str, target: str) -> str:
    major, minor, patch = map(int, current.split("."))
    if target == "patch":
        return f"{major}.{minor}.{patch + 1}"
    if target == "minor":
        return f"{major}.{minor + 1}.0"
    if target == "major":
        return f"{major + 1}.0.0"
    if re.fullmatch(r"\d+\.\d+\.\d+", target):
        return target
    raise ValueError(f"Invalid version target: {target!r} (use patch, minor, major, or X.Y.Z)")


def main() -> int:
    parser = argparse.ArgumentParser(description="Bump studium-cli version and optionally release.")
    parser.add_argument(
        "target",
        nargs="?",
        default="patch",
        help="patch (default), minor, major, or explicit X.Y.Z",
    )
    parser.add_argument(
        "--release",
        action="store_true",
        help="Run tests, commit pyproject.toml + uv.lock, tag vX.Y.Z, and push to origin.",
    )
    args = parser.parse_args()

    pyproject_path = Path("pyproject.toml")
    if not pyproject_path.exists():
        print("Error: pyproject.toml not found", file=sys.stderr)
        return 1

    if args.release:
        status = subprocess.check_output(["git", "status", "--porcelain"], text=True).strip()
        if status:
            print("Error: git working tree is dirty. Commit or stash changes before --release.", file=sys.stderr)
            return 1

    content = pyproject_path.read_text()
    match = re.search(r'^version = "(\d+\.\d+\.\d+)"', content, flags=re.MULTILINE)
    if not match:
        print("Error: version string not found in pyproject.toml", file=sys.stderr)
        return 1

    current = match.group(1)
    new_version = compute_next_version(current, args.target)
    new_content = re.sub(
        r'^version = "\d+\.\d+\.\d+"',
        f'version = "{new_version}"',
        content,
        count=1,
        flags=re.MULTILINE,
    )
    pyproject_path.write_text(new_content)
    print(f"Bumped version: {current} -> {new_version}")

    if args.release:
        run(["uv", "lock"])
        run(["uv", "run", "pytest"])
        run(["git", "add", "pyproject.toml", "uv.lock"])
        run(["git", "commit", "-m", f"chore: bump version to {new_version}"])
        run(["git", "tag", f"v{new_version}"])
        run(["git", "push", "origin", "main", f"v{new_version}"])
        print(f"Released v{new_version} (GitHub Actions will publish to PyPI via OIDC).")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
