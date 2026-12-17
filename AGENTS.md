# AGENTS.md — `studium-cli`

## Test & Lint
- Run tests: `uv run pytest`
- Install editable locally: `uv tool install --force --editable .`

## Release to PyPI
PyPI publishing is automated via `.github/workflows/publish.yml` (OIDC Trusted Publishing on `v*` tags).

To release a new version after committing your changes:
```bash
uv run scripts/bump_version.py patch --release   # or: minor, major, or X.Y.Z
```
This checks for a clean working tree, bumps `pyproject.toml`, updates `uv.lock`, runs `uv run pytest`, commits, tags `vX.Y.Z`, and pushes `main` + the tag to `origin`.
