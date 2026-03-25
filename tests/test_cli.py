from datetime import datetime, timedelta

import pytest
from typer.testing import CliRunner

from studium.cli import app

runner = CliRunner()


@pytest.fixture
def mock_headers(mocker):
    return mocker.patch(
        "studium.cli.get_headers", return_value={"Authorization": "Bearer fake"}
    )


def test_courses_error_no_token(mocker):
    mocker.patch("studium.cli.get_headers", side_effect=SystemExit(1))
    result = runner.invoke(app, ["courses"])
    assert result.exit_code != 0


def test_courses_success(mock_headers, mocker):
    mock_get = mocker.patch("requests.get")
    mock_get.return_value.status_code = 200
    mock_get.return_value.json.return_value = [
        {"id": 1, "course_code": "TEST101", "name": "Intro to Testing"}
    ]

    result = runner.invoke(app, ["courses"])
    assert result.exit_code == 0
    assert "TEST101" in result.stdout
    assert "Intro to Testing" in result.stdout


def test_assignments_success_fresh(mock_headers, mocker, tmp_path):
    # Mock assignments fetch
    mocker.patch("studium.cli.CACHE_FILE", tmp_path / "assignments.json")

    mock_get = mocker.patch("requests.get")
    mock_get.return_value.status_code = 200
    # First call for courses, second for assignments
    mock_get.side_effect = [
        mocker.Mock(
            status_code=200,
            json=lambda: [{"id": 1, "course_code": "TEST101", "name": "Course"}],
        ),
        mocker.Mock(
            status_code=200,
            json=lambda: [
                {
                    "name": "Assign 1",
                    "due_at": (datetime.now() + timedelta(days=2)).isoformat() + "Z",
                }
            ],
        ),
    ]

    result = runner.invoke(app, ["assignments", "--force"])
    assert result.exit_code == 0
    assert "Assign 1" in result.stdout
    assert "TEST101" in result.stdout


def test_assignments_overdue(mock_headers, mocker, tmp_path):
    mocker.patch("studium.cli.CACHE_FILE", tmp_path / "assignments.json")

    past_date = (datetime.now() - timedelta(days=1)).isoformat() + "Z"

    mock_get = mocker.patch("requests.get")
    mock_get.side_effect = [
        mocker.Mock(
            status_code=200, json=lambda: [{"id": 1, "course_code": "TEST101"}]
        ),
        mocker.Mock(
            status_code=200, json=lambda: [{"name": "Late Task", "due_at": past_date}]
        ),
    ]

    result = runner.invoke(app, ["assignments", "--force"])
    assert result.exit_code == 0
    assert "OVERDUE" in result.stdout


def test_sync_notification(mock_headers, mocker, tmp_path):
    cache_file = tmp_path / "assignments.json"
    mocker.patch("studium.cli.CACHE_FILE", cache_file)
    mock_notify = mocker.patch("studium.cli.notify")

    # Mock API to return one assignment
    mock_get = mocker.patch("requests.get")
    mock_get.return_value.status_code = 200
    mock_get.return_value.json.return_value = []  # Simplified for this test

    # Mock fetch_all_assignments and fetch_announcements directly for speed
    mocker.patch(
        "studium.cli.fetch_all_assignments",
        return_value={
            "assignments": [{"html_url": "url1", "course_code": "C1", "name": "A1"}]
        },
    )
    mocker.patch("studium.cli.fetch_announcements", return_value=[])

    # First sync (new assignment found)
    runner.invoke(app, ["sync"])
    assert mock_notify.call_count == 1

    # Second sync (no new assignments)
    mock_notify.reset_mock()
    runner.invoke(app, ["sync"])
    assert mock_notify.call_count == 0
