from mcp.server.fastmcp import FastMCP
from pydantic import Field
from mcp.server.fastmcp.prompts import base

mcp = FastMCP("DocumentMCP", log_level="ERROR")


docs = {
    "deposition.md": "This deposition covers the testimony of Angela Smith, P.E.",
    "report.pdf": "The report details the state of a 20m condenser tower.",
    "financials.docx": "These financials outline the project's budget and expenditures.",
    "outlook.pdf": "This document presents the projected future performance of the system.",
    "plan.md": "The plan outlines the steps for the project's implementation.",
    "spec.txt": "These specifications define the technical requirements for the equipment.",
}

@mcp.tool(
    name="read_doc_contents",
    description="Read the contents of a document and return it as a string."
)
def read_document(
    doc_id: str = Field(description="Id of the document to read")
):
    if doc_id not in docs:
        raise ValueError(f"Doc with id {doc_id} not found")
    
    return docs[doc_id]

@mcp.tool(
    name="edit_document",
    description="Edit a document by replacing a string in the documents content with a new string."
)
def edit_document(
    doc_id: str = Field(description="Id of the document that will be edited"),
    old_str: str = Field(description="The text to replace. Must match exactly, including whitespace."),
    new_str: str = Field(description="The new text to insert in place of the old text.")
):
    if doc_id not in docs:
        raise ValueError(f"Doc with id {doc_id} not found")
    
    docs[doc_id] = docs[doc_id].replace(old_str, new_str)


@mcp.resource(
    "docs://documents",
    mime_type="application/json"
)
def list_docs() -> list[str]:
    return list(docs.keys())


@mcp.resource(
    "docs://documents/{doc_id}",
    mime_type="text/plain"
)
def fetch_doc(doc_id: str) -> str:
    if doc_id not in docs:
        raise ValueError(f"Doc with id {doc_id} not found")
    return docs[doc_id]


@mcp.prompt(
    name="format",
    description="Rewrites the contents of the document in Markdown format."
)
def format_document(
    doc_id: str = Field(description="Id of the document to format")
) -> list[base.Message]:
    prompt = f"""
Your goal is to reformat a document to be written with markdown syntax.

The id of the document you need to reformat is:
<document_id>
{doc_id}
</document_id>

Add in headers, bullet points, tables, etc as necessary. Feel free to add in structure.
Use the 'edit_document' tool to edit the document. After the document has been edited, respond with the final version of the doc. Don't explain your changes.
"""

    return [base.UserMessage(prompt)]


# =============================================================================
# Redmine sprint assistant (T4)
# =============================================================================
# Tools, resources and a prompt that let Claude read and update Redmine issues.
# Configuration comes from the .env file next to this script:
#   REDMINE_URL, REDMINE_API_KEY (required)
#   REDMINE_DEFAULT_PROJECT, REDMINE_VERIFY_SSL (optional)

import os
import re
from datetime import date, timedelta
from pathlib import Path

import httpx
from dotenv import load_dotenv

# Load .env from this file's folder, so it works whatever directory Claude Code
# launches the server from. Values already set in the environment win.
load_dotenv(Path(__file__).parent / ".env")

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _redmine_config() -> tuple[str, str, bool]:
    url = os.getenv("REDMINE_URL", "").strip().rstrip("/")
    key = os.getenv("REDMINE_API_KEY", "").strip()
    if not url or not key:
        raise ValueError(
            "Redmine is not configured. Set REDMINE_URL and REDMINE_API_KEY in .env"
        )
    verify = os.getenv("REDMINE_VERIFY_SSL", "true").strip().lower() not in (
        "false", "0", "no", "off",
    )
    return url, key, verify


def _redmine(method: str, path: str, params: dict | None = None, json: dict | None = None) -> dict:
    """Call the Redmine REST API and return the decoded JSON body ({} when empty).
    Every failure becomes a ValueError with a readable message; the API key is
    never included in it."""
    url, key, verify = _redmine_config()
    try:
        response = httpx.request(
            method,
            f"{url}{path}",
            params=params,
            json=json,
            headers={"X-Redmine-API-Key": key},
            timeout=20,
            verify=verify,
        )
    except httpx.TimeoutException:
        raise ValueError(f"Redmine at {url} did not answer within 20 seconds")
    except httpx.HTTPError:
        raise ValueError(f"Could not reach Redmine at {url}")

    status = response.status_code
    if status == 401:
        raise ValueError("Redmine rejected the API key (401). Check REDMINE_API_KEY in .env")
    if status == 403:
        raise ValueError(f"Your Redmine user has no permission for {method} {path} (403)")
    if status == 404:
        raise ValueError(f"Not found in Redmine: {path} (404)")
    if status == 422:
        try:
            errors = response.json().get("errors", [])
        except ValueError:
            errors = []
        detail = "; ".join(map(str, errors)) or response.text[:200]
        raise ValueError(f"Redmine refused the request: {detail}")
    if status >= 400:
        raise ValueError(f"Redmine error {status}: {response.text[:200]}")

    if not response.content.strip():
        return {}
    try:
        return response.json()
    except ValueError:
        raise ValueError(f"Redmine returned a response that is not JSON for {path}")


def _name(ref: dict | None) -> str | None:
    return ref.get("name") if isinstance(ref, dict) else None


def _short_issue(issue: dict) -> dict:
    return {
        "id": issue.get("id"),
        "subject": issue.get("subject"),
        "project": _name(issue.get("project")),
        "tracker": _name(issue.get("tracker")),
        "status": _name(issue.get("status")),
        "priority": _name(issue.get("priority")),
        "assigned_to": _name(issue.get("assigned_to")),
        "done_ratio": issue.get("done_ratio"),
        "due_date": issue.get("due_date"),
        "updated_on": issue.get("updated_on"),
        "parent_id": (issue.get("parent") or {}).get("id"),
    }


def _check_date(value: str, field: str) -> str:
    value = value.strip()
    try:
        if not _DATE_RE.match(value):
            raise ValueError
        date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{field} must be a date in YYYY-MM-DD format, got '{value}'")
    return value


def _check_issue_id(issue_id: int) -> int:
    if isinstance(issue_id, bool) or not isinstance(issue_id, int) or issue_id < 1:
        raise ValueError(f"issue_id must be a positive whole number, got {issue_id!r}")
    return issue_id


def _resolve_project(project: str | None) -> str | None:
    project = (project or os.getenv("REDMINE_DEFAULT_PROJECT", "")).strip()
    return project or None


def _tracker_id(name: str, project_id: int | str) -> int:
    """Map a tracker name to its id, among the trackers enabled for the project."""
    trackers = _redmine(
        "GET", f"/projects/{project_id}.json", params={"include": "trackers"}
    )["project"].get("trackers", [])
    wanted = " ".join(name.split()).lower()
    match = next((t for t in trackers if t["name"].lower() == wanted), None)
    if not match:
        valid = ", ".join(t["name"] for t in trackers) or "none"
        raise ValueError(
            f"Unknown tracker '{name.strip()}'. Valid trackers for this project: {valid}"
        )
    return match["id"]


@mcp.tool(
    name="list_my_issues",
    description="List Redmine issues assigned to me, most recently updated first.",
)
def list_my_issues(
    status: str = Field(
        default="open", description='Which issues: "open", "closed" or "*" (all)'
    ),
    updated_since: str | None = Field(
        default=None,
        description="Only issues updated on or after this date (YYYY-MM-DD)",
    ),
    project: str | None = Field(
        default=None,
        description="Project identifier. Defaults to REDMINE_DEFAULT_PROJECT, or all projects",
    ),
    limit: int = Field(default=25, description="Maximum number of issues, 1-100"),
):
    status = (status or "").strip().lower()
    if status not in ("open", "closed", "*"):
        raise ValueError(f'status must be "open", "closed" or "*", got "{status}"')
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
        raise ValueError(f"limit must be a whole number from 1 to 100, got {limit!r}")

    params = {
        "assigned_to_id": "me",
        "status_id": status,
        "sort": "updated_on:desc",
        "limit": limit,
    }
    if updated_since:
        params["updated_on"] = ">=" + _check_date(updated_since, "updated_since")
    project = _resolve_project(project)
    if project:
        params["project_id"] = project

    data = _redmine("GET", "/issues.json", params=params)
    return {
        "total_count": data.get("total_count", 0),
        "issues": [_short_issue(i) for i in data.get("issues", [])],
    }


@mcp.tool(
    name="create_issue",
    description="Create a Redmine issue, assigned to me by default.",
)
def create_issue(
    subject: str = Field(description="Issue title. Must not be empty"),
    description: str = Field(default="", description="Issue description (optional)"),
    project: str | None = Field(
        default=None,
        description="Project identifier. Defaults to REDMINE_DEFAULT_PROJECT",
    ),
    assign_to_me: bool = Field(
        default=True, description="Assign the new issue to the current Redmine user"
    ),
    tracker: str | None = Field(
        default=None,
        description="Tracker name, e.g. 'Story', 'Task' or 'Bug'. "
        "Uses the project's default tracker if empty.",
    ),
    parent_issue_id: int | None = Field(
        default=None,
        description="Id of the Story this Task belongs to, e.g. 1234. "
        "Leave empty to create the issue on its own.",
    ),
):
    subject = (subject or "").strip()
    if not subject:
        raise ValueError("subject must not be empty")

    # A Task under a Story: check everything before creating anything.
    if parent_issue_id is not None:
        if isinstance(parent_issue_id, bool) or parent_issue_id < 1:
            raise ValueError(
                f"parent_issue_id must be a positive whole number, got {parent_issue_id!r}"
            )
        if " ".join((tracker or "").split()).lower() != "task":
            raise ValueError(
                "Only a Task can be added under a Story. "
                "Remove parent_issue_id or use tracker='Task'."
            )
        try:
            parent = _redmine("GET", f"/issues/{parent_issue_id}.json")["issue"]
        except ValueError as e:
            if "(404)" in str(e):
                raise ValueError(f"Parent issue #{parent_issue_id} not found.") from None
            raise
        parent_tracker = _name(parent.get("tracker")) or "unknown tracker"
        if parent_tracker.lower() != "story":
            raise ValueError(
                f"Issue #{parent_issue_id} is a {parent_tracker}, not a Story. "
                "Tasks can only be added under a Story."
            )
        if not (project and project.strip()):
            # Put the Task in the same project as its Story.
            project = str(parent["project"]["id"])

    project = _resolve_project(project)
    if not project:
        raise ValueError(
            "No project given. Pass project, or set REDMINE_DEFAULT_PROJECT in .env"
        )

    project_id = _redmine("GET", f"/projects/{project}.json")["project"]["id"]
    issue = {"project_id": project_id, "subject": subject, "description": description}
    if assign_to_me:
        issue["assigned_to_id"] = _redmine("GET", "/users/current.json")["user"]["id"]
    if tracker and tracker.strip():
        issue["tracker_id"] = _tracker_id(tracker, project_id)
    if parent_issue_id is not None:
        issue["parent_issue_id"] = parent_issue_id

    created = _redmine("POST", "/issues.json", json={"issue": issue})
    return _short_issue(created["issue"])


@mcp.tool(
    name="update_issue",
    description="Change a Redmine issue's status or % done, and/or add a comment.",
)
def update_issue(
    issue_id: int = Field(description="Redmine issue number, e.g. 1234"),
    status: str | None = Field(
        default=None, description='New status by name, e.g. "In Progress"'
    ),
    done_ratio: int | None = Field(
        default=None, description="Percent done, 0-100 in steps of 10"
    ),
    comment: str | None = Field(default=None, description="Comment to add to the issue"),
    parent_issue_id: int | None = Field(
        default=None, description="Id of the Story to move this Task or Bug under."
    ),
    remove_parent: bool = Field(
        default=False, description="Set true to take this issue out of its current Story."
    ),
):
    _check_issue_id(issue_id)
    changes = {}
    if parent_issue_id is not None and remove_parent:
        raise ValueError("Use either parent_issue_id or remove_parent, not both.")

    if status is not None and status.strip():
        statuses = _redmine("GET", "/issue_statuses.json").get("issue_statuses", [])
        match = next(
            (s for s in statuses if s["name"].lower() == status.strip().lower()), None
        )
        if not match:
            valid = ", ".join(s["name"] for s in statuses)
            raise ValueError(f'Unknown status "{status}". Valid statuses: {valid}')
        changes["status_id"] = match["id"]

    if done_ratio is not None:
        if (
            isinstance(done_ratio, bool)
            or not isinstance(done_ratio, int)
            or not 0 <= done_ratio <= 100
            or done_ratio % 10
        ):
            raise ValueError(
                f"done_ratio must be 0-100 in steps of 10 (0, 10, ... 100), got {done_ratio!r}"
            )
        changes["done_ratio"] = done_ratio

    if comment is not None and comment.strip():
        changes["notes"] = comment.strip()

    # Moving the issue under a Story, or out of one. Checked before the PUT.
    parent_asked = parent_issue_id is not None or remove_parent
    moved = None  # (old parent id, new parent id) when the parent changes
    if parent_asked:
        current = _redmine("GET", f"/issues/{issue_id}.json")["issue"]
        old_parent = (current.get("parent") or {}).get("id")

        if parent_issue_id is not None:
            if isinstance(parent_issue_id, bool) or parent_issue_id < 1:
                raise ValueError(
                    f"parent_issue_id must be a positive whole number, got {parent_issue_id!r}"
                )
            if parent_issue_id == issue_id:
                raise ValueError("An issue can't be its own parent.")
            tracker = _name(current.get("tracker")) or "unknown tracker"
            if tracker.lower() not in ("task", "bug"):
                raise ValueError(
                    f"Only a Task or Bug can be moved under a Story. "
                    f"Issue #{issue_id} is a {tracker}."
                )
            try:
                target = _redmine("GET", f"/issues/{parent_issue_id}.json")["issue"]
            except ValueError as e:
                if "(404)" in str(e):
                    raise ValueError(f"Story #{parent_issue_id} not found.") from None
                raise
            target_tracker = _name(target.get("tracker")) or "unknown tracker"
            if target_tracker.lower() != "story":
                raise ValueError(
                    f"Issue #{parent_issue_id} is a {target_tracker}, not a Story."
                )
            if old_parent != parent_issue_id:  # already under it: nothing to change
                changes["parent_issue_id"] = parent_issue_id
                moved = (old_parent, parent_issue_id)
        else:
            if old_parent is None:
                raise ValueError(f"Issue #{issue_id} is not under any Story.")
            changes["parent_issue_id"] = ""  # an empty value makes Redmine clear it
            moved = (old_parent, None)

    if not changes:
        if parent_asked:
            # Only asked to move it under the Story it's already in.
            return _short_issue(current)
        raise ValueError(
            "Nothing to update: give a status, done_ratio, comment, "
            "parent_issue_id or remove_parent"
        )

    _redmine("PUT", f"/issues/{issue_id}.json", json={"issue": changes})
    result = _short_issue(_redmine("GET", f"/issues/{issue_id}.json")["issue"])
    if moved:
        result["moved_from"], result["moved_to"] = moved
    return result


def _activity_id(name: str | None, issue_id: int) -> int | None:
    """Map an activity name to its id, among the activities enabled in the issue's
    project. With no name, return None (Redmine then uses its default activity),
    or raise a clear error listing the choices when Redmine has no default."""
    name = " ".join((name or "").split())
    if not name:
        defaults = _redmine("GET", "/enumerations/time_entry_activities.json").get(
            "time_entry_activities", []
        )
        if any(a.get("is_default") for a in defaults):
            return None
    project_id = _redmine("GET", f"/issues/{issue_id}.json")["issue"]["project"]["id"]
    activities = _redmine(
        "GET", f"/projects/{project_id}.json", params={"include": "time_entry_activities"}
    )["project"].get("time_entry_activities", [])
    valid = ", ".join(a["name"] for a in activities) or "none"
    if not name:
        raise ValueError(f"activity is required. Valid activities: {valid}")
    match = next((a for a in activities if a["name"].lower() == name.lower()), None)
    if not match:
        raise ValueError(f"Unknown activity '{name}'. Valid activities: {valid}")
    return match["id"]


@mcp.tool(
    name="log_time",
    description="Log time spent on a Redmine issue.",
)
def log_time(
    issue_id: int = Field(description="Redmine issue number, e.g. 1234"),
    hours: float = Field(description="Hours spent, more than 0 and at most 24"),
    comment: str = Field(default="", description="What the time was spent on (optional)"),
    spent_on: str | None = Field(
        default=None, description="Date the work was done (YYYY-MM-DD). Defaults to today"
    ),
    activity: str | None = Field(
        default=None,
        description="Activity name, e.g. 'Task Analysis', 'R&D' or 'Task Review'. "
        "Required unless Redmine has a default activity.",
    ),
):
    _check_issue_id(issue_id)
    if isinstance(hours, bool) or not isinstance(hours, (int, float)) or not 0 < hours <= 24:
        raise ValueError(f"hours must be more than 0 and at most 24, got {hours!r}")
    spent_on = _check_date(spent_on, "spent_on") if spent_on else date.today().isoformat()

    time_entry = {
        "issue_id": issue_id,
        "hours": hours,
        "comments": comment,
        "spent_on": spent_on,
    }
    activity_id = _activity_id(activity, issue_id)
    if activity_id is not None:
        time_entry["activity_id"] = activity_id

    entry = _redmine("POST", "/time_entries.json", json={"time_entry": time_entry})[
        "time_entry"
    ]
    return {
        "id": entry.get("id"),
        "issue_id": issue_id,
        "hours": entry.get("hours"),
        "spent_on": entry.get("spent_on"),
        "activity": _name(entry.get("activity")),
        "comment": entry.get("comments"),
    }


@mcp.resource("redmine://projects", mime_type="application/json")
def redmine_projects() -> list[dict]:
    projects, offset = [], 0
    while True:
        data = _redmine("GET", "/projects.json", params={"limit": 100, "offset": offset})
        page = data.get("projects", [])
        projects += [
            {"id": p.get("id"), "identifier": p.get("identifier"), "name": p.get("name")}
            for p in page
        ]
        offset += len(page)
        if not page or offset >= data.get("total_count", 0):
            return projects


@mcp.resource("redmine://trackers", mime_type="application/json")
def redmine_trackers() -> list[dict]:
    trackers = _redmine("GET", "/trackers.json").get("trackers", [])
    return [{"id": t.get("id"), "name": t.get("name")} for t in trackers]


@mcp.resource("redmine://issues/{issue_id}", mime_type="application/json")
def redmine_issue(issue_id: str) -> dict:
    if not issue_id.isdigit() or int(issue_id) < 1:
        raise ValueError(f"Issue id must be a positive number, got '{issue_id}'")
    issue = _redmine(
        "GET", f"/issues/{issue_id}.json", params={"include": "journals,children"}
    )["issue"]
    comments = [
        {
            "author": _name(j.get("user")),
            "created_on": j.get("created_on"),
            "notes": j["notes"],
        }
        for j in issue.get("journals", [])
        if (j.get("notes") or "").strip()
    ]
    return {
        **_short_issue(issue),
        "description": issue.get("description") or "",
        "last_comments": comments[-5:],
        "subtasks": _subtasks(issue.get("children", [])),
    }


def _subtasks(children: list[dict]) -> list[dict]:
    """include=children gives id, tracker and subject only, so look up the statuses
    of all subtasks in one extra request (only when there are subtasks)."""
    if not children:
        return []
    ids = [str(c["id"]) for c in children]
    found = _redmine(
        "GET",
        "/issues.json",
        params={"issue_id": ",".join(ids), "status_id": "*", "limit": 100},
    ).get("issues", [])
    status_by_id = {i["id"]: _name(i.get("status")) for i in found}
    return [
        {
            "id": c.get("id"),
            "subject": c.get("subject"),
            "tracker": _name(c.get("tracker")),
            "status": status_by_id.get(c.get("id")),
        }
        for c in children
    ]


@mcp.prompt(
    name="daily_standup",
    description="Write my daily stand-up update from my Redmine issues.",
)
def daily_standup(
    since: str | None = Field(
        default=None,
        description="Start of the 'Yesterday' period (YYYY-MM-DD). Defaults to yesterday",
    ),
) -> list[base.Message]:
    since = (
        _check_date(since, "since")
        if since
        else (date.today() - timedelta(days=1)).isoformat()
    )
    prompt = f"""
Write my daily stand-up update from my Redmine issues.

Steps:
1. Call list_my_issues with status="*" and updated_since="{since}" to see what I worked on since {since}.
2. Call list_my_issues with status="open" to see what is still on my plate.
3. If an issue is unclear, read the resource redmine://issues/<id> for its description and latest comments.

Reply in exactly this format and nothing else:

**Yesterday**
- #<id> <subject>: what changed

**Today**
- #<id> <subject>: what I'll do next

**Blockers**
- #<id> <subject>: what is blocking it
(or write "None" if nothing is blocked)

Rules:
- At most 5 bullets per section.
- Write every issue as "#<id> <subject>".
- Only use work that is in Redmine. Never invent issues, progress or blockers.
"""
    return [base.UserMessage(prompt)]


if __name__ == "__main__":
    mcp.run(transport="stdio")
