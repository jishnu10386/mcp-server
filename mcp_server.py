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
):
    subject = (subject or "").strip()
    if not subject:
        raise ValueError("subject must not be empty")
    project = _resolve_project(project)
    if not project:
        raise ValueError(
            "No project given. Pass project, or set REDMINE_DEFAULT_PROJECT in .env"
        )

    project_id = _redmine("GET", f"/projects/{project}.json")["project"]["id"]
    issue = {"project_id": project_id, "subject": subject, "description": description}
    if assign_to_me:
        issue["assigned_to_id"] = _redmine("GET", "/users/current.json")["user"]["id"]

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
):
    _check_issue_id(issue_id)
    changes = {}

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

    if not changes:
        raise ValueError("Nothing to update: give a status, done_ratio or comment")

    _redmine("PUT", f"/issues/{issue_id}.json", json={"issue": changes})
    return _short_issue(_redmine("GET", f"/issues/{issue_id}.json")["issue"])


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
):
    _check_issue_id(issue_id)
    if isinstance(hours, bool) or not isinstance(hours, (int, float)) or not 0 < hours <= 24:
        raise ValueError(f"hours must be more than 0 and at most 24, got {hours!r}")
    spent_on = _check_date(spent_on, "spent_on") if spent_on else date.today().isoformat()

    entry = _redmine(
        "POST",
        "/time_entries.json",
        json={
            "time_entry": {
                "issue_id": issue_id,
                "hours": hours,
                "comments": comment,
                "spent_on": spent_on,
            }
        },
    )["time_entry"]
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


@mcp.resource("redmine://issues/{issue_id}", mime_type="application/json")
def redmine_issue(issue_id: str) -> dict:
    if not issue_id.isdigit() or int(issue_id) < 1:
        raise ValueError(f"Issue id must be a positive number, got '{issue_id}'")
    issue = _redmine(
        "GET", f"/issues/{issue_id}.json", params={"include": "journals"}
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
    }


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
