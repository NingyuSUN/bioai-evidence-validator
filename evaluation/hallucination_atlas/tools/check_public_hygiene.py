"""Check intended public Git files for host paths, private artifacts, and broken Markdown links."""

from __future__ import annotations

import argparse
import posixpath
import re
import subprocess
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

PRIVATE_ROOTS = {"artifacts", "scratch", ".venv", "build", "dist", "__pycache__"}
PRIVATE_NAMES = {".mcp.json", ".claude.json", "settings.local.json", ".env"}
PRIVATE_SUFFIXES = (
    ".pdf",
    ".db",
    ".sqlite",
    ".sqlite3",
    ".zip",
    ".tar",
    ".tar.gz",
    ".tgz",
    ".7z",
    ".whl",
)
PRIVATE_HEADERS = (b"%PDF-", b"SQLite format 3\x00", b"PK\x03\x04", b"7z\xbc\xaf\x27\x1c")
PERSONAL_PATHS = (
    re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]+(?:Users|Documents and Settings)[\\/]+", re.IGNORECASE),
    re.compile(r"(?<![\w/:])/(?:home|Users)/[^/\s<>\"'`]+", re.IGNORECASE),
    re.compile(r"(?<![\w/:])/mnt/[A-Za-z]/(?:Users|Documents and Settings)/", re.IGNORECASE),
    re.compile(r"\bfile:///(?:[A-Za-z]:|home/|Users/|mnt/|tmp/)", re.IGNORECASE),
    re.compile(
        r"/tmp/(?:hallucination_atlas_runs|target_dossier_runs|biocuration_llm_runs|biocuration_v2_runs|acmg_v2_runs|readme_qa_860|svg_qa_venv)",
        re.IGNORECASE,
    ),
)
INLINE_LINK = re.compile(r"\[[^\]]*\]\((<[^>]+>|[^\s)]+)(?:\s+[\"'][^\"']*[\"'])?\)")


def public_paths(root: Path) -> list[str]:
    proc = subprocess.run(
        [
            "git",
            "-c",
            "safe.directory=" + root.as_posix(),
            "-C",
            str(root),
            "ls-files",
            "-z",
            "--cached",
            "--others",
            "--exclude-standard",
        ],
        capture_output=True,
        check=False,
    )
    if proc.returncode == 0:
        return sorted(
            {
                name.decode("utf-8", errors="surrogateescape")
                for name in proc.stdout.split(b"\0")
                if name
            }
        )
    out: list[str] = []
    for p in root.rglob("*"):
        rel = p.relative_to(root).as_posix()
        parts = PurePosixPath(rel).parts
        if any(
            part.startswith(".git") or part in PRIVATE_ROOTS or part.endswith(".egg-info")
            for part in parts
        ):
            continue
        if p.is_file():
            out.append(rel)
    return sorted(out)


def is_private_file(name: str) -> bool:
    parts = PurePosixPath(name).parts
    return (
        parts[0] in PRIVATE_ROOTS
        or any(part in PRIVATE_NAMES or part.startswith(".env.") for part in parts)
        or name == ".codex/config.toml"
        or "__pycache__" in parts
        or name.endswith(".pyc")
    )


def resolve_linked_path(source_name: str, target: str) -> str | None:
    if target.startswith("<") and target.endswith(">"):
        target = target[1:-1]
    if any(ch in target for ch in ("<", ">", "{", "}", "$")):
        return None
    parsed = urlsplit(target)
    if parsed.scheme or parsed.netloc or not parsed.path or parsed.path.startswith("/"):
        return None
    return posixpath.normpath(posixpath.join(posixpath.dirname(source_name), unquote(parsed.path)))


def check_repository(root: Path, *, check_links: bool = True) -> list[dict[str, object]]:
    root = root.resolve()
    names = public_paths(root)
    published = set(names)
    directories = {str(parent) for name in names for parent in PurePosixPath(name).parents}
    findings: list[dict[str, object]] = []

    def report(path_name: str, code: str, line: int = 0) -> None:
        findings.append({"path": path_name, "line": line, "code": code})

    for name in names:
        relative = PurePosixPath(name)
        if relative.is_absolute() or ".." in relative.parts:
            report(name, "unsafe-path")
            continue
        path = root.joinpath(*relative.parts)
        chain = [path, *[p for p in path.parents if p != root and root in p.parents]]
        if any(item.is_symlink() for item in chain):
            report(name, "symlink")
            continue
        if is_private_file(name):
            report(name, "private-file")
            continue
        if not path.is_file():
            report(name, "missing-file")
            continue
        if name.lower().endswith(PRIVATE_SUFFIXES):
            report(name, "private-binary")
            continue
        try:
            data = path.read_bytes()
        except OSError:
            report(name, "unreadable-file")
            continue
        if data.startswith(PRIVATE_HEADERS):
            report(name, "private-binary")
            continue

        is_self = name == "tools/check_public_hygiene.py"
        text = data.decode("utf-8", errors="replace")
        fence: str | None = None
        for line_no, line in enumerate(text.splitlines(), 1):
            if not is_self and any(pat.search(line) for pat in PERSONAL_PATHS):
                report(name, "personal-or-scratch-path", line_no)
            if not check_links or not name.lower().endswith(".md"):
                continue
            marker = re.match(r"^\s*(`{3,}|~{3,})", line)
            if marker:
                val = marker.group(1)
                if fence is None:
                    fence = val
                elif val[0] == fence[0] and len(val) >= len(fence):
                    fence = None
                continue
            if fence is not None:
                continue
            prose = re.sub(r"`+[^`]*`+", "", line)
            for target in INLINE_LINK.findall(prose):
                linked = resolve_linked_path(name, target)
                if linked is not None and linked not in published and linked not in directories:
                    report(name, "missing-link", line_no)
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "root",
        nargs="?",
        type=Path,
        default=Path(__file__).resolve().parents[1],
    )
    args = parser.parse_args(argv)
    findings = check_repository(args.root, check_links=True)
    for f in findings:
        print(f"{f['path']}:{f['line']}: {f['code']}")
    if not findings:
        print("Public hygiene check passed (0 findings).")
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
