from contextlib import redirect_stdout
from io import StringIO
import unittest
from unittest.mock import Mock, patch

from tools import release


class ReleaseAutomationTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(redirect_stdout(StringIO()))

    def test_failed_tests_stop_before_bump_or_build(self):
        with patch.object(release.subprocess, "run", return_value=Mock(returncode=1)), \
                patch.object(release, "cmd_bump") as bump, patch.object(release, "_build") as build:
            self.assertEqual(release.main(["all", "1.2.3", "--allow-dirty"]), 1)
            self.assertEqual(release.main(["build"]), 1)
            bump.assert_not_called()
            build.assert_not_called()

    def test_all_runs_once_in_order(self):
        steps = []
        for name in ("cmd_test", "cmd_bump", "_build", "cmd_package"):
            self.enterContext(patch.object(release, name, lambda args, n=name: steps.append(n) or 0))
        self.assertEqual(release.main(["all", "1.2.3"]), 0)
        self.assertEqual(steps, ["cmd_test", "cmd_bump", "_build", "cmd_package"])
