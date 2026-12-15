"""Unit tests for docs and GitHub Actions workflow validation helper."""

import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import check_docs_and_workflows as cdw


class DocsAndWorkflowChecksTests(unittest.TestCase):
    """Verify workflow YAML checks and relative Markdown link validation."""

    def test_validates_valid_workflow_and_rejects_broken_yaml(self):
        with tempfile.TemporaryDirectory() as tmp:
            wf_dir = Path(tmp)
            valid = wf_dir / "valid.yml"
            valid.write_text(
                "name: Valid\non:\n  pull_request:\njobs:\n  lint:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo ok\n",
                encoding="utf-8",
            )
            self.assertEqual(cdw.validate_workflow_file(valid), [])

            broken_yaml = wf_dir / "broken.yml"
            broken_yaml.write_text("name: Broken\non: [unclosed\n", encoding="utf-8")
            errs = cdw.validate_workflow_file(broken_yaml)
            self.assertEqual(len(errs), 1)
            self.assertIn("invalid YAML", errs[0])

            missing_jobs = wf_dir / "no_jobs.yml"
            missing_jobs.write_text("name: Empty\non:\n  push:\n", encoding="utf-8")
            errs = cdw.validate_workflow_file(missing_jobs)
            self.assertEqual(len(errs), 1)
            self.assertIn("jobs", errs[0])

            boolean_trigger = wf_dir / "bool_key.yml"
            boolean_trigger.write_text("name: Bool\ntrue:\n  push:\njobs:\n  ok:\n    runs-on: ubuntu-latest\n", encoding="utf-8")
            errs = cdw.validate_workflow_file(boolean_trigger)
            self.assertEqual(len(errs), 1)
            self.assertIn("'on'", errs[0])

    def test_validates_markdown_links_and_ignores_code_blocks_and_urls(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs_dir = root / "docs"
            docs_dir.mkdir()
            target = root / "CONTRIBUTING.md"
            target.write_text("# Contribute\n", encoding="utf-8")

            ok_doc = docs_dir / "guide.md"
            ok_doc.write_text(
                "# Guide\n"
                "See [contributing](../CONTRIBUTING.md#section) and [ext](https://example.com/404).\n"
                "```markdown\n"
                "[ignored-in-code](does-not-exist.md)\n"
                "```\n",
                encoding="utf-8",
            )
            self.assertEqual(cdw.validate_markdown_file(ok_doc, root), [])

            bad_doc = docs_dir / "broken.md"
            bad_doc.write_text("Read [missing](./nope.md) for details.\n", encoding="utf-8")
            errs = cdw.validate_markdown_file(bad_doc, root)
            self.assertEqual(len(errs), 1)
            self.assertIn("broken relative link './nope.md'", errs[0])

    def test_rejects_empty_markdown_and_root_escaping_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            empty_doc = root / "EMPTY.md"
            empty_doc.write_text("   \n", encoding="utf-8")
            errs = cdw.validate_markdown_file(empty_doc, root)
            self.assertEqual(len(errs), 1)
            self.assertIn("empty", errs[0])

            escape_doc = root / "ESCAPE.md"
            escape_doc.write_text("See [outside](../../secret.txt) and [root-escape](/../secret.txt)\n", encoding="utf-8")
            errs = cdw.validate_markdown_file(escape_doc, root)
            self.assertEqual(len(errs), 2)
            self.assertTrue(all("escapes repository root" in err for err in errs))

            outside_root = root / "nested_repo"
            outside_root.mkdir()
            outside_doc = root / "OUTSIDE.md"
            outside_doc.write_text("# Outside\n", encoding="utf-8")
            errs = cdw.validate_markdown_file(outside_doc, outside_root)
            self.assertEqual(len(errs), 1)
            self.assertIn("escapes repository root", errs[0])

    def test_cli_reads_stdin_markdown_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wf_dir = root / ".github" / "workflows"
            wf_dir.mkdir(parents=True)
            (wf_dir / "ci.yml").write_text(
                "name: CI\non:\n  pull_request:\njobs:\n  ok:\n    runs-on: ubuntu-latest\n",
                encoding="utf-8",
            )
            readme = root / "README.md"
            readme.write_text("# Hello\n", encoding="utf-8")

            with mock.patch("sys.stdin", io.StringIO("README.md\n\nREADME.md\n")), mock.patch(
                "sys.stdout", io.StringIO()
            ):
                rc = cdw.main(["--repo-root", str(root), "--markdown-stdin"])
            self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
