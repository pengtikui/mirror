import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from mirror import parse_images, sync


class AllowlistTests(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(parse_images(["", "  # nginx:latest"]), {})

    def test_mapping(self):
        self.assertEqual(
            parse_images(["nginx:1.27 # comment", "team/app:v2", "ghcr.io/org/app:v2 org-app"]),
            {
                "nginx:1.27": "docker.io/library/nginx:1.27",
                "app:v2": "docker.io/team/app:v2",
                "org-app:v2": "ghcr.io/org/app:v2",
            },
        )

    def test_invalid_entries(self):
        for line in ("nginx", "app:*", "app:", "app@sha256:abc", "app:v1 ns/name",
                     "app:v1 name extra", "https://example.org/app:v1", "../app:v2"):
            with self.subTest(line=line), self.assertRaises(ValueError):
                parse_images([line])

    def test_conflicting_tags(self):
        with self.assertRaisesRegex(ValueError, "重复"):
            parse_images(["app:v1", "ghcr.io/org/app:v1"])


class SyncTests(unittest.TestCase):
    @patch.dict(os.environ, {}, clear=True)
    @patch("subprocess.run")
    def test_missing_configuration(self, run):
        with self.assertRaisesRegex(ValueError, "ACR_PASSWORD"):
            sync(parse_images(["nginx:1.27"]))
        run.assert_not_called()

    @patch.dict(os.environ, ACR_REGISTRY="registry.cn-beijing.aliyuncs.com",
                ACR_NAMESPACE="example", ACR_USERNAME="test", ACR_PASSWORD="dummy")
    @patch("subprocess.run")
    def test_copy_continues_after_failure_and_reports_it(self, run):
        run.side_effect = [subprocess.CompletedProcess([], code) for code in (0, 1, 0)]
        with self.assertRaisesRegex(SystemExit, "nginx:1.27"):
            sync(parse_images(["nginx:1.27", "ghcr.io/org/app:v2 org-app"]))
        login, first, last = run.call_args_list
        self.assertEqual(login.kwargs["input"], "dummy")
        self.assertNotIn("dummy", login.args[0])
        self.assertNotIn("ACR_PASSWORD", first.kwargs["env"])
        args = last.args[0]
        self.assertIn("--all", args)
        self.assertIn("--src-no-creds", args)
        self.assertEqual(args[-2:], [
            "docker://ghcr.io/org/app:v2",
            "docker://registry.cn-beijing.aliyuncs.com/example/org-app:v2",
        ])
        self.assertFalse(Path(args[args.index("--dest-authfile") + 1]).parent.exists())
