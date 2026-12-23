"""Allowlisted private dashboard inputs. No filesystem access or live integrations."""

from datetime import date
import hashlib

ROUTES = {"eligible_for_rehearsal", "closed", "duplicate", "manual_review", "market_mismatch", "guard_hold", "not_ai"}


def workspace_data(candidate: str, refs: set[str], workspace: dict | None, saved: dict | None) -> dict:
    scope = hashlib.sha256(("dashboard-v1:" + candidate).encode()).hexdigest()
    if workspace is None:
        workspace = {"candidate": candidate}
    if (
        not isinstance(workspace, dict)
        or workspace.get("candidate") != candidate
        or set(workspace) - {"candidate", "tasks", "documents"}
    ):
        raise ValueError("Invalid workspace or candidate mismatch")
    if saved is not None and (
        not isinstance(saved, dict) or set(saved) != {"scope", "tasks"} or saved["scope"] != scope
    ):
        raise ValueError("Task snapshot belongs to a different workspace")
    tasks = (saved if saved is not None else workspace).get("tasks", [])
    docs = workspace.get("documents", [])
    if not isinstance(tasks, list) or not isinstance(docs, list):
        raise ValueError("Expected tasks and documents arrays")
    for task in tasks:
        if not isinstance(task, dict) or set(task) != {"title", "due", "ref", "done"} or type(task["done"]) is not bool:
            raise ValueError("Invalid task")
        if (
            not all(isinstance(task[k], str) for k in ("title", "due", "ref"))
            or not task["title"].strip()
            or len(task["title"]) > 180
        ):
            raise ValueError("Invalid task fields")
        if task["due"]:
            date.fromisoformat(task["due"])
        if task["ref"] and task["ref"] not in refs:
            raise ValueError("Unknown task application")
    for doc in docs:
        if (
            not isinstance(doc, dict)
            or set(doc) != {"title", "kind", "ref", "text"}
            or not all(isinstance(v, str) for v in doc.values())
        ):
            raise ValueError("Invalid document")
        if (
            doc["ref"] not in refs
            or doc["kind"] not in ("resume", "cover_letter")
            or not doc["title"]
            or not doc["text"]
        ):
            raise ValueError("Invalid document reference or type")
    return dict(scope=scope, tasks=tasks, documents=docs)


def coverage_data(report: dict | None) -> list[dict]:
    if report is None:
        return []
    if not isinstance(report, dict) or not isinstance(report.get("source_coverage"), dict):
        raise ValueError("Expected AUTOJOB source_coverage")
    sources = []
    for source, counts in report["source_coverage"].items():
        if not isinstance(source, str) or not source.strip() or not isinstance(counts, dict) or set(counts) - ROUTES:
            raise ValueError("Invalid source coverage")
        if not all(type(n) is int and n >= 0 for n in counts.values()):
            raise ValueError("Invalid route counts")
        sources.append(dict(name=source, counts=counts, total=sum(counts.values())))
    return sources
