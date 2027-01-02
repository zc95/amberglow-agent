"""Offline tests for the publish boundary and rollback. No SSH or daemon required."""

import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import publish
import receive


class UploadTests(unittest.TestCase):
    def test_progress_and_stall(self):
        mib = 1024**2
        line = publish.upload_line(mib, 32 * mib, mib / 2, 0)
        self.assertIn("3%", line)
        self.assertIn("512 KiB/s", line)
        self.assertIn("预计剩余 01:02", line)
        self.assertIn("估算中", publish.upload_line(0, mib, 0, 0))
        self.assertIn("无进展", publish.upload_line(1, mib, 100, 6))
        self.assertNotIn("100%", publish.upload_line(mib - 1, mib, mib, 0))

    def test_upload_preserves_bytes_and_waits_for_confirmation(self):
        payload = bytes(range(256)) * 4096
        digest = hashlib.sha256(payload).hexdigest()
        reader = (
            "import sys, hashlib, time; data=sys.stdin.buffer; "
            "first=data.read(524288); time.sleep(0.7); "
            "assert hashlib.sha256(first+data.read()).hexdigest()==sys.argv[1]; "
            "time.sleep(0.7)"
        )
        with (
            tempfile.TemporaryFile() as data,
            patch("sys.stdout", new_callable=io.StringIO) as output,
            patch.object(output, "isatty", return_value=True),
        ):
            data.write(payload)
            data.seek(0)
            publish.upload([sys.executable, "-c", reader, digest], data, len(payload))
        log = output.getvalue()
        self.assertIn("50%", log)
        self.assertIn("预计剩余", log)
        self.assertLess(log.index("100%"), log.index("等待服务器"))

    def test_transport_failure_is_not_success(self):
        for script, error in [
            ("raise SystemExit(255)", subprocess.CalledProcessError),
            ("pass", SystemExit),
            (
                "import sys; sys.stdin.buffer.read(); raise SystemExit(1)",
                subprocess.CalledProcessError,
            ),
        ]:
            with (
                self.subTest(script=script),
                tempfile.TemporaryFile() as data,
                patch("sys.stdout", new_callable=io.StringIO) as output,
                self.assertRaises(error),
            ):
                data.write(b"test")
                data.seek(0)
                publish.upload([sys.executable, "-c", script], data, 4)
            self.assertNotIn("发布成功", output.getvalue())


class ReleaseTests(unittest.TestCase):
    def test_single_image_docker_and_oci_archives(self):
        for media_type in (
            "application/vnd.docker.distribution.manifest.v2+json",
            "application/vnd.oci.image.manifest.v1+json",
        ):
            manifest = {
                "mediaType": media_type,
                "annotations": {
                    "io.containerd.image.name": "docker.io/library/demo:next",
                    "org.opencontainers.image.ref.name": "next",
                },
            }
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "image.tar.gz"
                with tarfile.open(path, "w:gz") as tar:
                    for name, doc in {
                        "index.json": {"manifests": [manifest]},
                        "oci-layout": {"imageLayoutVersion": "1.0.0"},
                        "manifest.json": [{"RepoTags": ["demo:next"]}],
                    }.items():
                        data = json.dumps(doc).encode()
                        info = tarfile.TarInfo(name)
                        info.size = len(data)
                        tar.addfile(info, io.BytesIO(data))
                receive.validate_image(path, "demo:next")
                with self.assertRaises(ValueError):
                    receive.validate_image(path, "another:next")

    def test_reject_other_commands(self):
        for command in ("", "pwd", "status --verbose", "publish invalid"):
            with (
                self.subTest(command=command),
                patch.dict(os.environ, SSH_ORIGINAL_COMMAND=command),
                self.assertRaisesRegex(ValueError, "仅允许"),
            ):
                receive.main()

    def test_transfer_requires_exact_size_and_digest(self):
        payload = b"example"
        digest = hashlib.sha256(payload).hexdigest()
        for data in (payload[:-1], payload + b"!", b"changed"):
            with tempfile.TemporaryDirectory() as tmp, self.assertRaises(ValueError):
                receive.upload(
                    Path(tmp) / "tmp", len(payload), digest, io.BytesIO(data)
                )

    def test_ambiguous_target_rejected(self):
        with self.assertRaises(ValueError):
            receive.update_yaml(
                "  image: demo:a\n  image: demo:a\n", "demo:a", "demo:b"
            )

    def test_failed_activation_restores_exact_previous_config(self):
        original = "services:\n  app:\n    image: demo:old\n    environment:\n      APP_REVISION: old\n"
        config = {"repository": "demo", "prepare": "backup"}
        with (
            patch.object(receive, "health", return_value="demo:old"),
            patch.object(Path, "read_text", return_value=original),
            patch.object(receive, "validate_image"),
            patch.object(receive, "run", return_value="linux/amd64"),
            patch.object(
                receive, "activate", side_effect=[ValueError(), None]
            ) as activate,
            self.assertRaisesRegex(RuntimeError, "已恢复"),
        ):
            receive.release(config, Path("sample.tar.gz"), "demo:new")
        self.assertEqual(activate.call_count, 2)
        activate.assert_called_with(config, original, "demo:old")

    def test_migration_stops_before_activation(self):
        with (
            patch.object(receive, "health", return_value="demo:old"),
            patch.object(Path, "read_text", return_value="  image: demo:old\n"),
            patch.object(receive, "validate_image"),
            patch.object(
                receive,
                "run",
                side_effect=[
                    "",
                    "linux/amd64",
                    subprocess.CalledProcessError(12, "prepare"),
                ],
            ),
            patch.object(receive, "activate") as activate,
            self.assertRaisesRegex(RuntimeError, "迁移"),
        ):
            receive.release({"prepare": "backup"}, Path("sample.tar.gz"), "demo:new")
        activate.assert_not_called()

    def test_checkout_without_credentials_stops_before_network(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(Path, "home", return_value=Path(tmp)),
            patch.object(publish, "run") as run,
        ):
            for target in ("deploy", "deploy-web", "deploy-api", "status"):
                with (
                    patch.object(publish.sys, "argv", ["publish.py", target]),
                    self.assertRaisesRegex(SystemExit, "未授权"),
                ):
                    publish.main()
            run.assert_not_called()

    def test_uncommitted_work_stops_before_network(self):
        with (
            patch.object(publish, "connection", return_value=({}, ["ssh"])),
            patch.object(publish, "text", side_effect=["commit", "?? new.py"]) as text,
            patch.object(publish.sys, "argv", ["publish.py", "deploy-web"]),
            self.assertRaisesRegex(SystemExit, "未提交"),
        ):
            publish.main()
        self.assertEqual([c.args[0] for c in text.call_args_list], ["git", "git"])

    def test_cleanup_excludes_rollback_running_and_other_projects(self):
        current, previous, used, stale = [
            "demo:" + c * 12 + "-12345678" for c in "abcd"
        ]
        tags = [
            current,
            previous,
            used,
            stale,
            "demo:rollback",
            "demo:stable",
            stale.replace("demo", "other"),
        ]
        with patch.object(
            receive, "run", side_effect=["\n".join(tags), used, ""]
        ) as run:
            receive.prune_images("demo", current, previous)
            self.assertEqual(run.call_count, 3)
            run.assert_called_with("docker", "image", "rm", stale)

    def test_only_split_protocol_is_accepted(self):
        suffix = " abcdef123456-12345678 9 " + "a" * 64
        self.assertIsNone(receive.COMMAND.fullmatch("publish" + suffix))
        for name in ("publish-api", "publish-web", "publish-both"):
            self.assertIsNotNone(receive.COMMAND.fullmatch(name + suffix))
        self.assertEqual(receive.web_size("publish-api", 9, None), 0)
        self.assertEqual(receive.web_size("publish-web", 9, None), 9)

    def test_deploy_requires_split_on_both_sides(self):
        for config, status in (({}, "服务健康 api 前端 web"), ({"split": {"web": "apps/web"}}, "服务健康 api")):
            with (
                patch.object(publish, "connection", return_value=(config, ["ssh"])),
                patch.object(publish, "text", side_effect=["commit", "", status]),
                patch.object(publish.sys, "argv", ["publish.py", "deploy"]),
                patch.object(publish, "publish") as send,
                self.assertRaisesRegex(SystemExit, "分离发布"),
            ):
                publish.main()
            send.assert_not_called()

    def test_missing_backend_stage_aborts_without_editing_recipe(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp)
            recipe = source / "Dockerfile"
            contents = "FROM python\nCOPY --from=client /build/dist /srv/static/\nENV STATIC_DIR=/srv/static\n"
            recipe.write_text(contents)
            with patch.object(publish, "run") as run, self.assertRaisesRegex(SystemExit, "backend"):
                publish.image_archive(source, "demo:test", source / "payload")
            run.assert_not_called()
            self.assertEqual(recipe.read_text(), contents)

    def test_package_boundaries(self):
        for action, tail in (
            ("publish-api", "4"),
            ("publish-both", None),
            ("publish-both", "9"),
            ("publish", None),
        ):
            with self.assertRaises(ValueError):
                receive.web_size(action, 9, tail)
        with tempfile.TemporaryDirectory() as tmp:
            payload = Path(tmp) / "payload"
            payload.write_bytes(b"imageweb")
            web = receive.split_archive(
                payload, receive.web_size("publish-both", 8, "3")
            )
            self.assertEqual(web.read_bytes(), b"web")
            self.assertEqual(payload.read_bytes(), b"image")

    def test_frontend_archive_and_missing_assets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dist = root / "dist"
            assets = dist / "assets"
            assets.mkdir(parents=True)
            (dist / "index.html").write_text('<script src="/assets/test.js"></script>')
            archive = root / "web.tar.gz"
            rev = "a" * 12 + "-12345678"
            publish.web_archive(dist, archive)
            with self.assertRaisesRegex(ValueError, "缺失"):
                receive.stage_web(root, archive, rev)
            (assets / "test.js").write_text("ok")
            publish.web_archive(dist, archive)
            receive.stage_web(root, archive, rev)
            self.assertEqual((root / rev / "assets/test.js").read_text(), "ok")

    def test_frontend_rejects_links_and_unexpected_paths(self):
        for name, kind in [
            ("assets/link", tarfile.SYMTYPE),
            ("assets/file", tarfile.LNKTYPE),
            ("assets/../escape", tarfile.REGTYPE),
            (".env", tarfile.REGTYPE),
            ("/file", tarfile.REGTYPE),
        ]:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                archive = root / "web.tar.gz"
                with tarfile.open(archive, "w:gz") as tar:
                    info = tarfile.TarInfo(name)
                    info.type = kind
                    tar.addfile(info)
                with self.assertRaisesRegex(ValueError, "非法"):
                    receive.stage_web(root, archive, "a" * 12 + "-12345678")

    def test_frontend_check_failure_restores_both_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "current").symlink_to("old")
            (root / "previous").symlink_to("older")
            config = {"web_root": tmp}
            with (
                patch.object(
                    receive, "verify_web", side_effect=[ValueError("asset"), "old"]
                ),
                self.assertRaisesRegex(ValueError, "asset"),
            ):
                receive.switch_web(config, "new")
            self.assertEqual(os.readlink(root / "current"), "old")
            self.assertEqual(os.readlink(root / "previous"), "older")
            with patch.object(receive, "verify_web", return_value="new"):
                receive.switch_web(config, "new")
            self.assertEqual(os.readlink(root / "current"), "new")
            self.assertEqual(os.readlink(root / "previous"), "old")

    def test_combined_frontend_failure_reverts_backend(self):
        original = "  image: demo:old\n"
        config = {"repository": "demo", "prepare": "backup"}
        with (
            patch.object(receive, "health", return_value="demo:old"),
            patch.object(Path, "read_text", return_value=original),
            patch.object(receive, "validate_image"),
            patch.object(receive, "run", return_value="linux/amd64"),
            patch.object(receive, "activate") as activate,
            patch.object(receive, "switch_web", side_effect=ValueError()),
            patch.object(receive, "verify_web") as verify,
            self.assertRaisesRegex(RuntimeError, "已恢复"),
        ):
            receive.release(config, Path("image"), "demo:new", "new")
        self.assertEqual(activate.call_count, 2)
        activate.assert_called_with(config, original, "demo:old")
        verify.assert_called_once_with(config)


if __name__ == "__main__":
    unittest.main()
