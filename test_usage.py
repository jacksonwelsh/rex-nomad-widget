import unittest
from unittest.mock import patch

import usage


class ClaudeUsagePanelTest(unittest.TestCase):
    def test_reads_both_windows_with_progress_glyphs(self):
        panel = (
            "Current session\r\n\x1b[32m█\x1b[0m\x1b[50C2% used\r\n"
            "Resets 12:40am (America/Los_Angeles)\r\n"
            "Current week (all models)\r\n▌ 1% used\r\n"
            "Resets Dec 4 at 10am (America/Los_Angeles)\r\n"
        )
        with patch.object(usage, "claude_reset", side_effect=[100, 200]) as reset:
            self.assertEqual(usage.claude_windows(panel.encode()), [["5h", 2, 100], ["7d", 1, 200]])
        self.assertEqual(
            [call.args for call in reset.call_args_list],
            [("12:40am", "America/Los_Angeles"), ("Dec4at10am", "America/Los_Angeles")],
        )

    def test_reads_zero_usage_without_a_filled_bar(self):
        self.assertEqual(usage.claude_windows(b"Current session\r\n0% used\r\n"), [["5h", 0, None]])
