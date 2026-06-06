"""Pytest bootstrap: make the repo importable and load the API key."""

import os
import sys

from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(__file__))
load_dotenv()


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "live: test makes a real Anthropic API call (needs ANTHROPIC_API_KEY).",
    )
