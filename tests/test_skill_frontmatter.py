"""Offline checks for the skill's simple, single-line frontmatter."""
import unittest
from pathlib import Path


SKILL = Path(__file__).resolve().parents[1] / "skills" / "oasis-daily" / "SKILL.md"


class SkillFrontmatterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        text = SKILL.read_text(encoding="utf-8")
        parts = text.split("---\n", 2)
        if len(parts) != 3 or parts[0] != "":
            raise AssertionError("SKILL.md must begin with delimited frontmatter")
        cls.fields = {}
        for line in parts[1].splitlines():
            key, separator, value = line.partition(":")
            if not separator or not key.strip() or key.strip() in cls.fields:
                raise AssertionError(f"Invalid or duplicate frontmatter field: {line!r}")
            cls.fields[key.strip()] = value.strip()

    def test_required_name_matches_directory_and_convention(self):
        name = self.fields.get("name", "")
        self.assertEqual(name, SKILL.parent.name)
        self.assertRegex(name, r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
        self.assertLessEqual(len(name), 64)

    def test_description_is_useful_and_within_limit(self):
        description = self.fields.get("description", "")
        self.assertTrue(description)
        self.assertLessEqual(len(description), 1024)
        self.assertRegex(description.lower(), r"\bdigest\b")
        self.assertRegex(description.lower(), r"\b(feed|posts)\b")
        self.assertRegex(description.lower(), r"\bwhen\b")


if __name__ == "__main__":
    unittest.main()

class SkillSafetyTests(unittest.TestCase):
    def test_safety_boundaries(self):
        text = SKILL.read_text(encoding='utf-8').lower()
        for phrase in ('authorized', 'do not invent access', 'explicit user approval', 'external write', 'review'):
            self.assertIn(phrase, text)
        self.assertTrue((SKILL.parent / 'references' / 'feed-contract.md').is_file())
        self.assertTrue((SKILL.parent / 'scripts' / 'prepare_feed.py').is_file())
