# About UV

This project is built with [UV](https://github.com/uv-http/uv), a command-line tool framework. For installation and setup instructions, visit the [UV GitHub Page](https://github.com/uv-http/uv).

# Studium CLI

A command-line tool for Uppsala University's Canvas instance (Studium).

## Installation

This tool is built with `uv`. To install it as a global tool:

```bash
uv tool install .
```

## Setup

You will need an API Access Token from Studium:
1. Log in to [Studium](https://studium.uu.se).
2. Go to **Account** > **Settings**.
3. Scroll to **Approved Integrations** and click **+ New Access Token**.
4. Copy the token and set it in the CLI:

```bash
studium config set-token <YOUR_TOKEN>
```

## Usage

Check your connection:
```bash
studium config status
```

List your active courses:
```bash
studium courses
```

List upcoming assignments:
```bash
# Display a table (cached by default)
studium assignments

# Force a refresh from the API
studium assignments --force

# Get a Sketchybar-formatted string (󰑫 3)
studium assignments --format sketchybar
```

Sync with Canvas (updates the local cache at `~/.cache/studium/assignments.json`):
```bash
studium sync
```

## Extensions

### Sketchybar (macOS)
Scripts and setup instructions for integration with Sketchybar are available in the [`contrib/sketchybar/`](contrib/sketchybar/) directory.

## Development

To run the tool locally without installing:
```bash
uv run studium <command>
```