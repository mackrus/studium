import atexit
import json
import os
import subprocess
import sys
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from enum import StrEnum
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

import prompt_toolkit
import questionary
import requests
import typer
from dotenv import load_dotenv, set_key
from packaging.version import parse as parse_version
from typer.core import TyperGroup
from prompt_toolkit.key_binding import KeyBindings, merge_key_bindings
from prompt_toolkit.keys import Keys
from questionary import Style
from rich.console import Console
from rich.progress import (
    BarColumn,
    DownloadColumn,
    Progress,
    SpinnerColumn,
    TaskProgressColumn,
    TextColumn,
    TimeRemainingColumn,
    TransferSpeedColumn,
)
from rich.table import Table

COMMAND_ALIASES = {
    "ls": "list",
    "e": "explore",
    "c": "config",
    "dl": "download",
    "m": "modules",
    "f": "files",
    "a": "assignments",
    "an": "announcements",
    "o": "open",
    "u": "update",
}


REVERSE_ALIASES = {v: k for k, v in COMMAND_ALIASES.items()}


class AliasGroup(TyperGroup):
    """Resolve short command aliases (e.g. 'ls' -> 'list', 'e' -> 'explore')."""

    def get_command(self, ctx, cmd_name):
        canonical = COMMAND_ALIASES.get(cmd_name, cmd_name)
        cmd = super().get_command(ctx, canonical)
        if cmd is not None and canonical in REVERSE_ALIASES:
            alias_tag = f"(alias: {REVERSE_ALIASES[canonical]})"
            if cmd.help and alias_tag not in cmd.help:
                cmd.help = f"{cmd.help} {alias_tag}"
            if cmd.short_help and alias_tag not in cmd.short_help:
                cmd.short_help = f"{cmd.short_help} {alias_tag}"
        return cmd

    def resolve_command(self, ctx, args):
        _, cmd, args = super().resolve_command(ctx, args)
        return cmd.name, cmd, args


# Initialize Typer and Rich for pretty terminal output
app = typer.Typer(
    cls=AliasGroup,
    help="CLI for Canvas LMS (Uppsala University default)",
    context_settings={"help_option_names": ["-h", "--help"]},
)

console = Console()
err_console = Console(stderr=True)

# Configuration setup
CONFIG_DIR = Path.home() / ".config" / "studium"
ENV_PATH = CONFIG_DIR / ".env"
if not CONFIG_DIR.exists():
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)

# Cache setup
CACHE_DIR = Path.home() / ".cache" / "studium"
CACHE_FILE = CACHE_DIR / "assignments.json"
UPDATE_CHECK_FILE = CACHE_DIR / "last_update_check.txt"

DEFAULT_BASE_URL = "https://uppsala.instructure.com"

# Global state
state = {"verbose": False}


class CanvasClient:
    """A persistent client for interacting with the Canvas API."""

    def __init__(self):
        self.session = requests.Session()
        self._headers: dict[str, str] | None = None
        self._base_url: str | None = None
        self._api_url: str | None = None
        # Load environment once
        load_dotenv(ENV_PATH)

    @property
    def base_url(self) -> str:
        if self._base_url is None:
            self._base_url = os.getenv("CANVAS_BASE_URL", DEFAULT_BASE_URL).rstrip("/")
        return self._base_url

    @property
    def api_url(self) -> str:
        if self._api_url is None:
            self._api_url = f"{self.base_url}/api/v1"
        return self._api_url

    def get_headers(self) -> dict[str, str]:
        if self._headers is None:
            token = os.getenv("CANVAS_TOKEN")
            if not token:
                console.print(
                    "[bold red]Error:[/bold red] CANVAS_TOKEN not found in .env."
                )
                console.print(
                    "Run [bold cyan]studium config set-token <YOUR_TOKEN>[/bold cyan] to set it up."
                )
                raise typer.Exit(1)

            token = token.strip().replace(" ", "")
            if state["verbose"]:
                console.print(
                    f"[dim]Debug: Using token starting with {token[:4]}...[/dim]"
                )

            self._headers = {
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
                "Content-Type": "application/json",
                "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            }
        return self._headers

    def get(
        self, endpoint: str, params: dict[str, Any] | None = None, **kwargs
    ) -> requests.Response:
        url = f"{self.api_url}/{endpoint.lstrip('/')}"
        return requests.get(
            url, headers=get_headers(), params=params, **kwargs
        )

    def get_full_url(self, url: str, **kwargs) -> requests.Response:
        return requests.get(url, headers=get_headers(), **kwargs)

    def get_all(
        self, endpoint: str, params: dict[str, Any] | None = None, **kwargs
    ) -> tuple[list[dict[str, Any]], int]:
        """Fetch all paginated items from a Canvas list endpoint."""
        req_params = {"per_page": 100, **(params or {})}
        res = self.get(endpoint, params=req_params, **kwargs)
        if res.status_code != 200:
            return [], res.status_code

        items: list[dict[str, Any]] = list(res.json())
        while isinstance(getattr(res, "links", None), dict):
            next_url = res.links.get("next", {}).get("url")
            if not next_url:
                break
            res = self.get_full_url(next_url, **kwargs)
            if res.status_code != 200:
                break
            items.extend(res.json())
        return items, 200


class OutputFormat(StrEnum):
    TABLE = "table"
    JSON = "json"


# Global client instance
client = CanvasClient()


def get_headers() -> dict[str, str]:
    """Compatibility helper returning headers from client."""
    return client.get_headers()


def get_current_version():
    """Get the current version of the installed package."""
    try:
        return version("studium-cli")
    except PackageNotFoundError:
        return "0.0.0"


def get_latest_version():
    """Fetch the latest version number from PyPI."""
    url = "https://pypi.org/pypi/studium-cli/json"
    try:
        response = requests.get(url, timeout=2)
        if response.status_code == 200:
            return response.json()["info"]["version"]
    except Exception:
        return None
    return None


def _refresh_update_cache():
    """Fetch latest version from PyPI and cache it."""
    latest = get_latest_version()
    if not latest:
        return
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        UPDATE_CHECK_FILE.write_text(
            json.dumps({"checked_at": datetime.now().timestamp(), "latest": latest})
        )
    except OSError:
        pass


def _print_update_notice(current: str, latest: str):
    err_console.print(
        f"[bold yellow]Update available:[/bold yellow] [cyan]{current}[/cyan] -> [bold green]{latest}[/bold green] "
        "[dim](run [bold cyan]studium update[/bold cyan])[/dim]"
    )


def check_for_updates():
    """Schedule cached update notice on exit and refresh PyPI cache in detached process if stale."""
    now = datetime.now().timestamp()
    cached_latest: str | None = None
    is_stale = True

    try:
        if UPDATE_CHECK_FILE.exists():
            data = json.loads(UPDATE_CHECK_FILE.read_text())
            if isinstance(data, dict):
                cached_latest = data.get("latest")
                last_check = float(data.get("checked_at", 0))
                is_stale = (now - last_check) >= 86400
    except (ValueError, OSError, json.JSONDecodeError):
        is_stale = True

    if cached_latest and sys.stderr.isatty():
        current = get_current_version()
        if parse_version(cached_latest) > parse_version(current):
            atexit.register(_print_update_notice, current, cached_latest)

    if is_stale:
        try:
            subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    "from studium.cli import _refresh_update_cache; _refresh_update_cache()",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError:
            pass


config_app = typer.Typer(
    help="Manage configuration and authentication",
    context_settings={"help_option_names": ["-h", "--help"]},
)
app.add_typer(config_app, name="config")


def version_callback(value: bool):
    if value:
        current = get_current_version()
        console.print(f"studium-cli version: [bold cyan]{current}[/bold cyan]")
        raise typer.Exit()


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    version: bool = typer.Option(
        None,
        "--version",
        "-V",
        callback=version_callback,
        is_eager=True,
        help="Show the version and exit.",
    ),
    verbose: bool = typer.Option(
        False, "--verbose", "-v", help="Enable verbose output."
    ),
):
    """Studium CLI tool."""
    if verbose:
        state["verbose"] = True

    # Only check for updates when running main commands, not sub-apps or the update command itself
    if ctx.invoked_subcommand not in ["update", "config"]:
        check_for_updates()

    if ctx.invoked_subcommand is None:
        console.print(ctx.get_help())
        raise typer.Exit()


@config_app.command("set-token")
def set_token(token: str = typer.Argument(..., help="Your Canvas API token")):
    """Save the Canvas API token to the .env file."""
    set_key(ENV_PATH, "CANVAS_TOKEN", token)
    # Reset cached headers
    client._headers = None
    console.print("[bold green]Success![/bold green] Token saved to .env")


@config_app.command("set-url")
def set_url(
    url: str = typer.Argument(
        ..., help="Your Canvas base URL (e.g. https://canvas.instructure.com)"
    ),
):
    """Save the Canvas base URL to the .env file."""
    url = url.strip().rstrip("/")
    set_key(ENV_PATH, "CANVAS_BASE_URL", url)
    # Reset cached base URL
    client._base_url = None
    client._api_url = None
    console.print(
        f"[bold green]Success![/bold green] Base URL set to [cyan]{url}[/cyan]"
    )


@config_app.command("status")
def status():
    """Check if the token and URL are configured and valid."""
    try:
        client.get_headers()
        token = os.getenv("CANVAS_TOKEN", "")
        url = client.base_url
    except typer.Exit:
        return

    masked_token = f"{token[:4]}...{token[-4:]}" if len(token) > 8 else "****"
    console.print(f"[yellow]URL:[/yellow] {url}")
    console.print(
        f"[yellow]Token:[/yellow] Found (len: {len(token)}, {masked_token}), verifying..."
    )

    res = client.get("users/self")

    if res.status_code == 200:
        user_data = res.json()
        user_display = user_data.get("login_id") or f"ID: {user_data.get('id')}"
        console.print(
            f"[bold green]Verified:[/bold green] Connected as {user_data.get('name')} ({user_display})"
        )
    else:
        console.print(
            f"[bold red]Invalid Token:[/bold red] API returned {res.status_code}"
        )
        try:
            error_data = res.json()
            error_msg = error_data.get("errors", [{}])[0].get(
                "message", "No specific error message"
            )
            console.print(f"[red]Message from Canvas:[/red] {error_msg}")
        except Exception:
            pass
        if res.status_code == 401:
            console.print(
                "[dim]Tip: Make sure the token is copied exactly and hasn't expired.[/dim]"
            )


def fetch_all_assignments(limit: int = 5):
    """Fetch all upcoming assignments from Canvas API in parallel."""
    courses_res = client.get("courses", params={"enrollment_state": "active"})

    if courses_res.status_code != 200:
        console.print(
            f"[bold red]Error:[/bold red] Could not fetch courses (HTTP {courses_res.status_code})."
        )
        return None

    courses = courses_res.json()
    all_assignments = []

    def fetch_course_assignments(course):
        if "id" not in course:
            return []

        params = {"bucket": "upcoming", "per_page": limit}
        res = client.get(f"courses/{course['id']}/assignments", params=params)

        course_assigns = []
        if res.status_code == 200:
            for a in res.json():
                course_assigns.append(
                    {
                        "course_code": course.get("course_code", "Unknown Course"),
                        "course_name": course.get("name", "Unnamed Course"),
                        "name": a["name"],
                        "due_at": a.get("due_at"),
                        "html_url": a.get("html_url"),
                    }
                )
        return course_assigns

    with ThreadPoolExecutor(max_workers=10) as executor:
        results = list(executor.map(fetch_course_assignments, courses))

    for result in results:
        all_assignments.extend(result)

    return {"last_updated": datetime.now().isoformat(), "assignments": all_assignments}


def fetch_announcements(limit: int = 5):
    """Fetch recent announcements from all active courses."""
    courses_res = client.get("courses", params={"enrollment_state": "active"})
    if courses_res.status_code != 200:
        return []

    context_codes = [f"course_{c['id']}" for c in courses_res.json() if "id" in c]
    if not context_codes:
        return []

    params = {"context_codes[]": context_codes, "per_page": limit}
    res = client.get("announcements", params=params)

    if res.status_code == 200:
        return [
            {
                "id": a["id"],
                "title": a["title"],
                "course": a.get("context_code", "Unknown Course"),
                "posted_at": a.get("posted_at"),
                "url": a.get("html_url"),
            }
            for a in res.json()
        ]
    return []


def download_file(url: str, filename: str, destination_dir: Path):
    """Download a file with progress bar."""
    res = client.get_full_url(url, stream=True)
    res.raise_for_status()

    total_size = int(res.headers.get("content-length", 0))
    destination_dir.mkdir(parents=True, exist_ok=True)
    file_path = destination_dir / filename

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
        DownloadColumn(),
        TransferSpeedColumn(),
        TimeRemainingColumn(),
    ) as progress:
        task = progress.add_task(f"Downloading {filename}", total=total_size)
        with open(file_path, "wb") as f:
            for data in res.iter_content(chunk_size=1024):
                f.write(data)
                progress.update(task, advance=len(data))

    console.print(f"[bold green]Success![/bold green] Downloaded to {file_path}")


@app.command()
def download(
    file_id: int = typer.Argument(..., help="The ID of the file to download."),
    output: Path = typer.Option(Path.cwd(), "--output", "-o", help="Output directory."),
):
    """Download a specific file by its Canvas ID."""
    # Try fetching file info from Canvas API
    res = client.get(f"files/{file_id}")
    if res.status_code != 200:
        console.print(f"[bold red]Error:[/bold red] File {file_id} not found.")
        raise typer.Exit(1)

    file_info = res.json()
    download_url = file_info.get("url")
    filename = file_info.get("display_name")

    if not download_url:
        console.print(
            f"[bold red]Error:[/bold red] Could not get download URL for file {file_id}."
        )
        raise typer.Exit(1)

    download_file(download_url, filename, output)


def fetch_modules(course_id: int):
    """Fetch all modules for a given course."""
    items, status_code = client.get_all(
        f"courses/{course_id}/modules", params={"include[]": "items"}
    )
    return items if status_code == 200 else []


@app.command()
def modules(
    course_id: int = typer.Argument(..., help="The ID of the course."),
):
    """List all modules and their items for a course."""
    modules_data = fetch_modules(course_id)

    if not modules_data:
        console.print(f"[yellow]No modules found for course {course_id}.[/yellow]")
        return

    for module in modules_data:
        table = Table(title=f"Module: {module['name']}")
        table.add_column("Type", style="cyan")
        table.add_column("Item Name")
        table.add_column("ID", style="dim")

        items = module.get("items", [])
        for item in items:
            table.add_row(
                item["type"],
                item["title"],
                str(item.get("content_id") or item.get("id")),
            )

        console.print(table)
        console.print()


@app.command("list")
def list_courses(
    show_all: bool = typer.Option(
        False, "--all", "-a", help="Include completed and non-active courses."
    ),
):
    """List courses (active by default, or all with --all)."""
    params = {} if show_all else {"enrollment_state": "active"}
    course_list, status_code = client.get_all("courses", params=params)
    if status_code != 200:
        console.print(
            f"[bold red]Error:[/bold red] Could not fetch courses (HTTP {status_code})."
        )
        raise typer.Exit(1)

    table = Table(title="All Courses" if show_all else "Active Courses")
    table.add_column("ID", style="cyan")
    table.add_column("Course Code", style="magenta")
    table.add_column("Name")

    for course in course_list:
        if "course_code" in course:
            course_id = course["id"]
            name = course["name"]
            url = f"{client.base_url}/courses/{course_id}"
            # Rich supports OSC 8 terminal hyperlinks
            linked_name = f"[link={url}]{name}[/link]"
            table.add_row(str(course_id), course["course_code"], linked_name)

    console.print(table)


def get_relative_time(dt: datetime) -> str:
    """Return a human-readable relative time string."""
    now = datetime.now().astimezone()
    diff = dt.astimezone() - now
    seconds = diff.total_seconds()

    if seconds < 0:
        return "Passed"

    days = int(seconds // 86400)
    hours = int((seconds % 86400) // 3600)
    minutes = int((seconds % 3600) // 60)

    if days > 0:
        return f"{days}d {hours}h"
    if hours > 0:
        return f"{hours}h {minutes}m"
    return f"{minutes}m"


@app.command()
def announcements(
    limit: int = typer.Option(10, help="Number of announcements to show."),
):
    """List recent announcements across all courses."""
    data = fetch_announcements(limit)
    if not data:
        console.print("[yellow]No recent announcements found.[/yellow]")
        return

    table = Table(title="Recent Announcements")
    table.add_column("Posted", style="cyan")
    table.add_column("Course", style="magenta")
    table.add_column("Announcement")

    for a in data:
        posted_at = a.get("posted_at", "N/A")
        if posted_at != "N/A":
            dt = datetime.fromisoformat(posted_at.replace("Z", "+00:00"))
            posted_at = dt.astimezone().strftime("%Y-%m-%d %H:%M")

        linked_title = f"[link={a.get('url', '')}]{a.get('title', 'Untitled')}[/link]"
        table.add_row(posted_at, a.get("course", "Unknown"), linked_title)

    console.print(table)


def fetch_courses():
    """Fetch all active courses."""
    items, status_code = client.get_all("courses", params={"enrollment_state": "active"})
    if status_code == 200:
        return [c for c in items if "course_code" in c]
    return []


def fetch_assignments(course_id: int):
    """Fetch assignments for a course."""
    res = client.get(f"courses/{course_id}/assignments", params={"per_page": 50})
    if res.status_code == 200:
        return res.json()
    return []


def fetch_course_announcements(course_id: int):
    """Fetch announcements for a specific course."""
    res = client.get(
        "announcements",
        params={"context_codes[]": [f"course_{course_id}"], "per_page": 50},
    )
    if res.status_code == 200:
        return res.json()
    return []


def fetch_discussions(course_id: int):
    """Fetch discussions for a specific course."""
    res = client.get(f"courses/{course_id}/discussion_topics", params={"per_page": 50})
    if res.status_code == 200:
        return res.json()
    return []


def fetch_course_files(course_id: int):
    """Fetch files for a specific course."""
    items, status_code = client.get_all(f"courses/{course_id}/files")
    return items if status_code == 200 else []


@app.command()
def files(
    course_id: int = typer.Argument(..., help="The ID of the course."),
    search: str | None = typer.Option(
        None, "--search", "-s", help="Filter files by name (case-insensitive)."
    ),
):
    """List all files in a course's Files tab."""
    file_list = fetch_course_files(course_id)
    if search:
        q = search.lower()
        file_list = [
            f
            for f in file_list
            if q in (f.get("display_name") or f.get("filename") or "").lower()
        ]

    if not file_list:
        console.print(f"[yellow]No files found for course {course_id}.[/yellow]")
        return

    table = Table(title=f"Files for Course {course_id}")
    table.add_column("ID", style="cyan")
    table.add_column("Name")
    table.add_column("Size", justify="right", style="dim")

    for f in file_list:
        name = f.get("display_name") or f.get("filename") or "Unknown"
        size_bytes = f.get("size") or 0
        size_str = (
            f"{size_bytes / (1024 * 1024):.1f} MB"
            if size_bytes >= 1024 * 1024
            else f"{size_bytes / 1024:.0f} KB"
        )
        table.add_row(str(f["id"]), name, size_str)

    console.print(table)


def fetch_pages(course_id: int):
    """Fetch pages for a specific course."""
    res = client.get(f"courses/{course_id}/pages", params={"per_page": 50})
    if res.status_code == 200:
        return res.json()
    return []


def fetch_quizzes(course_id: int):
    """Fetch quizzes for a specific course."""
    res = client.get(f"courses/{course_id}/quizzes", params={"per_page": 50})
    if res.status_code == 200:
        return res.json()
    return []


def get_human_due_date(dt: datetime) -> str:
    """Return a very human-friendly due date string."""
    now = datetime.now().astimezone()
    diff = dt.astimezone() - now
    seconds = diff.total_seconds()

    if seconds < 0:
        return "Passed"

    days = diff.days
    if days == 0:
        return "Today"
    if days == 1:
        return "Tomorrow"
    if days < 7:
        return f"in {days} days"
    if days < 30:
        weeks = days // 7
        return f"in {weeks} week{'s' if weeks > 1 else ''}"

    return dt.astimezone().strftime("%b %d")


TYPE_ICONS = {
    "File": "󰈔",
    "Page": "󱔗",
    "Assignment": "󰃭",
    "Discussion": "󰭻",
    "Quiz": "󰗑",
    "ExternalUrl": "󰌷",
    "ExternalTool": "󰓼",
    "SubHeader": "󰓏",
}

# Custom style for a cleaner look
custom_style = Style(
    [
        ("qmark", "fg:#673ab7 bold"),  # Hidden by qmark=""
        ("question", "bold"),
        ("answer", "fg:#00bcd4 bold"),
        ("pointer", "fg:#ff9800 bold"),
        ("highlighted", "fg:#ff9800 bold"),
        ("selected", "fg:#00bcd4"),
        ("separator", "fg:#cc5454"),
        ("instruction", "fg:#888888 italic"),
        ("text", ""),
        ("disabled", "fg:#858585 italic"),
    ]
)


def get_nav_kb():
    """Custom keybindings for browse navigation."""
    kb = KeyBindings()

    @kb.add("q")
    @kb.add("escape")
    def _(event):
        event.app.exit(result=None)

    @kb.add("h")
    def _(event):
        # Map 'h' to the 'back' value used in our choices
        event.app.exit(result="back")

    @kb.add("l")
    def _(event):
        # Trigger enter to select the current item
        event.app.key_processor.feed(
            prompt_toolkit.key_binding.key_processor.KeyPress(Keys.Enter)
        )

    return kb


def select_with_nav(message, choices, instruction):
    """Helper to run questionary.select with custom navigation keybindings."""
    q = questionary.select(
        message,
        choices=choices,
        style=custom_style,
        qmark="",
        instruction=instruction,
    )
    # Merge custom keybindings with the default ones
    q.application.key_bindings = merge_key_bindings(
        [q.application.key_bindings, get_nav_kb()]
    )
    return q.ask()


@app.command("explore")
def explore():
    """Interactively explore courses, modules, files, and assignments."""
    courses_data = fetch_courses()
    if not courses_data:
        console.print("[yellow]No active courses found.[/yellow]")
        return

    nav_instruction = "(arrows/hjkl to navigate, q/esc to exit)"

    while True:
        console.clear()
        console.print("[bold cyan]󰗑 Studium Browser[/bold cyan]")
        console.print("[dim]Select a course to begin[/dim]\n")

        course_choices = [
            questionary.Choice(
                title=f" {c['course_code']} {c['name']}",
                value=c,
            )
            for c in courses_data
        ]
        course_choices.append(questionary.Choice(title=" 󰈆 [ Exit ]", value="exit"))

        selected_course = select_with_nav("Course:", course_choices, nav_instruction)

        # Handle q/esc (None) or explicit exit
        if selected_course in [None, "exit"]:
            break

        # 'h' at the top level should also exit
        if selected_course == "back":
            break

        course_id = selected_course["id"]
        course_code = selected_course["course_code"]

        while True:
            console.clear()
            console.print(f"[bold cyan]󰗑 {course_code}[/bold cyan] [dim]>[/dim]")
            console.print(f"[dim]{selected_course['name']}[/dim]\n")

            category = select_with_nav(
                "Navigate:",
                [
                    "󰏗 Modules",
                    "󰃭 Assignments",
                    "󰑫 Announcements",
                    "󰭻 Discussions",
                    "󰈔 Files",
                    "󱔗 Pages",
                    "󰗑 Quizzes",
                    "󰌷 Open in Browser",
                    "󰁮 Back",
                ],
                nav_instruction,
            )

            if category in [None, "󰁮 Back", "back"]:
                break

            if category == "󰌷 Open in Browser":
                webbrowser.open(f"{client.base_url}/courses/{course_id}")
                continue

            if category == "󰏗 Modules":
                modules_data = fetch_modules(course_id)
                if not modules_data:
                    console.print("[yellow]No modules found.[/yellow]")
                    continue

                while True:
                    module_choices = [
                        questionary.Choice(title=f" 󰏗 {m['name']}", value=m)
                        for m in modules_data
                    ]
                    module_choices.append(
                        questionary.Choice(title=" 󰁮 Back", value="back")
                    )

                    selected_module = select_with_nav(
                        "Module:", module_choices, nav_instruction
                    )

                    if selected_module in [None, "back"]:
                        break

                    while True:
                        module_items = selected_module.get("items", [])
                        file_items = [i for i in module_items if i.get("type") == "File"]
                        item_choices = []
                        if file_items:
                            item_choices.append(
                                questionary.Choice(
                                    title=f" 󰇚 Download all ({len(file_items)} files)",
                                    value="download_all",
                                )
                            )
                        for i in module_items:
                            icon = TYPE_ICONS.get(i["type"], "󰅙")
                            item_choices.append(
                                questionary.Choice(
                                    title=f" {icon} {i['title']}", value=i
                                )
                            )
                        item_choices.append(
                            questionary.Choice(title=" 󰁮 Back", value="back")
                        )

                        selected_item = select_with_nav(
                            "Item:", item_choices, nav_instruction
                        )

                        if selected_item in [None, "back"]:
                            break

                        if selected_item == "download_all":
                            for fi in file_items:
                                fid = fi.get("content_id") or fi.get("id")
                                res = client.get(f"files/{fid}")
                                if res.status_code == 200:
                                    f_info = res.json()
                                    download_file(
                                        f_info["url"],
                                        f_info["display_name"],
                                        Path.cwd(),
                                    )
                            continue

                        # Actions
                        if selected_item["type"] == "File":
                            action = select_with_nav(
                                "Action:",
                                [
                                    "󰇚 Download",
                                    "󰌷 Open in Browser",
                                    "󰁮 Back",
                                ],
                                nav_instruction,
                            )

                            if action in [None, "󰁮 Back", "back"]:
                                continue

                            if action == "󰇚 Download":
                                file_id = selected_item.get(
                                    "content_id"
                                ) or selected_item.get("id")
                                res = client.get(f"files/{file_id}")
                                if res.status_code == 200:
                                    f_info = res.json()
                                    download_file(
                                        f_info["url"],
                                        f_info["display_name"],
                                        Path.cwd(),
                                    )
                                else:
                                    console.print(
                                        "[red]Could not fetch file info for download.[/red]"
                                    )
                            elif action == "󰌷 Open in Browser":
                                webbrowser.open(selected_item["html_url"])
                        elif selected_item["type"] == "SubHeader":
                            continue
                        else:
                            webbrowser.open(selected_item["html_url"])

            if category == "󰃭 Assignments":
                assignments_data = fetch_assignments(course_id)
                if not assignments_data:
                    console.print("[yellow]No assignments found.[/yellow]")
                    continue

                while True:
                    assign_choices = []
                    for a in assignments_data:
                        due_str = ""
                        if a.get("due_at"):
                            due_date = datetime.fromisoformat(
                                a["due_at"].replace("Z", "+00:00")
                            )
                            due_str = f" ({get_human_due_date(due_date)})"
                        assign_choices.append(
                            questionary.Choice(
                                title=f" 󰃭 {a['name']}{due_str}", value=a
                            )
                        )
                    assign_choices.append(
                        questionary.Choice(title=" 󰁮 Back", value="back")
                    )

                    selected_assign = select_with_nav(
                        "Assignment:", assign_choices, nav_instruction
                    )

                    if selected_assign in [None, "back"]:
                        break

                    webbrowser.open(selected_assign["html_url"])

            if category == "󰑫 Announcements":
                announcements_data = fetch_course_announcements(course_id)
                if not announcements_data:
                    console.print("[yellow]No announcements found.[/yellow]")
                    continue

                while True:
                    announce_choices = []
                    for a in announcements_data:
                        posted_str = ""
                        if a.get("posted_at"):
                            try:
                                dt = datetime.fromisoformat(
                                    a["posted_at"].replace("Z", "+00:00")
                                )
                                posted_str = f" ({dt.astimezone().strftime('%b %d')})"
                            except Exception:
                                pass
                        announce_choices.append(
                            questionary.Choice(
                                title=f" 󰑫 {a['title']}{posted_str}", value=a
                            )
                        )
                    announce_choices.append(
                        questionary.Choice(title=" 󰁮 Back", value="back")
                    )

                    selected_announce = select_with_nav(
                        "Announcement:", announce_choices, nav_instruction
                    )

                    if selected_announce in [None, "back"]:
                        break

                    webbrowser.open(selected_announce.get("html_url") or f"{client.base_url}/courses/{course_id}/announcements")

            if category == "󰭻 Discussions":
                discussions_data = fetch_discussions(course_id)
                if not discussions_data:
                    console.print("[yellow]No discussions found.[/yellow]")
                    continue

                while True:
                    disc_choices = [
                        questionary.Choice(title=f" 󰭻 {d['title']}", value=d)
                        for d in discussions_data
                    ]
                    disc_choices.append(
                        questionary.Choice(title=" 󰁮 Back", value="back")
                    )

                    selected_disc = select_with_nav(
                        "Discussion:", disc_choices, nav_instruction
                    )

                    if selected_disc in [None, "back"]:
                        break

                    webbrowser.open(selected_disc.get("html_url") or f"{client.base_url}/courses/{course_id}/discussion_topics")

            if category == "󰈔 Files":
                files_data = fetch_course_files(course_id)
                if not files_data:
                    console.print("[yellow]No files found.[/yellow]")
                    continue

                while True:
                    file_choices = [
                        questionary.Choice(
                            title=f" 󰇚 Download all ({len(files_data)} files)",
                            value="download_all",
                        ),
                        *(
                            questionary.Choice(
                                title=f" 󰈔 {f.get('display_name', 'Untitled File')}",
                                value=f,
                            )
                            for f in files_data
                        ),
                        questionary.Choice(title=" 󰁮 Back", value="back"),
                    ]

                    selected_file = select_with_nav(
                        "File:", file_choices, nav_instruction
                    )

                    if selected_file in [None, "back"]:
                        break

                    if selected_file == "download_all":
                        for f in files_data:
                            download_file(
                                f["url"],
                                f.get("display_name", "downloaded_file"),
                                Path.cwd(),
                            )
                        continue

                    action = select_with_nav(
                        "Action:",
                        [
                            "󰇚 Download",
                            "󰌷 Open in Browser",
                            "󰁮 Back",
                        ],
                        nav_instruction,
                    )

                    if action in [None, "󰁮 Back", "back"]:
                        continue

                    if action == "󰇚 Download":
                        download_file(
                            selected_file["url"],
                            selected_file.get("display_name", "downloaded_file"),
                            Path.cwd(),
                        )
                    elif action == "󰌷 Open in Browser":
                        webbrowser.open(selected_file.get("html_url") or selected_file.get("url"))

            if category == "󱔗 Pages":
                pages_data = fetch_pages(course_id)
                if not pages_data:
                    console.print("[yellow]No pages found.[/yellow]")
                    continue

                while True:
                    page_choices = [
                        questionary.Choice(title=f" 󱔗 {p.get('title', 'Untitled')}", value=p)
                        for p in pages_data
                    ]
                    page_choices.append(
                        questionary.Choice(title=" 󰁮 Back", value="back")
                    )

                    selected_page = select_with_nav(
                        "Page:", page_choices, nav_instruction
                    )

                    if selected_page in [None, "back"]:
                        break

                    webbrowser.open(selected_page.get("html_url") or f"{client.base_url}/courses/{course_id}/pages/{selected_page.get('url', '')}")

            if category == "󰗑 Quizzes":
                quizzes_data = fetch_quizzes(course_id)
                if not quizzes_data:
                    console.print("[yellow]No quizzes found.[/yellow]")
                    continue

                while True:
                    quiz_choices = [
                        questionary.Choice(title=f" 󰗑 {q.get('title', 'Untitled Quiz')}", value=q)
                        for q in quizzes_data
                    ]
                    quiz_choices.append(
                        questionary.Choice(title=" 󰁮 Back", value="back")
                    )

                    selected_quiz = select_with_nav(
                        "Quiz:", quiz_choices, nav_instruction
                    )

                    if selected_quiz in [None, "back"]:
                        break

                    webbrowser.open(selected_quiz.get("html_url") or f"{client.base_url}/courses/{course_id}/quizzes/{selected_quiz.get('id', '')}")


@app.command("open")
def open_in_browser(
    id: str = typer.Argument(
        "latest", help="Course ID, Assignment ID, or 'latest' for closest deadline."
    ),
):
    """Open a course or assignment in the browser."""
    url = f"{client.base_url}"

    if id == "latest":
        if CACHE_FILE.exists():
            with open(CACHE_FILE) as f:
                data = json.load(f)

            assigns = data.get("assignments", [])
            if assigns:
                # Sort by due_at
                valid_assigns = [a for a in assigns if a.get("due_at")]
                if valid_assigns:
                    latest = min(
                        valid_assigns,
                        key=lambda x: datetime.fromisoformat(
                            x["due_at"].replace("Z", "+00:00")
                        ),
                    )
                    url = latest.get("html_url", url)
        else:
            console.print("[yellow]Cache not found. Run 'studium assignments --force' first.[/yellow]")
            return
    elif id.isdigit():
        # Heuristic: IDs > 100000 are likely courses or assignments
        # In Canvas, /courses/ID or /assignments/ID works if you have the full URL,
        # but here we just try to guess if it's a course.
        url = f"{client.base_url}/courses/{id}"

    console.print(f"Opening [link={url}]{url}[/link]...")
    webbrowser.open(url)


@app.command()
def assignments(
    limit: int = typer.Option(5, help="Number of assignments per course."),
    format: OutputFormat = typer.Option(OutputFormat.TABLE, help="Output format."),
    force: bool = typer.Option(False, "--force", "-f", help="Force refresh from API."),
    course: str = typer.Option(None, "--course", "-c", help="Filter by course code."),
):
    """List upcoming assignments."""
    # Use cache if available and not forced
    if not force and CACHE_FILE.exists():
        if state["verbose"]:
            console.print("[dim]Debug: Loading data from cache...[/dim]")
        with open(CACHE_FILE) as f:
            data = json.load(f)
    else:
        # Refresh cache
        if state["verbose"]:
            console.print("[dim]Debug: Fetching fresh data from API...[/dim]")
        data = fetch_all_assignments(limit)
        if not data:
            raise typer.Exit(1)
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        with open(CACHE_FILE, "w") as f:
            json.dump(data, f, indent=2)

    assignments_list = data.get("assignments", [])

    # Filter by course
    if course:
        course = course.lower()
        assignments_list = [
            a
            for a in assignments_list
            if course in a.get("course_code", "").lower()
            or course in a.get("course_name", "").lower()
        ]

    if format == OutputFormat.JSON:
        console.print_json(json.dumps(data))
    else:
        # Default: Table
        table = Table(
            title=f"Upcoming Assignments (Cached: {data.get('last_updated', 'Unknown')})"
        )
        table.add_column("Course", style="green")
        table.add_column("Assignment", style="yellow")
        table.add_column("Due Date")
        table.add_column("Due In", style="bold cyan")

        now = datetime.now()

        for a in assignments_list:
            due_at_str = a.get("due_at")
            due_display = "No Date"
            due_in = "N/A"
            style = ""

            if due_at_str:
                try:
                    # Canvas uses ISO format with Z (UTC)
                    due_date = datetime.fromisoformat(due_at_str.replace("Z", "+00:00"))
                    # Convert to local time for comparison
                    due_date_local = due_date.astimezone()
                    diff = due_date_local - now.astimezone()

                    due_display = due_date_local.strftime("%Y-%m-%d %H:%M")
                    due_in = get_relative_time(due_date_local)

                    if diff.total_seconds() < 0:
                        style = "dim red"
                        due_display += " (OVERDUE)"
                        due_in = "Passed"
                    elif diff.days < 1:
                        style = "bold red"
                    elif diff.days < 3:
                        style = "yellow"
                except Exception as e:
                    if state["verbose"]:
                        console.print(
                            f"[dim red]Debug: Error parsing date: {e}[/dim red]"
                        )
                    due_display = due_at_str

            table.add_row(
                a.get("course_code", "Unknown"),
                f"[link={a.get('html_url', '')}]{a.get('name', 'Untitled')}[/link]",
                due_display,
                due_in,
                style=style,
            )
        console.print(table)


@app.command()
def update(
    force: bool = typer.Option(
        False, "--force", "-f", "--reinstall", "-r", help="Force reinstall even if already up to date"
    ),
):
    """Update the CLI to the latest version from PyPI."""
    console.print("Checking for updates...")
    current = get_current_version()
    latest = get_latest_version()

    if not force:
        if latest is None:
            console.print(
                "[bold yellow]Warning:[/bold yellow] Could not check for updates. Make sure you have an internet connection."
            )
            return

        if parse_version(current) >= parse_version(latest):
            console.print(
                f"[bold green]You are already on the latest version ({current}).[/bold green]"
            )
            console.print("Use [cyan]--force[/cyan] to force a reinstallation.")
            return

    if force:
        console.print("[bold yellow]Forcing reinstall...[/bold yellow]")

    console.print(f"Current version: [bold cyan]{current}[/bold cyan]")
    if latest:
        console.print(f"Latest version: [bold green]{latest}[/bold green]")

    target_version = latest if latest else "latest"
    console.print("Updating...")
    console.print(f"Updating to [bold green]{target_version}[/bold green]...")

    try:
        pkg = f"studium-cli=={latest}" if latest else "studium-cli"
        cmd = ["uv", "tool", "install", "--refresh-package", "studium-cli", "--upgrade"]
        if force:
            cmd.append("--reinstall")
        cmd.append(pkg)

        console.print(f"Running: [bold cyan]{' '.join(cmd)}[/bold cyan]")

        # We use check=True to raise an exception if the command fails
        subprocess.run(cmd, check=True)

        console.print("[bold green]Success![/bold green] Studium has been updated.")
    except subprocess.CalledProcessError as e:
        console.print(
            f"[bold red]Error:[/bold red] Update failed with exit code {e.returncode}."
        )
        console.print(
            "Try running the command manually: [cyan]uv tool install studium-cli[/cyan]"
        )
    except FileNotFoundError:
        console.print(
            "[bold red]Error:[/bold red] 'uv' command not found. Please install uv first."
        )


if __name__ == "__main__":
    app()
