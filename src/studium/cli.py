import os
import requests
import typer
import json
from datetime import datetime
from pathlib import Path
from enum import Enum
from dotenv import load_dotenv, set_key
from rich.console import Console
from rich.table import Table

# Initialize Typer and Rich for pretty terminal output
app = typer.Typer(help="CLI tool for Uppsala University Canvas (Studium)")
config_app = typer.Typer(help="Manage configuration and authentication")
app.add_typer(config_app, name="config")
console = Console()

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


class OutputFormat(str, Enum):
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
                        "course_code": course.get("course_code", "N/A"),
                        "course_name": course.get("name", "N/A"),
                        "name": a["name"],
                        "due_at": a.get("due_at"),
                        "html_url": a.get("html_url"),
                    }
                )

    return {"last_updated": datetime.now().isoformat(), "assignments": all_assignments}


def notify(title: str, message: str):
    """Send a macOS desktop notification."""
    os.system(
        f'osascript -e "display notification \\"{message}\\" with title \\"{title}\\""'
    )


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
                "course": a.get("context_code", "N/A"),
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
            with open(CACHE_FILE, "r") as f:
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
    # Trigger sketchybar update
    os.system("sketchybar --trigger studium_update")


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
            table.add_row(str(course["id"]), course["course_code"], course["name"])

    console.print(table)


@app.command()
def assignments(
    limit: int = typer.Option(5, help="Number of assignments per course."),
    format: OutputFormat = typer.Option(OutputFormat.TABLE, help="Output format."),
    force: bool = typer.Option(False, "--force", "-f", help="Force refresh from API."),
):
    """List upcoming assignments."""
    # Use cache if available and not forced
    if not force and CACHE_FILE.exists():
        with open(CACHE_FILE, "r") as f:
            data = json.load(f)
    else:
        # Refresh cache
        data = fetch_all_assignments(limit)
        if not data:
            raise typer.Exit(1)
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        with open(CACHE_FILE, "w") as f:
            json.dump(data, f, indent=2)

    assignments_list = data.get("assignments", [])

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
        table.add_column("Due Date", style="red")

        for a in assignments_list:
            table.add_row(
                a.get("course_code", "N/A"),
                a.get("name", "N/A"),
                a.get("due_at", "No Date"),
            )
        console.print(table)


if __name__ == "__main__":
    app()
