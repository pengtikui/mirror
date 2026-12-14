import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from mirror import parse_images, resolve_source, sync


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


class ManifestTests(unittest.TestCase):
    source = "docker.io/postgis/postgis:18-3.7-alpine"
    image = {"digest": "sha256:" + "a" * 64, "platform": {"os": "linux", "architecture": "amd64"}}
    attestation = {
        "digest": "sha256:" + "b" * 64,
        "platform": {"os": "unknown", "architecture": "unknown"},
        "annotations": {
            "vnd.docker.reference.type": "attestation-manifest",
            "vnd.docker.reference.digest": image["digest"],
        },
    }

    @patch.dict(os.environ, ACR_REGISTRY="registry.cn-beijing.aliyuncs.com",
                ACR_NAMESPACE="example", ACR_USERNAME="test", ACR_PASSWORD="dummy")
    @patch("subprocess.run")
    def test_copy_only_platform_by_digest_to_original_tag(self, run):
        index = {"manifests": [self.attestation, self.image]}
        proof = {"config": {"mediaType": "application/vnd.oci.empty.v1+json"}}
        run.side_effect = [
            subprocess.CompletedProcess([], 0),
            subprocess.CompletedProcess([], 0, json.dumps(index)),
            subprocess.CompletedProcess([], 0, json.dumps(proof)),
            subprocess.CompletedProcess([], 0),
        ]
        sync(parse_images([self.source]))
        _, inspect, check, copy = run.call_args_list
        self.assertIn("--no-creds", inspect.args[0])
        self.assertNotIn("ACR_PASSWORD", check.kwargs["env"])
        self.assertEqual(check.args[0][-1],
                         "docker://docker.io/postgis/postgis@" + self.attestation["digest"])
        self.assertEqual(copy.args[0][-2:], [
            "docker://docker.io/postgis/postgis@" + self.image["digest"],
            "docker://registry.cn-beijing.aliyuncs.com/example/postgis:18-3.7-alpine",
        ])

    @patch("mirror.inspect_manifest")
    def test_preserve_multi_platform_and_unrecognized_entries(self, inspect):
        arm = {"digest": "sha256:" + "c" * 64, "platform": {"os": "linux", "architecture": "arm64"}}
        other = dict(self.attestation, annotations={})
        labeled_arm = dict(self.attestation, platform=arm["platform"])
        for entries in ([self.image, arm, self.attestation], [self.image, other],
                        [self.image, labeled_arm], [arm, self.attestation], [self.attestation], []):
            with self.subTest(entries=entries):
                inspect.return_value = {"manifests": entries}
                self.assertEqual(resolve_source(self.source, {}), self.source)

    @patch("mirror.inspect_manifest")
    def test_preserve_compatible_attestation(self, inspect):
        inspect.side_effect = [
            {"manifests": [self.image, self.attestation]},
            {"config": {"mediaType": "application/vnd.oci.image.config.v1+json"}},
        ]
        self.assertEqual(resolve_source(self.source, {}), self.source)


class SyncTests(unittest.TestCase):
    @patch.dict(os.environ, {}, clear=True)
    @patch("subprocess.run")
    def test_missing_configuration(self, run):
        with self.assertRaisesRegex(ValueError, "ACR_PASSWORD"):
            sync(parse_images(["nginx:1.27"]))
        run.assert_not_called()

    @patch.dict(os.environ, ACR_REGISTRY="registry.cn-beijing.aliyuncs.com",
                ACR_NAMESPACE="example", ACR_USERNAME="test", ACR_PASSWORD="dummy")
    @patch("mirror.inspect_manifest", side_effect=[subprocess.CalledProcessError(1, "inspect"), {}])
    @patch("subprocess.run")
    def test_copy_continues_after_failure_and_reports_it(self, run, inspect):
        run.side_effect = [subprocess.CompletedProcess([], code) for code in (0, 1, 0)]
        with self.assertRaisesRegex(SystemExit, "nginx:1.27"):
            sync(parse_images(["nginx:1.27", "ghcr.io/org/app:v2 org-app"]))
        login, first, last = run.call_args_list
        self.assertEqual(login.kwargs["input"], "dummy")
        self.assertNotIn("dummy", login.args[0])
        self.assertNotIn("ACR_PASSWORD", first.kwargs["env"])
        self.assertEqual(first.args[0][-2], "docker://docker.io/library/nginx:1.27")
        args = last.args[0]
        self.assertIn("--all", args)
        self.assertIn("--src-no-creds", args)
        self.assertEqual(args[-2:], [
            "docker://ghcr.io/org/app:v2",
            "docker://registry.cn-beijing.aliyuncs.com/example/org-app:v2",
        ])
        self.assertFalse(Path(args[args.index("--dest-authfile") + 1]).parent.exists())
