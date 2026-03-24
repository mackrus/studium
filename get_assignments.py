import os
import requests
from datetime import datetime
from dotenv import load_dotenv

# Load environment variables
load_dotenv()
TOKEN = os.getenv("CANVAS_TOKEN")
BASE_URL = "https://uppsala.instructure.com/api/v1"

headers = {"Authorization": f"Bearer {TOKEN}"}


def get_active_assignments():
    # 1. Get all enrolled courses
    courses_res = requests.get(
        f"{BASE_URL}/courses?enrollment_state=active", headers=headers
    )
    if courses_res.status_code != 200:
        print(f"Error: {courses_res.status_code}. Check your token.")
        return

    courses = courses_res.json()
    now = datetime.utcnow().isoformat() + "Z"

    print(f"{'COURSE':<30} | {'ASSIGNMENT':<40} | {'DUE DATE'}")
    print("-" * 85)

    for course in courses:
        # Some objects in the list might not be valid courses
        course_id = course.get("id")
        course_name = course.get("course_code", "Unknown")

        if not course_id:
            continue

        # 2. Get assignments for each course
        assign_url = f"{BASE_URL}/courses/{course_id}/assignments"
        # Filtering for upcoming assignments
        params = {"bucket": "upcoming", "order_by": "due_at"}

        assign_res = requests.get(assign_url, headers=headers, params=params)

        if assign_res.status_code == 200:
            assignments = assign_res.json()
            for a in assignments:
                due_at = a.get("due_at", "No date")
                print(f"{course_name[:30]:<30} | {a['name'][:40]:<40} | {due_at}")


if __name__ == "__main__":
    get_active_assignments()
