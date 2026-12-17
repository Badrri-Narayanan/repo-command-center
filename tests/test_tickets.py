import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401  (puts the app folder on sys.path)
from rcc.tickets import DEFAULT_PATTERN, TicketSettings


class TestTicketSettings(unittest.TestCase):
    def load(self, config=None):
        warnings = []
        with tempfile.TemporaryDirectory() as folder:
            config_file = Path(folder) / "config.json"
            if config is not None:
                config_file.write_text(config if isinstance(config, str) else json.dumps(config))
            settings = TicketSettings.load(config_file, warnings.append)
        return settings, warnings

    def test_defaults_without_a_file_or_settings(self):
        for config in (None, {}, {"openers": []}):
            with self.subTest(config=config):
                settings, warnings = self.load(config)
                self.assertEqual((settings, warnings), (TicketSettings(), []))
        self.assertEqual(TicketSettings().public(), {"pattern": DEFAULT_PATTERN, "url": None})

    def test_reads_pattern_and_url(self):
        settings, warnings = self.load({"ticketPattern": r"(?:ABC|XYZ)-\d+",
                                        "ticketUrl": "https://jira.example.com/browse/{key}"})
        self.assertEqual(warnings, [])
        self.assertEqual(settings.public(), {"pattern": r"(?:ABC|XYZ)-\d+", "url": "https://jira.example.com/browse/{key}"})

    def test_bad_settings_are_ignored_one_by_one(self):
        cases = [
            ({"ticketPattern": "([A-Z"}, "not a valid regular expression"),
            ({"ticketPattern": "[A-Z]*"}, "matches an empty string"),
            ({"ticketPattern": ""}, "regular expression of 1-200"),
            ({"ticketPattern": 7}, "regular expression of 1-200"),
            ({"ticketPattern": "x" * 201}, "regular expression of 1-200"),
            ({"ticketUrl": "javascript:alert(1)//{key}"}, "http(s) URL containing {key}"),
            ({"ticketUrl": "https://jira.example.com/browse/"}, "http(s) URL containing {key}"),
            ({"ticketUrl": ["https://x/{key}"]}, "http(s) URL containing {key}"),
        ]
        for config, reason in cases:
            with self.subTest(config=config):
                settings, warnings = self.load(config)
                self.assertEqual(settings, TicketSettings())
                self.assertEqual(len(warnings), 1)
                self.assertIn(reason, warnings[0])
        settings, warnings = self.load({"ticketPattern": "[", "ticketUrl": "https://x/{key}"})
        self.assertEqual((settings.pattern, settings.url, len(warnings)), (DEFAULT_PATTERN, "https://x/{key}", 1))

    def test_unreadable_file(self):
        for config in ("{not json", "[]"):
            with self.subTest(config=config):
                settings, warnings = self.load(config)
                self.assertEqual(settings, TicketSettings())
                self.assertIn("warning: ignoring ticket settings", warnings[0])

    def test_default_config_file(self):
        with mock.patch("rcc.tickets.default_config_file", return_value=Path("/nonexistent/rcc.json")):
            self.assertEqual(TicketSettings.load(), TicketSettings())


if __name__ == "__main__":
    unittest.main()
