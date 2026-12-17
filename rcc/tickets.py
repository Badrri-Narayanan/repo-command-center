"""How the ticket view finds ticket keys in branch names, from ~/.repo-command-center.json:
    {"ticketPattern": "[A-Z][A-Z0-9]+-\\\\d+", "ticketUrl": "https://example.atlassian.net/browse/{key}"}

The browser does the matching; this only checks the settings so a typo is reported once, at startup.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from .openers import default_config_file

DEFAULT_PATTERN = r"[A-Z][A-Z0-9]+-\d+"
MAX_PATTERN_LENGTH = 200


@dataclass(frozen=True)
class TicketSettings:
    pattern: str = DEFAULT_PATTERN
    url: Optional[str] = None

    def public(self) -> dict:
        return {"pattern": self.pattern, "url": self.url}

    @classmethod
    def load(cls, config_file: Optional[Path] = None, warn: Callable[[str], None] = print) -> "TicketSettings":
        """A bad setting is ignored with a warning; the other one still applies."""
        config_file = config_file or default_config_file()
        try:
            config = json.loads(config_file.read_text())
            if not isinstance(config, dict):
                raise TypeError("the file must hold a JSON object")
        except FileNotFoundError:
            return cls()
        except (ValueError, TypeError) as e:
            warn(f"warning: ignoring ticket settings in {config_file}: {e}")
            return cls()
        pattern = cls._checked(config, "ticketPattern", cls._pattern_problem, config_file, warn)
        url = cls._checked(config, "ticketUrl", cls._url_problem, config_file, warn)
        return cls(pattern or DEFAULT_PATTERN, url)

    @staticmethod
    def _checked(config: dict, key: str, problem: Callable[[object], Optional[str]], config_file: Path,
                 warn: Callable[[str], None]) -> Optional[str]:
        value = config.get(key)
        if value is None:
            return None
        reason = problem(value)
        if reason:
            warn(f"warning: ignoring {key} in {config_file}: {reason}")
            return None
        return str(value)

    @staticmethod
    def _pattern_problem(value) -> Optional[str]:
        if not isinstance(value, str) or not value or len(value) > MAX_PATTERN_LENGTH:
            return f"must be a regular expression of 1-{MAX_PATTERN_LENGTH} characters"
        try:
            matches_nothing = re.compile(value).fullmatch("")
        except re.error as e:
            return f"not a valid regular expression ({e})"
        return "it matches an empty string, so every branch would be a ticket" if matches_nothing else None

    @staticmethod
    def _url_problem(value) -> Optional[str]:
        if not isinstance(value, str) or not re.match(r"https?://", value) or "{key}" not in value:
            return "must be an http(s) URL containing {key}"
        return None
