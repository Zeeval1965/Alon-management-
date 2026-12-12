"""Before any test: the tests draw sample protocol PDFs with reportlab, which the server itself does not need.
Without it about 18 PDF intake tests fail with ModuleNotFoundError, which looks like a broken intake; say plainly
what is missing instead."""
import importlib.util

import pytest


def pytest_sessionstart(session):
    if importlib.util.find_spec("reportlab") is None:
        raise pytest.UsageError("reportlab is not installed, so the PDF intake tests cannot draw their sample "
                                "protocols. Run: pip install -r requirements-dev.txt")
