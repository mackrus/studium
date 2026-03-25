# Studium CLI

A command-line tool for Uppsala University's Canvas instance (Studium).

## Installation

### 1. Install UV

UV is required to run and install this tool. See the [UV documentation](https://github.com/astral-sh/uv).

```bash
curl -sSfL https://astral-sh.uv.io/install.sh | sh
```

### 2. Install the CLI

You can install it directly from the source:

```bash
git clone https://github.com/mackrus/studium.git
cd studium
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
*(Configuration is stored in `~/.config/studium/.env`)*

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

# Force a refresh from the API and update the cache
studium assignments --force

# Get a Sketchybar-formatted string (󰑫 3)
studium assignments --format sketchybar

# Output raw JSON
studium assignments --format json
```

Sync with Canvas (updates cache and sends macOS notifications):
```bash
studium sync
```
*(Local cache is stored at `~/.cache/studium/assignments.json`)*

## Extensions

### Sketchybar (macOS)
Scripts and setup instructions for integration with Sketchybar are available in the [`contrib/sketchybar/`](contrib/sketchybar/) directory.

## Development

To run the tool locally without installing:
```bash
uv run studium <command>
```
