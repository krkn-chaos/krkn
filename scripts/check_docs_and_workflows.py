#!/usr/bin/env python3
# Copyright 2026 The Krkn Authors
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""Validate GitHub Actions workflow syntax and changed Markdown documentation files."""

import argparse
import re
import sys
from pathlib import Path
from urllib.parse import unquote

import yaml

EXTERNAL_LINK_SCHEMES = ("http://", "https://", "mailto:", "tel:")
MARKDOWN_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)\r\n]+)\)")
FENCE_RE = re.compile(r"^\s*(```|~~~)")


def is_within_root(candidate: Path, resolved_root: Path) -> bool:
    """Return True when candidate resolves inside resolved_root."""
    try:
        candidate.resolve().relative_to(resolved_root)
        return True
    except ValueError:
        return False


def has_literal_on_trigger(raw_text: str) -> bool:
    """Return True when the root YAML mapping contains the literal key 'on'."""
    node = yaml.compose(raw_text, Loader=yaml.SafeLoader)
    if not isinstance(node, yaml.MappingNode):
        return False
    return any(isinstance(k, yaml.ScalarNode) and k.value == "on" for k, _ in node.value)


def validate_workflow_file(path: Path, repo_root: Path | None = None) -> list[str]:
    """Validate YAML syntax and required top-level structure for a workflow file."""
    if repo_root is not None and not is_within_root(path, repo_root.resolve()):
        return [f"{path}: workflow file escapes repository root"]

    errors: list[str] = []
    try:
        raw_text = path.read_text(encoding="utf-8")
        data = yaml.safe_load(raw_text)
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        return [f"{path}: invalid YAML workflow ({exc})"]

    if not isinstance(data, dict):
        return [f"{path}: workflow root must be a YAML mapping"]

    if not has_literal_on_trigger(raw_text):
        errors.append(f"{path}: missing required 'on' trigger definition")

    jobs = data.get("jobs")
    if not isinstance(jobs, dict) or not jobs:
        errors.append(f"{path}: missing or empty 'jobs' mapping")

    return errors


def validate_workflows_dir(workflows_dir: Path, repo_root: Path | None = None) -> list[str]:
    """Validate all YAML workflow files inside the given directory."""
    if not workflows_dir.is_dir():
        return [f"{workflows_dir}: workflows directory does not exist"]

    workflow_files = sorted(
        p for p in workflows_dir.iterdir() if p.is_file() and p.suffix.lower() in {".yml", ".yaml"}
    )
    if not workflow_files:
        return [f"{workflows_dir}: no workflow YAML files found"]

    errors: list[str] = []
    for workflow_path in workflow_files:
        errors.extend(validate_workflow_file(workflow_path, repo_root))
    return errors


def extract_relative_markdown_links(markdown_text: str) -> list[str]:
    """Extract local relative link targets from Markdown outside fenced code blocks."""
    targets: list[str] = []
    active_fence: str | None = None

    for line in markdown_text.splitlines():
        fence_match = FENCE_RE.match(line)
        if fence_match:
            marker = fence_match.group(1)
            if active_fence is None:
                active_fence = marker
            elif active_fence == marker:
                active_fence = None
            continue
        if active_fence is not None:
            continue

        for raw_target in MARKDOWN_LINK_RE.findall(line):
            cleaned = raw_target.strip()
            if cleaned.startswith("<") and cleaned.endswith(">"):
                cleaned = cleaned[1:-1].strip()
            # Drop optional link titles (`path/to/file.md "title"`).
            if not cleaned or cleaned.startswith("#"):
                continue
            target_token = cleaned.split()[0]
            if target_token.lower().startswith(EXTERNAL_LINK_SCHEMES):
                continue
            path_part = unquote(target_token.split("#", 1)[0].split("?", 1)[0]).strip()
            if path_part:
                targets.append(path_part)

    return targets


def validate_markdown_file(path: Path, repo_root: Path) -> list[str]:
    """Verify UTF-8 readability, non-empty content, and valid local links for a Markdown file."""
    resolved_root = repo_root.resolve()
    if not is_within_root(path, resolved_root):
        return [f"{path}: markdown file escapes repository root"]
    if not path.is_file():
        return [f"{path}: markdown file does not exist"]

    try:
        content = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return [f"{path}: failed to read as UTF-8 ({exc})"]

    if not content.strip():
        return [f"{path}: markdown file is empty"]

    errors: list[str] = []
    for rel_target in extract_relative_markdown_links(content):
        if rel_target.startswith("/"):
            resolved = (resolved_root / rel_target.lstrip("/")).resolve()
        else:
            resolved = (path.parent.resolve() / rel_target).resolve()
        try:
            resolved.relative_to(resolved_root)
        except ValueError:
            errors.append(f"{path}: relative link '{rel_target}' escapes repository root")
            continue
        if not resolved.exists():
            errors.append(f"{path}: broken relative link '{rel_target}'")

    return errors


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse command-line options for documentation and workflow validation."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path("."), help="Repository root path")
    parser.add_argument(
        "--workflows-dir",
        type=Path,
        default=None,
        help="Workflows directory to validate (defaults to <repo-root>/.github/workflows when omitted and --skip-workflows is not set)",
    )
    parser.add_argument("--skip-workflows", action="store_true", help="Skip GitHub Actions YAML validation")
    parser.add_argument("--markdown-files", nargs="*", default=[], help="Specific Markdown file paths to validate")
    parser.add_argument(
        "--markdown-stdin",
        action="store_true",
        help="Read newline-delimited Markdown file paths from stdin",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Run requested workflow and Markdown checks and return exit code 0 on success."""
    args = parse_args(argv)
    repo_root = args.repo_root.resolve()
    errors: list[str] = []

    if not args.skip_workflows:
        workflows_dir = args.workflows_dir if args.workflows_dir is not None else repo_root / ".github" / "workflows"
        errors.extend(validate_workflows_dir(workflows_dir, repo_root))

    md_inputs = list(args.markdown_files)
    if args.markdown_stdin:
        md_inputs.extend(line.strip() for line in sys.stdin if line.strip())

    seen: set[Path] = set()
    for raw_md in md_inputs:
        md_path = Path(raw_md)
        if not md_path.is_absolute():
            md_path = repo_root / md_path
        resolved_md = md_path.resolve()
        if resolved_md in seen:
            continue
        seen.add(resolved_md)
        errors.extend(validate_markdown_file(resolved_md, repo_root))

    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1

    checked_md = len(seen)
    print(f"Checks passed (workflows_checked={not args.skip_workflows}, markdown_files_checked={checked_md}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
