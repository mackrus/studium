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
studium assignments
```

## Development

To run the tool locally without installing:
```bash
uv run studium <command>
```
