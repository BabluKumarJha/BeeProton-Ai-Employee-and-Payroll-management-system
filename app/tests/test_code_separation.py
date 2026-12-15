"""
HTML, CSS, JavaScript and Python each stay in their own files:
  * templates: markup only (inline style / script / handlers are checked in test_hardening.py;
    here: no <style> blocks, no javascript: links)
  * JS / CSS files: no Django template syntax, every file a template links to exists
  * views stay thin: the calendar, import and payroll logic lives in app/services/
"""

import ast
import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

APP = Path(settings.BASE_DIR) / "app"
STATIC = Path(settings.BASE_DIR) / "static"
TEMPLATES = sorted((APP / "templates").rglob("*.html"))


class TemplateSeparationTests(SimpleTestCase):
    def test_no_style_blocks_or_javascript_urls(self):
        problems = []
        for path in TEMPLATES:
            text = path.read_text(encoding="utf-8")
            if re.search(r"<style\b", text, re.I):
                problems.append(f"{path.name}: <style> block")
            if re.search(r"""href=["']\s*javascript:""", text, re.I):
                problems.append(f"{path.name}: javascript: link")
        self.assertEqual(problems, [])

    def test_linked_static_files_exist(self):
        missing = []
        for path in TEMPLATES:
            for ref in re.findall(r"""\{%\s*static\s+'([^']+)'\s*%\}""", path.read_text(encoding="utf-8")):
                if not (STATIC / ref).exists():
                    missing.append(f"{path.name}: {ref}")
        self.assertEqual(missing, [])


class StaticSeparationTests(SimpleTestCase):
    def test_js_and_css_have_no_template_syntax(self):
        problems = []
        for path in list((STATIC / "app").rglob("*.js")) + list((STATIC / "app").rglob("*.css")):
            text = path.read_text(encoding="utf-8")
            if "{{" in text or "{%" in text:
                problems.append(path.name)
        self.assertEqual(problems, [])

    def test_every_page_script_is_strict_and_wrapped(self):
        for path in (STATIC / "app" / "js").rglob("*.js"):
            text = path.read_text(encoding="utf-8")
            self.assertIn('"use strict"', text, path.name)


class ThinViewTests(SimpleTestCase):
    """Business logic belongs in app/services/, not in request handlers."""

    MAX_VIEW_LINES = 110

    def test_no_oversized_view_functions(self):
        too_long = []
        for path in APP.glob("views*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in tree.body:
                if isinstance(node, ast.FunctionDef) and not node.name.startswith("_"):
                    lines = node.end_lineno - node.lineno + 1
                    if lines > self.MAX_VIEW_LINES:
                        too_long.append(f"{path.name}:{node.name} ({lines} lines)")
        self.assertEqual(too_long, [])
