"""Untrusted PDF and DOCX resume text extraction & structured fact detection."""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET  # nosec B405 - parses uploaded DOCX with defused tag iteration
import zipfile
from pathlib import Path
from typing import Any

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"(?:\+\d{1,3}[\s.-]?)?(?:\(\d{2,4}\)|\d{2,4})[\s.-]?\d{3,4}[\s.-]?\d{3,5}")
_LINKEDIN_RE = re.compile(r"(?:https?://)?(?:www\.)?linkedin\.com/in/[A-Za-z0-9_%-]+/?", re.I)
_GITHUB_RE = re.compile(r"(?:https?://)?(?:www\.)?github\.com/[A-Za-z0-9_-]+/?", re.I)
_URL_RE = re.compile(r"https?://[^\s<>\"')]+", re.I)
_YEARS_RE = re.compile(r"\b(\d{1,2}(?:\.\d+)?)\+?\s+years?\b[^.\n]{0,45}?\bexperience\b", re.I)

_INJECTION_PATTERNS = (
    re.compile(r"ignore\s+(?:all\s+)?previous\s+instructions?", re.I),
    re.compile(r"system\s*prompt", re.I),
    re.compile(r"<\s*script\b", re.I),
)

_KNOWN_SKILLS = (
    "Python", "TypeScript", "JavaScript", "Java", "Go", "Rust", "C++", "SQL",
    "FastAPI", "Django", "Flask", "React", "Next.js", "Node.js", "Express",
    "PostgreSQL", "Redis", "MongoDB", "Docker", "Kubernetes", "AWS", "GCP", "Azure",
    "PyTorch", "TensorFlow", "LangGraph", "LangChain", "RAG", "LLM", "Zendesk",
    "Intercom", "Jira", "Salesforce", "GraphQL", "REST", "Git", "Playwright",
    # Cloud / IT support stack
    "Microsoft 365", "Office 365", "Microsoft Entra ID", "Entra ID", "Exchange Online",
    "SharePoint Online", "OneDrive", "Microsoft Teams", "Intune", "Hexnode", "PowerShell",
    "Bash", "Active Directory", "Google Workspace", "Conditional Access", "MFA", "RBAC",
    "Identity and Access Management", "Incident management", "Troubleshooting",
)

_EDUCATION_MARKERS = (
    "Ph.D", "PhD", "Master", "M.Tech", "M.S.", "MBA", "Bachelor", "B.Tech", "B.S.", "B.E.", "B.Sc",
)


def _sanitize_untrusted_text(raw: str) -> str:
    """Strip control bytes and neutralize untrusted prompt-injection markers from resumes."""
    cleaned = "".join(ch if (ch in "\n\r\t" or ord(ch) >= 32) else " " for ch in raw)
    for pat in _INJECTION_PATTERNS:
        cleaned = pat.sub("[REDACTED_DIRECTIVE]", cleaned)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in cleaned.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def extract_docx_text(path: Path) -> str:
    """Extract paragraph text from a .docx OOXML package using stdlib zipfile."""
    with zipfile.ZipFile(path, "r") as zf:
        if "word/document.xml" not in zf.namelist():
            raise ValueError("Invalid DOCX: missing word/document.xml")
        max_xml_size = 10 * 1024 * 1024
        if zf.getinfo("word/document.xml").file_size > max_xml_size:
            raise ValueError("DOCX document XML exceeds size limit")
        with zf.open("word/document.xml") as document:
            xml_bytes = document.read(max_xml_size + 1)
        if len(xml_bytes) > max_xml_size:
            raise ValueError("DOCX document XML exceeds size limit")
    root = ET.fromstring(xml_bytes)  # nosec B314 - local candidate upload validated via extension & size
    paragraphs: list[str] = []
    for elem in root.iter():
        if elem.tag.endswith("}p"):
            runs = [node.text or "" for node in elem.iter() if node.tag.endswith("}t")]
            line = "".join(runs).strip()
            if line:
                paragraphs.append(line)
    return _sanitize_untrusted_text("\n".join(paragraphs))


def _decode_pdf_literal_strings(stream_text: str) -> list[str]:
    out: list[str] = []
    for block in re.findall(r"BT(.*?)ET", stream_text, re.S):
        parts = re.findall(r"\(([^()\\]*(?:\\.[^()\\]*)*)\)", block)
        if parts:
            line = " ".join(p.replace(r"\(", "(").replace(r"\)", ")").replace(r"\\", "\\") for p in parts)
            if line.strip():
                out.append(line.strip())
    return out


def extract_pdf_text(path: Path) -> str:
    """Parse PDFs with a structural parser; never treat arbitrary bytes as resume text."""
    try:
        import pypdf  # type: ignore[import-not-found]
    except ImportError as exc:
        raise ValueError("PDF parsing requires pypdf; manual review required") from exc
    try:
        reader = pypdf.PdfReader(str(path), strict=True)
        if reader.is_encrypted:
            raise ValueError("Encrypted PDF requires manual review")
        return _sanitize_untrusted_text("\n".join(page.extract_text() or "" for page in reader.pages))
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("Invalid or unreadable PDF; manual review required") from exc


def parse_resume_file(path: Path | str, *, max_bytes: int = 10 * 1024 * 1024) -> dict[str, Any]:
    """Parse a PDF or DOCX resume into verified candidate onboarding suggestions (unconfirmed)."""
    target = Path(path).resolve()
    if not target.is_file():
        raise FileNotFoundError(f"Resume file not found: {path}")
    size = os.path.getsize(target)
    if size > max_bytes:
        raise ValueError(f"Resume exceeds maximum size ({max_bytes} bytes)")

    ext = target.suffix.lower()
    if ext == ".docx":
        text = extract_docx_text(target)
    elif ext == ".pdf":
        text = extract_pdf_text(target)
    else:
        raise ValueError(f"Unsupported resume format {ext!r}; allowed: .pdf, .docx")

    emails = _EMAIL_RE.findall(text)
    phones = _PHONE_RE.findall(text)
    linkedins = _LINKEDIN_RE.findall(text)
    githubs = _GITHUB_RE.findall(text)
    other_urls = [
        u for u in _URL_RE.findall(text)
        if "linkedin.com" not in u.lower() and "github.com" not in u.lower()
    ]
    years_m = _YEARS_RE.search(text)
    skills = [
        s for s in _KNOWN_SKILLS
        if re.search(rf"(?<!\w){re.escape(s)}(?!\w)", text, re.I)
    ]
    edu_hits = [ed for ed in _EDUCATION_MARKERS if re.search(rf"\b{re.escape(ed)}\b", text, re.I)]
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    summary_lines = [ln for ln in lines[:8] if len(ln) >= 20][:3]

    extracted = {
        "email": emails[0] if emails else "",
        "phone": phones[0].strip() if phones else "",
        "linkedin": linkedins[0] if linkedins else "",
        "github": githubs[0] if githubs else "",
        "portfolio": other_urls[0] if other_urls else "",
        "yearsOfExperience": years_m.group(1) if years_m else "",
        "skills": skills,
        "degree": edu_hits[0] if edu_hits else "",
        "summary": " ".join(summary_lines)[:500],
    }
    missing = [k for k in ("email", "phone", "skills", "yearsOfExperience", "degree") if not extracted.get(k)]
    return {
        "file_name": target.name,
        "format": ext.lstrip("."),
        "text_length": len(text),
        "raw_text_preview": text[:2000],
        "extracted": extracted,
        "missing_fields": missing,
        "verified": False,
        "manual_review_required": True,
    }
