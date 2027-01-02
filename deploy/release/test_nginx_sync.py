"""Offline coverage for the Nginx release protocol. Never use a real profile."""

import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import call, patch

import nginx_sync as sync
import publish

ROOT = Path(__file__).resolve().parents[2]
LOCAL = (ROOT / "deploy/nginx.conf").read_text()
BASE = "http://127.0.0.1:8080"


class NginxTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "site.conf"
        self.old = sync.parse(LOCAL)
        self.new = dict(
            self.old, chat_active=19 if self.old["chat_active"] != 19 else 20
        )
        self.source = LOCAL + "\n" + sync.MARKER.format(sync.version(self.old)) + "\n"
        self.path.write_text(self.source)

    def test_managed_fields_only(self):
        other = {key: n for n, key in enumerate(sync.RULES, 1)}
        candidate = sync.render(self.source, other)
        self.assertEqual(sync.parse(candidate), other)
        self.assertEqual(sync.render(candidate, self.old), self.source)
        self.assertIn("proxy_buffering off;", candidate)
        self.assertIn("client_max_body_size 16k;", candidate)

    def test_reject_invalid_values_and_extra_fields(self):
        for bad in (True, 1.5, "1; include file;", 0, -1, 65536, None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                sync.render(self.source, dict(self.old, api_burst=bad))
        for bad in ({}, [], dict(self.old, listen=80)):
            with self.assertRaises(ValueError):
                sync.validate(bad)

    def test_reject_template_drift(self):
        for bad in (
            LOCAL,
            self.source * 2,
            self.source.replace("16k", "32k"),
            self.source.replace("ag_questions", "other"),
        ):
            with self.assertRaises(ValueError):
                sync.render(bad, self.new)

    @patch("nginx_sync.command")
    @patch("nginx_sync.verify")
    def test_idempotent_and_backup(self, verify, command):
        self.assertEqual(sync.update(self.path, BASE, self.new), self.new)
        self.assertEqual(sync.update(self.path, BASE, self.new), self.new)
        self.assertEqual(sync.update(self.path, BASE), self.new)
        self.assertEqual(self.path.with_suffix(".conf.bak").read_text(), self.source)
        self.assertEqual(
            command.call_args_list,
            [call("nginx", "-t"), call("systemctl", "reload", "nginx")],
        )
        self.assertEqual(
            verify.call_args_list, [call(BASE, self.old)] + [call(BASE, self.new)] * 3
        )

    def test_rollback_each_stage(self):
        error = subprocess.CalledProcessError(1, "nginx")
        for fail in ("syntax", "reload", "probe"):
            with (
                self.subTest(fail=fail),
                patch("nginx_sync.command") as cmd,
                patch("nginx_sync.verify") as verify,
            ):
                if fail == "probe":
                    verify.side_effect = [None, RuntimeError(), None]
                else:
                    cmd.side_effect = ([None] if fail == "reload" else []) + [
                        error,
                        None,
                        None,
                    ]
                with self.assertRaisesRegex(RuntimeError, "已恢复"):
                    sync.update(self.path, BASE, self.new)
                self.assertEqual(self.path.read_text(), self.source)
                self.assertEqual(verify.call_args, call(BASE, self.old))
                self.assertEqual(cmd.call_count, 2 if fail == "syntax" else 4)

    @patch("nginx_sync.command", side_effect=OSError())
    @patch("nginx_sync.verify")
    def test_failed_rollback_is_explicit(self, _verify, _cmd):
        with self.assertRaisesRegex(RuntimeError, "回退未能确认"):
            sync.update(self.path, BASE, self.new)

    @patch("nginx_sync.time.sleep")
    @patch("nginx_sync.command")
    def test_probe_requires_both_version_and_health(self, cmd, _sleep):
        cmd.side_effect = [
            b"stale",
            ("ag-limits-" + sync.version(self.old)).encode(),
            b'{"ok":false}',
        ] * 10
        with self.assertRaises(RuntimeError):
            sync.verify(BASE, self.old)

    def test_receiver_rejects_unknown_commands_and_external_targets(self):
        for request, base in [
            ("limits-status extra", BASE),
            ("limits-apply", "https://example.org"),
        ]:
            with (
                patch.dict(os.environ, SSH_ORIGINAL_COMMAND=request),
                self.assertRaises(ValueError),
            ):
                sync.receive(self.path, base, self.path.parent / "lock")

    @patch("sys.stdout", new_callable=io.StringIO)
    @patch("subprocess.run")
    def test_publish_profile_does_not_authorize_limits(self, run, output):
        folder = self.path.parent / ".config/compose-release/test"
        folder.mkdir(parents=True)
        (folder / "client.json").write_text(json.dumps({"checkout": str(ROOT)}))
        with patch.object(Path, "home", return_value=self.path.parent):
            sync.client("nginx-status")
            with self.assertRaises(SystemExit):
                sync.client("deploy-nginx")
        run.assert_not_called()
        self.assertIn("未接入", output.getvalue())

    @patch("sys.stdout", new_callable=io.StringIO)
    @patch("subprocess.run")
    @patch.object(publish, "connection", return_value=({}, ["ssh", "example"]))
    def test_payload_is_numeric_only(self, connection, run, _output):
        run.return_value.stdout = json.dumps(self.old).encode()
        sync.client("deploy-nginx")
        connection.assert_called_once_with(ROOT, "nginx")
        self.assertEqual(run.call_args.args[0], ["ssh", "example", "limits-apply"])
        self.assertEqual(json.loads(run.call_args.kwargs["input"]), self.old)
        sync.client("nginx-status")
        self.assertEqual(run.call_args.args[0][-1], "limits-status")
        self.assertEqual(run.call_args.kwargs["input"], b"")
