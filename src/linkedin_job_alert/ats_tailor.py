"""ATS-compliant resume analyzer, keyword matcher, and tailoring engine."""

from __future__ import annotations

import os
import re
import zipfile
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree

from .models import AtsAuditResult, AtsConfig, AtsTailorResult, JobListing

# Curated technical and professional buzzwords recognized across SWE/Data/ML/Product JDs.
_KNOWN_BUZZWORDS: tuple[str, ...] = (
    # Languages
    "Python", "TypeScript", "JavaScript", "Java", "Go", "Golang", "C++", "C#", "Rust",
    "SQL", "Scala", "Kotlin", "Swift", "Ruby", "PHP", "Bash", "HTML", "CSS", "R",
    # Web & Frameworks
    "React", "Redux", "Next.js", "Vue", "Angular", "Node.js", "Express", "FastAPI",
    "Django", "Flask", "Spring Boot", "GraphQL", "REST APIs", "RESTful APIs", "gRPC",
    "WebSockets", "Microservices", "Tailwind CSS",
    # Data, ML & AI
    "Machine Learning", "Deep Learning", "Natural Language Processing", "NLP",
    "Computer Vision", "Large Language Models", "LLM", "RAG", "Generative AI",
    "PyTorch", "TensorFlow", "scikit-learn", "pandas", "NumPy", "Spark", "Apache Spark",
    "Kafka", "Airflow", "dbt", "Snowflake", "ETL", "Data Pipelines", "Data Engineering",
    "Feature Engineering", "Model Evaluation", "Fine-Tuning", "Vector Databases",
    # Databases & Storage
    "PostgreSQL", "MySQL", "SQLite", "MongoDB", "Redis", "Elasticsearch", "Cassandra",
    "DynamoDB", "BigQuery", "Redshift",
    # Cloud & DevOps
    "AWS", "GCP", "Google Cloud", "Azure", "Docker", "Kubernetes", "Terraform",
    "CI/CD", "GitHub Actions", "Jenkins", "Linux", "Git", "Gradle", "Maven",
    "Observability", "Prometheus", "Grafana", "Cloud Infrastructure", "Serverless",
    # CS & Engineering Practices
    "Data Structures", "Algorithms", "Object-Oriented Design", "Distributed Systems",
    "System Design", "Scalability", "High Availability", "Fault Tolerance", "Low Latency",
    "Unit Testing", "Integration Testing", "Test-Driven Development", "TDD", "pytest",
    "Jest", "Playwright", "Agile", "Scrum", "Code Review", "Security", "OAuth", "JWT",
    "Cross-Functional Collaboration", "Technical Documentation", "Debugging", "Root Cause Analysis",
)

# Canonical synonym groups: if resume has any alias and JD uses target, normalize/include target.
_SYNONYM_MAP: dict[str, tuple[str, ...]] = {
    "PostgreSQL": ("postgres", "postgresql"),
    "JavaScript": ("js", "javascript"),
    "TypeScript": ("ts", "typescript"),
    "Kubernetes": ("k8s", "kubernetes"),
    "Machine Learning": ("ml", "machine learning"),
    "Natural Language Processing": ("nlp", "natural language processing"),
    "Large Language Models": ("llm", "llms", "large language model", "large language models"),
    "CI/CD": ("ci/cd", "ci cd", "continuous integration", "continuous deployment"),
    "REST APIs": ("rest", "rest api", "rest apis", "restful", "restful api", "restful apis"),
    "Object-Oriented Design": ("oop", "ood", "object-oriented", "object oriented design"),
    "Test-Driven Development": ("tdd", "test-driven development"),
    "Google Cloud": ("gcp", "google cloud", "google cloud platform"),
    "Node.js": ("node", "nodejs", "node.js"),
    "Next.js": ("nextjs", "next.js"),
    "scikit-learn": ("sklearn", "scikit-learn"),
    "Golang": ("go", "golang"),
    "Unit Testing": ("unit test", "unit tests", "unit testing"),
    "Data Structures": ("data structures", "dsa"),
    "Algorithms": ("algorithms", "dsa"),
}

_STANDARD_HEADINGS = {
    "summary", "professional summary", "objective", "profile",
    "skills", "technical skills", "core competencies",
    "experience", "work experience", "professional experience",
    "projects", "relevant projects", "education", "certifications",
}

_ACRONYM_RE = re.compile(r"\b[A-Z][A-Z0-9/+.-]{1,12}\b")
_STOP_ACRONYMS = {
    "US", "USA", "CA", "NY", "WA", "TX", "MA", "UK", "EU", "EEO", "OK",
    "PDF", "URL", "JD", "HR", "FAQ", "ID", "AM", "PM", "OR", "AND", "THE", "FOR",
    "WITH", "YOU", "OUR", "ARE", "NOT", "ALL", "ANY", "NEW", "JOB", "JOBS",
}


def read_resume_text(path: str | Path) -> str:
    """Read resume text from .md, .txt, or .docx files."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"Base resume not found: {p}")

    suffix = p.suffix.lower()
    if suffix in {".md", ".txt", ".markdown"}:
        return p.read_text(encoding="utf-8")

    if suffix == ".docx":
        try:
            import docx  # type: ignore

            doc = docx.Document(str(p))
            lines = [para.text.strip() for para in doc.paragraphs if para.text.strip()]
            return "\n".join(lines)
        except ImportError:
            with zipfile.ZipFile(p) as zf:
                xml_bytes = zf.read("word/document.xml")
            root = ElementTree.fromstring(xml_bytes)
            paragraphs: list[str] = []
            for p_elem in root.iter():
                if p_elem.tag.endswith("}p"):
                    texts = [t.text for t in p_elem.iter() if t.tag.endswith("}t") and t.text]
                    line = "".join(texts).strip()
                    if line:
                        paragraphs.append(line)
            return "\n".join(paragraphs)

    raise ValueError(f"Unsupported resume format `{suffix}`. Use .md, .txt, or .docx.")


def _term_pattern(term: str) -> re.Pattern[str]:
    escaped = re.escape(term)
    prefix = r"\b" if re.match(r"^\w", term) else ""
    suffix = r"\b" if re.search(r"\w$", term) else ""
    return re.compile(f"{prefix}{escaped}{suffix}", re.I)


def contains_term(text: str, term: str) -> bool:
    """Check whether a keyword or phrase appears as a standalone token/phrase."""
    return _term_pattern(term).search(text) is not None


def extract_jd_keywords(jd_text: str, *, max_keywords: int = 25) -> list[str]:
    """Extract and rank ATS-relevant buzzwords and skills from a job description."""
    if not jd_text.strip():
        return []

    scores: Counter[str] = Counter()
    req_section = ""
    req_match = re.search(
        r"(?:required|requirements|qualifications|technologies|what we require|skills)(.+)",
        jd_text,
        re.I | re.S,
    )
    if req_match:
        req_section = req_match.group(1)[:2500]

    for kw in _KNOWN_BUZZWORDS:
        matches = _term_pattern(kw).findall(jd_text)
        if matches:
            weight = len(matches) * 2
            if req_section and _term_pattern(kw).search(req_section):
                weight += 3
            scores[kw] += weight

    # Also capture uppercase technical acronyms not already covered (e.g. CUDA, FPGA, SOC2).
    known_lower = {k.lower() for k in scores}
    for acro in _ACRONYM_RE.findall(jd_text):
        clean = acro.strip(".,;:/")
        if len(clean) < 2 or clean in _STOP_ACRONYMS or clean.lower() in known_lower:
            continue
        if any(c.isalpha() for c in clean):
            scores[clean] += 1

    ranked = [kw for kw, _ in scores.most_common(max_keywords)]
    return ranked


def compute_keyword_match(resume_text: str, jd_keywords: list[str]) -> tuple[float, list[str], list[str]]:
    """Compute percentage match plus matched and missing keyword lists."""
    if not jd_keywords:
        return 100.0, [], []
    matched = [kw for kw in jd_keywords if contains_term(resume_text, kw)]
    missing = [kw for kw in jd_keywords if kw not in matched]
    score = round((len(matched) / len(jd_keywords)) * 100.0, 1)
    return score, matched, missing


def audit_ats_compliance(resume_markdown: str, jd_keywords: list[str] | None = None) -> AtsAuditResult:
    """Verify the resume adheres to strict ATS formatting and content standards."""
    issues: list[str] = []
    warnings: list[str] = []

    lines = resume_markdown.splitlines()
    # 1. No Markdown or HTML tables (multi-column parsers scramble table cells).
    table_lines = [ln for ln in lines if re.match(r"^\s*\|.+\|\s*$", ln)]
    if table_lines or re.search(r"<table\b", resume_markdown, re.I):
        issues.append("Contains table markup; ATS parsers prefer single-column plain sections.")

    # 2. No embedded images or HTML graphics.
    if re.search(r"!\[.*?\]\(.*?\)", resume_markdown) or re.search(r"<img\b", resume_markdown, re.I):
        issues.append("Contains embedded images; ATS systems cannot parse text inside images.")

    # 3. Standard headings check.
    headings = [
        m.group(1).strip().lower()
        for ln in lines
        if (m := re.match(r"^#{1,3}\s+(.+)$", ln))
    ]
    found_std = {h for h in headings if any(std in h for std in _STANDARD_HEADINGS)}
    for required_section in ("skills", "experience", "education"):
        if not any(required_section in h for h in found_std):
            warnings.append(f"Missing standard ATS section heading for `{required_section.title()}`.")

    # 4. Contact info check (email).
    if not re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", resume_markdown):
        warnings.append("No email address detected in header.")

    # 5. Word count and keyword stuffing check.
    words = re.findall(r"\b\w+\b", resume_markdown)
    if len(words) < 120:
        warnings.append(f"Resume is very short ({len(words)} words); consider adding quantified impact.")
    elif len(words) > 1100:
        warnings.append(f"Resume is long ({len(words)} words); aim for concise 1-page (~450-850 words) for internships/early career.")

    for kw in jd_keywords or []:
        freq = len(_term_pattern(kw).findall(resume_markdown))
        if freq > 6:
            warnings.append(f"Keyword `{kw}` appears {freq} times; avoid keyword stuffing.")

    # 6. Emoji / decorative symbol check.
    if re.search(r"[\U0001F300-\U0001FAFF]", resume_markdown):
        issues.append("Contains emoji characters; remove emojis for strict ATS compatibility.")

    score = max(0, 100 - len(issues) * 25 - len(warnings) * 5)
    return AtsAuditResult(passed=len(issues) == 0, score=score, issues=issues, warnings=warnings)


def markdown_to_plain_text(md: str) -> str:
    """Convert ATS-clean Markdown into crisp plain text suitable for paste-in ATS fields."""
    out_lines: list[str] = []
    for line in md.splitlines():
        heading = re.match(r"^#{1,3}\s+(.+)$", line)
        if heading:
            title = heading.group(1).strip()
            if line.startswith("# "):
                out_lines.append(title.upper())
            else:
                out_lines.append("")
                out_lines.append(title.upper())
                out_lines.append("-" * len(title))
            continue
        cleaned = re.sub(r"\*\*(.+?)\*\*", r"\1", line)
        cleaned = re.sub(r"\*(.+?)\*", r"\1", cleaned)
        cleaned = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1 (\2)", cleaned)
        out_lines.append(cleaned)
    return "\n".join(out_lines).strip() + "\n"


def _find_synonym_upgrades(resume_text: str, missing_keywords: list[str]) -> list[tuple[str, str]]:
    """Return (target_jd_keyword, matched_resume_alias) pairs where the resume already implies the skill."""
    upgrades: list[tuple[str, str]] = []
    for kw in missing_keywords:
        aliases = _SYNONYM_MAP.get(kw)
        if not aliases:
            # Also check case-insensitive reverse mapping
            for canonical, group in _SYNONYM_MAP.items():
                if kw.lower() in group:
                    aliases = group
                    break
        if not aliases:
            continue
        for alias in aliases:
            if contains_term(resume_text, alias) and not contains_term(resume_text, kw):
                upgrades.append((kw, alias))
                break
    return upgrades


def _tailor_deterministic(
    base_resume: str,
    job: JobListing,
    jd_keywords: list[str],
    *,
    max_keywords_to_add: int = 12,
) -> tuple[str, list[str]]:
    """Tailor resume deterministically using synonym alignment and honest keyword optimization."""
    _, _, missing = compute_keyword_match(base_resume, jd_keywords)
    upgrades = _find_synonym_upgrades(base_resume, missing)
    added_or_upgraded: list[str] = []

    updated = base_resume

    # 1. Inject exact JD phrasing alongside synonyms in Skills or Summary (non-destructive).
    upgrade_terms = [target for target, _ in upgrades[:max_keywords_to_add]]
    added_or_upgraded.extend(upgrade_terms)

    # 2. Align Summary line if a ## Summary section exists.
    matched_now = [kw for kw in jd_keywords if contains_term(updated, kw)]
    top_focus = (matched_now + upgrade_terms)[:5]
    summary_pattern = re.compile(r"(^##\s+(?:Professional\s+)?Summary\s*\n)([\s\S]*?)(?=\n##\s+|\Z)", re.M | re.I)
    m_sum = summary_pattern.search(updated)
    if m_sum and top_focus:
        header, body = m_sum.group(1), m_sum.group(2).strip()
        role_phrase = job.title.strip()
        focus_str = ", ".join(top_focus)
        if role_phrase.lower() not in body.lower():
            tailored_sentence = f"Targeting {role_phrase} roles with focus on {focus_str}."
            new_body = f"{body} {tailored_sentence}".strip()
            updated = updated[:m_sum.start()] + header + new_body + "\n" + updated[m_sum.end():]

    # 3. Append a clean ATS-friendly Role-Aligned Keywords line inside ## Skills (or add ## Skills).
    if upgrade_terms:
        skills_line = f"- **Role-Aligned Keywords ({job.company}):** {', '.join(upgrade_terms)}"
        skills_pattern = re.compile(r"(^##\s+(?:Technical\s+)?Skills[^\n]*\n)([\s\S]*?)(?=\n##\s+|\Z)", re.M | re.I)
        m_skills = skills_pattern.search(updated)
        if m_skills:
            header, body = m_skills.group(1), m_skills.group(2).rstrip()
            if "Role-Aligned Keywords" not in body:
                new_block = f"{header}{body}\n{skills_line}\n"
                updated = updated[:m_skills.start()] + new_block + updated[m_skills.end():]
        else:
            updated = updated.rstrip() + f"\n\n## Skills\n{skills_line}\n"

    return updated, added_or_upgraded


def _tailor_with_gemini(
    base_resume: str,
    job: JobListing,
    jd_keywords: list[str],
    *,
    model: str,
) -> str | None:
    """Optionally use google-genai to rewrite Summary/Skills/Bullets for ATS alignment."""
    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        return None
    try:
        from google import genai  # type: ignore
    except ImportError:
        return None

    prompt = f"""You are an expert ATS (Applicant Tracking System) resume editor.
Rewrite the candidate's Markdown resume to maximize ATS keyword alignment for the target job while staying 100% truthful to the candidate's real background.

STRICT RULES:
1. NEVER invent fake employers, dates, degrees, certifications, metrics, or skills not supported by the base resume.
2. You MAY rephrase existing bullets, align terminology/synonyms (e.g., Postgres -> PostgreSQL, JS -> JavaScript), and update the Summary and Skills section to highlight relevant experience using exact buzzwords from the job description.
3. Follow strict ATS formatting:
   - Single-column Markdown only.
   - NO tables (`|`), NO images, NO emojis, NO multi-column blocks.
   - Standard headings: `# Name`, `## Summary`, `## Skills`, `## Education`, `## Experience`, `## Projects`.
4. Return ONLY the tailored Markdown resume, with no code fences or preamble.

TARGET JOB:
Title: {job.title}
Company: {job.company}
Location: {job.location}
Top JD Buzzwords: {", ".join(jd_keywords)}

JOB DESCRIPTION:
{job.description[:6000]}

BASE RESUME:
{base_resume}
"""
    try:
        client = genai.Client(api_key=api_key)
        response = client.models.generate_content(model=model, contents=prompt)
        text = (response.text or "").strip()
        if text.startswith("```"):
            text = re.sub(r"^```(?:markdown|md)?\s*\n?", "", text)
            text = re.sub(r"\n?```\s*$", "", text).strip()
        if len(text) < 120:
            return None
        return text + "\n"
    except Exception:
        return None


def _write_optional_docx(markdown_text: str, out_path: Path) -> bool:
    """Write a clean single-column ATS-safe .docx if python-docx is installed."""
    try:
        import docx  # type: ignore
    except ImportError:
        return False

    doc = docx.Document()
    for line in markdown_text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("# "):
            doc.add_heading(stripped[2:].strip(), level=0)
        elif stripped.startswith("## "):
            doc.add_heading(stripped[3:].strip(), level=1)
        elif stripped.startswith("### "):
            doc.add_heading(stripped[4:].strip(), level=2)
        elif stripped.startswith("- "):
            clean = re.sub(r"\*\*(.+?)\*\*", r"\1", stripped[2:].strip())
            doc.add_paragraph(clean, style="List Bullet")
        else:
            clean = re.sub(r"\*\*(.+?)\*\*", r"\1", stripped)
            clean = re.sub(r"\*(.+?)\*", r"\1", clean)
            doc.add_paragraph(clean)
    doc.save(str(out_path))
    return True


def _slugify(value: str, max_len: int = 40) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", value).strip("-").lower()
    return (slug[:max_len].strip("-")) or "item"


def format_ats_report(result: AtsTailorResult, job: JobListing) -> str:
    """Render a human-readable ATS Match & Tailoring Report in Markdown."""
    lines = [
        f"# ATS Resume Tailoring Report — {job.title} @ {job.company}",
        "",
        f"- **Job URL:** {job.url or 'N/A'}",
        f"- **Tailoring Mode:** `{result.mode_used}`",
        f"- **ATS Keyword Match:** {result.match_score_before}% → **{result.match_score_after}%**",
        f"- **ATS Format Audit:** {'PASSED' if result.audit.passed else 'ISSUES FOUND'} (Score: {result.audit.score}/100)",
        "",
        "## Matched JD Buzzwords",
        ", ".join(result.matched_keywords) if result.matched_keywords else "_None detected_",
        "",
        "## Added / Synonym-Aligned Buzzwords",
        ", ".join(result.added_or_upgraded_keywords) if result.added_or_upgraded_keywords else "_None added_",
        "",
        "## Missing JD Buzzwords (Verify Experience Before Adding)",
        ", ".join(result.missing_jd_keywords) if result.missing_jd_keywords else "_All extracted JD keywords covered!_",
        "",
        "## ATS Compliance Checks",
    ]
    if not result.audit.issues and not result.audit.warnings:
        lines.append("- All single-column formatting, heading, and readability checks passed.")
    for issue in result.audit.issues:
        lines.append(f"- **ERROR:** {issue}")
    for warn in result.audit.warnings:
        lines.append(f"- **Warning:** {warn}")
    lines.append("")
    return "\n".join(lines)


def tailor_resume(
    base_resume_text: str,
    job: JobListing,
    config: AtsConfig,
    *,
    write_files: bool = True,
) -> AtsTailorResult:
    """Tailor a base resume to a job listing while verifying ATS standards."""
    jd_text = f"{job.title}\n{job.description}"
    jd_keywords = extract_jd_keywords(jd_text)
    score_before, matched_before, _ = compute_keyword_match(base_resume_text, jd_keywords)

    mode_used = "deterministic"
    tailored_md: str | None = None
    added_or_upgraded: list[str] = []

    if config.mode in {"auto", "gemini"}:
        llm_output = _tailor_with_gemini(
            base_resume_text,
            job,
            jd_keywords,
            model=config.gemini_model,
        )
        if llm_output:
            tailored_md = llm_output
            mode_used = f"gemini:{config.gemini_model}"

    if tailored_md is None:
        tailored_md, added_or_upgraded = _tailor_deterministic(
            base_resume_text,
            job,
            jd_keywords,
            max_keywords_to_add=config.max_keywords_to_add,
        )
    else:
        _, matched_after_tmp, _ = compute_keyword_match(tailored_md, jd_keywords)
        added_or_upgraded = [kw for kw in matched_after_tmp if kw not in matched_before]

    score_after, matched_after, missing_after = compute_keyword_match(tailored_md, jd_keywords)
    audit = audit_ats_compliance(tailored_md, jd_keywords)
    plain_text = markdown_to_plain_text(tailored_md)

    result = AtsTailorResult(
        job_id=job.job_id,
        job_title=job.title,
        company=job.company,
        mode_used=mode_used,
        tailored_markdown=tailored_md,
        tailored_plain_text=plain_text,
        match_score_before=score_before,
        match_score_after=score_after,
        matched_keywords=matched_after,
        added_or_upgraded_keywords=added_or_upgraded,
        missing_jd_keywords=missing_after,
        audit=audit,
    )

    if write_files:
        folder_name = f"{_slugify(job.company)}_{_slugify(job.title)}_{job.job_id}"
        target_dir = Path(config.output_dir) / folder_name
        target_dir.mkdir(parents=True, exist_ok=True)

        md_path = target_dir / "resume_ats.md"
        txt_path = target_dir / "resume_ats.txt"
        report_path = target_dir / "ats_report.md"

        md_path.write_text(tailored_md, encoding="utf-8")
        txt_path.write_text(plain_text, encoding="utf-8")
        report_path.write_text(format_ats_report(result, job), encoding="utf-8")

        files = [str(md_path), str(txt_path), str(report_path)]
        docx_path = target_dir / "resume_ats.docx"
        if _write_optional_docx(tailored_md, docx_path):
            files.append(str(docx_path))

        result.output_dir = str(target_dir)
        result.files_written = files

    return result
