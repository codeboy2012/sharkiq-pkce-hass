"""Tests for pending control value tracking."""

from __future__ import annotations

import importlib.util
import pathlib
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PENDING_PATH = ROOT / "custom_components" / "sharkiq_pkce" / "pending.py"
SPEC = importlib.util.spec_from_file_location("sharkiq_pending", PENDING_PATH)
PENDING = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(PENDING)


class PendingValueTests(unittest.TestCase):
    def test_keeps_value_until_reported(self):
        pending = PENDING.PendingValue()
        pending.set(True)
        self.assertIs(pending.value, True)
        pending.clear_if_matches(False)
        self.assertIs(pending.value, True)
        pending.clear_if_matches(True)
        self.assertIsNone(pending.value)

    def test_matches_aliases_and_numbers(self):
        pending = PENDING.PendingValue()
        pending.set(55)
        pending.clear_if_matches("55")
        self.assertIsNone(pending.value)
        pending.set(True)
        pending.clear_if_matches(1)
        self.assertIsNone(pending.value)

    def test_expires(self):
        pending = PENDING.PendingValue(ttl=0.01)
        pending.set("Max")
        self.assertEqual(pending.value, "Max")
        time.sleep(0.02)
        self.assertIsNone(pending.value)


if __name__ == "__main__":
    unittest.main()
