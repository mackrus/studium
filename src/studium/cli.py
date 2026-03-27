import json
import os
import re
import subprocess
import webbrowser
from datetime import datetime
from enum import StrEnum
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

import requests
import typer
from dotenv import load_dotenv, set_key
from notifypy import Notify
from rich.console import Console
from rich.table import Table

# Initialize Typer and Rich for pretty terminal output
app = typer.Typer(
    help="CLI tool for Uppsala University Canvas (Studium)",
    context_settings={"help_option_names": ["-h", "--help"]},
)


def get_current_version():
    """Get the current version of the installed package."""
    try:
        return version("studium")
    except PackageNotFoundError:
        return "0.0.0"


def get_latest_version():
    """Fetch the latest version number from the repository on GitHub."""
    url = "https://raw.githubusercontent.com/mackrus/studium/main/pyproject.toml"
    try:
        response = requests.get(url, timeout=5)
        response.raise_for_status()
        content = response.text
        match = re.search(r'version = "(\d+\.\d+\.\d+)"', content)
        if match:
            return match.group(1)
    except Exception:
        return None
    return None


config_app = typer.Typer(
    help="Manage configuration and authentication",
    context_settings={"help_option_names": ["-h", "--help"]},
)
app.add_typer(config_app, name="config")
console = Console()

# Global state
state = {"verbose": False}


@app.callback()
def main(
    verbose: bool = typer.Option(
        False, "--verbose", "-v", help="Enable verbose output."
    ),
):
    """Studium CLI tool."""
    if verbose:
        state["verbose"] = True


# Configuration setup
CONFIG_DIR = Path.home() / ".config" / "studium"
ENV_PATH = CONFIG_DIR / ".env"
if not CONFIG_DIR.exists():
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
load_dotenv(ENV_PATH)

# Cache setup
CACHE_DIR = Path.home() / ".cache" / "studium"
CACHE_FILE = CACHE_DIR / "assignments.json"

# Using the official instructure domain for Uppsala University (Studium)
BASE_URL = "https://uppsala.instructure.com/api/v1"
BASE_WEB_URL = "https://uppsala.instructure.com"


class OutputFormat(StrEnum):
    TABLE = "table"
    SKETCHYBAR = "sketchybar"
    JSON = "json"


def get_headers():
    load_dotenv(ENV_PATH, override=True)
    token = os.getenv("CANVAS_TOKEN")
    if not token:
        console.print("[bold red]Error:[/bold red] CANVAS_TOKEN not found in .env.")
        console.print(
            "Run [bold cyan]studium config set-token <YOUR_TOKEN>[/bold cyan] to set it up."
        )
        raise typer.Exit(1)

    # Clean the token (remove spaces, newlines, etc.)
    token = token.strip().replace(" ", "")

    if state["verbose"]:
        console.print(f"[dim]Debug: Using token starting with {token[:4]}...[/dim]")

    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "Content-Type": "application/json",
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    }


@config_app.command("set-token")
def set_token(token: str = typer.Argument(..., help="Your Canvas API token")):
    """Save the Canvas API token to the .env file."""
    set_key(ENV_PATH, "CANVAS_TOKEN", token)
    console.print("[bold green]Success![/bold green] Token saved to .env")


@config_app.command("status")
def status():
    """Check if the token is configured and valid."""
    # Reloading handled by get_headers
    try:
        headers = get_headers()
        token = os.getenv("CANVAS_TOKEN")
    except typer.Exit:
        return

    # Debug info (safe: only shows length and ends)
    masked_token = f"{token[:4]}...{token[-4:]}" if len(token) > 8 else "****"
    console.print(
        f"[yellow]Status:[/yellow] Token found (len: {len(token)}, {masked_token}), verifying..."
    )

    res = requests.get(f"{BASE_URL}/users/self", headers=headers)

    if res.status_code == 200:
        user_data = res.json()
        console.print(
            f"[bold green]Verified:[/bold green] Connected as {user_data.get('name')} ({user_data.get('login_id')})"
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
    """Fetch all upcoming assignments from Canvas API."""
    headers = get_headers()
    courses_res = requests.get(
        f"{BASE_URL}/courses?enrollment_state=active", headers=headers
    )

    if courses_res.status_code != 200:
        console.print(
            f"[bold red]Error:[/bold red] Could not fetch courses (HTTP {courses_res.status_code})."
        )
        return None

    courses = courses_res.json()
    all_assignments = []

    for course in courses:
        if "id" not in course:
            continue

        params = {"bucket": "upcoming", "per_page": limit}
        a_res = requests.get(
            f"{BASE_URL}/courses/{course['id']}/assignments",
            headers=headers,
            params=params,
        )

        if a_res.status_code == 200:
            for a in a_res.json():
                all_assignments.append(
                    {
                        "course_code": course.get("course_code", "Unknown Course"),
                        "course_name": course.get("name", "Unnamed Course"),
                        "name": a["name"],
                        "due_at": a.get("due_at"),
                        "html_url": a.get("html_url"),
                    }
                )

    return {"last_updated": datetime.now().isoformat(), "assignments": all_assignments}


def notify(title: str, message: str):
    """Send a cross-platform desktop notification."""
    try:
        notification = Notify()
        notification.title = title
        notification.message = message
        notification.application_name = "Studium"
        notification.send()
    except Exception as e:
        if state["verbose"]:
            console.print(f"[dim red]Debug: Notification error: {e}[/dim red]")


def fetch_announcements(limit: int = 5):
    """Fetch recent announcements from all active courses."""
    headers = get_headers()
    # Announcements are technically 'discussion_topics' with is_announcement=True
    # but the /announcements endpoint is easier
    courses_res = requests.get(
        f"{BASE_URL}/courses?enrollment_state=active", headers=headers
    )
    if courses_res.status_code != 200:
        return []

    context_codes = [f"course_{c['id']}" for c in courses_res.json() if "id" in c]
    if not context_codes:
        return []

    params = {"context_codes[]": context_codes, "per_page": limit}
    res = requests.get(f"{BASE_URL}/announcements", headers=headers, params=params)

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


@app.command()
def sync(limit: int = typer.Option(5, help="Number of items per course.")):
    """Fetch data, update cache, and notify of new items."""
    # Load old data for comparison
    old_data = {}
    if CACHE_FILE.exists():
        try:
            with open(CACHE_FILE) as f:
                old_data = json.load(f)
        except Exception:
            pass

    # Fetch new data
    new_assignments_data = fetch_all_assignments(limit)
    new_announcements = fetch_announcements(limit)

    if not new_assignments_data:
        raise typer.Exit(1)

    full_data = {
        "last_updated": datetime.now().isoformat(),
        "assignments": new_assignments_data["assignments"],
        "announcements": new_announcements,
    }

    # Compare and notify
    old_assign_ids = {a.get("html_url") for a in old_data.get("assignments", [])}
    for a in full_data["assignments"]:
        if a.get("html_url") not in old_assign_ids:
            notify("New Assignment", f"[{a['course_code']}] {a['name']}")

    old_announce_ids = {a.get("id") for a in old_data.get("announcements", [])}
    for a in full_data["announcements"]:
        if a.get("id") not in old_announce_ids:
            notify("New Announcement", f"{a['title']}")

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    with open(CACHE_FILE, "w") as f:
        json.dump(full_data, f, indent=2)

    console.print(
        "[bold green]Success![/bold green] Sync complete. Notification check finished."
    )
    # Trigger sketchybar update (macOS only)
    if os.uname().sysname == "Darwin":
        os.system("which sketchybar > /dev/null && sketchybar --trigger studium_update")


@app.command()
def courses():
    """List all active courses."""
    res = requests.get(
        f"{BASE_URL}/courses?enrollment_state=active", headers=get_headers()
    )
    if res.status_code != 200:
        console.print(
            f"[bold red]Error:[/bold red] Could not fetch courses (HTTP {res.status_code})."
        )
        raise typer.Exit(1)

    table = Table(title="Active Courses")
    table.add_column("ID", style="cyan")
    table.add_column("Course Code", style="magenta")
    table.add_column("Name")

    for course in res.json():
        if "course_code" in course:
            course_id = course["id"]
            name = course["name"]
            url = f"{BASE_WEB_URL}/courses/{course_id}"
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


@app.command()
def browser(
    id: str = typer.Argument(
        "latest", help="Course ID, Assignment ID, or 'latest' for closest deadline."
    ),
):
    """Open a course or assignment in the browser."""
    url = f"{BASE_WEB_URL}"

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
            console.print("[yellow]Cache not found. Run 'studium sync' first.[/yellow]")
            return
    elif id.isdigit():
        # Heuristic: IDs > 100000 are likely courses or assignments
        # In Canvas, /courses/ID or /assignments/ID works if you have the full URL,
        # but here we just try to guess if it's a course.
        url = f"{BASE_WEB_URL}/courses/{id}"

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
    elif format == OutputFormat.SKETCHYBAR:
        count = len(assignments_list)
        # Use an icon + count format for Sketchybar
        icon = "󰑫"
        if count == 0:
            console.print(f"{icon} 0")
        else:
            console.print(f"{icon} {count}")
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
    reinstall: bool = typer.Option(
        False, "--reinstall", "-r", help="Force reinstall even if already up to date"
    ),
):
    """Update the CLI to the latest version."""
    console.print("Checking for updates...")
    current = get_current_version()
    latest = get_latest_version()

    if not reinstall:
        if latest is None:
            console.print(
                "[bold yellow]Warning:[/bold yellow] Could not check for updates. Make sure you have an internet connection."
            )
            return

        if current == latest:
            console.print(
                f"[bold green]You are already on the latest version ({current}).[/bold green]"
            )
            console.print("Use [cyan]--reinstall[/cyan] to force a reinstallation.")
            return

    if reinstall:
        console.print("[bold yellow]Forcing reinstall...[/bold yellow]")
    else:
        console.print(f"Current version: [bold cyan]{current}[/bold cyan]")
        console.print(f"Latest version: [bold green]{latest}[/bold green]")
        console.print("Updating...")

    try:
        # Run uv tool install to update from the git repository
        # This is the standard way to update a tool installed via uv
        cmd = ["uv", "tool", "install", "git+https://github.com/mackrus/studium.git"]
        console.print(f"Running: [bold cyan]{' '.join(cmd)}[/bold cyan]")

        # We use check=True to raise an exception if the command fails
        subprocess.run(cmd, check=True)

        console.print("[bold green]Success![/bold green] Studium has been updated.")
    except subprocess.CalledProcessError as e:
        console.print(
            f"[bold red]Error:[/bold red] Update failed with exit code {e.returncode}."
        )
        console.print(
            "Try running the command manually: [cyan]uv tool install git+https://github.com/mackrus/studium.git[/cyan]"
        )
    except FileNotFoundError:
        console.print(
            "[bold red]Error:[/bold red] 'uv' command not found. Please install uv first."
        )


if __name__ == "__main__":
    app()
