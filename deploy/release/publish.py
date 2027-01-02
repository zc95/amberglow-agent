"""Local client for one preconfigured Compose service. No credentials in Git."""

import gzip
import hashlib
import json
import math
import os
import re
import secrets
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from collections import deque
from pathlib import Path


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def text(*args):
    return run(*args, stdout=subprocess.PIPE, text=True).stdout.strip()


def connection(root, key_name):
    # Resolve by absolute checkout, not a repository-supplied IP or key name.
    for profile in (Path.home() / ".config/compose-release").glob("*/client.json"):
        config = json.loads(profile.read_text())
        if Path(config["checkout"]).resolve() == root:
            break
    else:
        return None
    folder = profile.parent
    if key_name == "nginx" and config.get("nginx_sync") is not True:
        return None
    key = folder / key_name
    if any(path.stat().st_mode & 0o077 for path in (folder, profile, key)):
        sys.exit("请将发布配置目录权限设为 700，配置文件和私钥设为 600。")
    ssh = [
        "ssh",
        "-F",
        "/dev/null",
        "-T",
        "-i",
        str(key),
        "-o",
        "BatchMode=yes",
        "-o",
        "IdentitiesOnly=yes",
        "-o",
        "IdentityAgent=none",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "GlobalKnownHostsFile=/dev/null",
        "-o",
        f"UserKnownHostsFile={folder / 'known_hosts'}",
        "-o",
        "ConnectTimeout=10",
        "-o",
        "ServerAliveInterval=20",
        "-o",
        "ServerAliveCountMax=3",
        "--",
        config["target"],
    ]
    return config, ssh


def main():
    os.umask(0o077)
    if len(sys.argv) != 2 or sys.argv[1] not in (
        "status",
        "deploy",
        "deploy-api",
        "deploy-web",
    ):
        sys.exit("使用 make deploy、deploy-web、deploy-api 或 deploy-status")
    root = Path.cwd().resolve()
    access = connection(root, "publish")
    if not access:
        sys.exit("本机未授权此目录发布。请先配置独立的发布密钥和目标主机。")
    config, ssh = access
    if sys.argv[1] != "status":
        commit = text("git", "rev-parse", "--verify", "HEAD")
        if text("git", "status", "--porcelain", "--untracked-files=normal"):
            sys.exit(
                "有未提交或未跟踪的文件，已停止发布。请先核对 git status 并提交要发布的文件。"
            )
    print("检查发布权限与服务状态", flush=True)
    status = text(*ssh, "status")
    print(status, flush=True)
    if sys.argv[1] == "status":
        return
    split = config.get("split")
    if bool(split) != (" 前端 " in status):
        sys.exit("本机与服务器发布模式不一致")
    if not split and sys.argv[1] != "deploy":
        sys.exit("此项目尚未接入独立前后端发布")
    mode = {
        "deploy-web": "web",
        "deploy-api": "api",
        "deploy": "both" if split else "legacy",
    }[sys.argv[1]]
    for name in ("DOCKER_CONFIG", "DOCKER_HOST"):
        if name in config:
            os.environ[name] = config[name]
    if (
        mode != "web"
        and config.get("colima")
        and subprocess.call(
            ["docker", "info"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
    ):
        run("colima", "start", "--profile", config["colima"])
    with tempfile.TemporaryDirectory(prefix="release-src-") as tmp:
        source = Path(tmp).resolve()
        with tempfile.TemporaryFile() as snapshot:
            run(
                "git",
                "-c",
                "tar.umask=0022",
                "archive",
                "--format=tar",
                commit,
                stdout=snapshot,
            )
            snapshot.seek(0)
            run("tar", "-xpf", "-", "-C", tmp, stdin=snapshot)
        if not (source / ".dockerignore").is_file() or (source / ".env").exists():
            sys.exit("请检查提交中的 .dockerignore 和环境文件")
        # Test the exact snapshot being published, then detach local dependencies.
        links = []
        for dependency in config.get("test_links", []):
            if (
                split
                and mode in ("api", "web")
                and (dependency.startswith(split["web"] + "/") != (mode == "web"))
            ):
                continue
            link = source / dependency
            if source not in link.resolve().parents or not (root / dependency).is_dir():
                sys.exit("本机依赖目录无效，请检查发布配置")
            link.symlink_to(root / dependency, target_is_directory=True)
            links.append(link)
        print("检查本地提交", commit[:12], flush=True)
        if mode in ("api", "web"):
            for command in split[mode + "_checks"]:
                run(
                    *command,
                    cwd=source,
                    env={**os.environ, "PYTHONPATH": str(source / "server")},
                )
        else:
            run(*config["test"], cwd=source)
        for link in links:
            link.unlink()
        publish(config, ssh, commit, source, mode)


def image_archive(source, image, archive, split):
    args = []
    if split:
        dockerfile = source / "Dockerfile"
        recipe = dockerfile.read_text()
        if re.search(r"(?im)^FROM .+ AS backend$", recipe):
            args = ["--target", "backend"]
        else:
            # Compatibility with the last combined-only AmberGlow release.
            static = "COPY --from=client /build/dist /srv/static/\nENV STATIC_DIR=/srv/static\n"
            if recipe.count(static) != 1:
                sys.exit("Dockerfile 缺少 backend 构建阶段")
            dockerfile.write_text(recipe.replace(static, ""))
    print("构建 Linux 镜像", image.split(":")[-1], flush=True)
    run(
        "docker",
        "buildx",
        "build",
        "--platform",
        "linux/amd64",
        "--provenance=false",
        "--load",
        *args,
        "-t",
        image,
        str(source),
    )
    with (
        gzip.open(archive, "wb", compresslevel=1) as data,
        subprocess.Popen(
            ["docker", "image", "save", "--platform", "linux/amd64", image],
            stdout=subprocess.PIPE,
        ) as proc,
    ):
        shutil.copyfileobj(proc.stdout, data, 1024 * 1024)
        if proc.wait():
            sys.exit("导出失败，未发布")


def web_archive(dist, output):
    if not (dist / "index.html").is_file():
        sys.exit("前端构建缺少 index.html")
    with tarfile.open(output, "w:gz") as tar:
        for entry in sorted(dist.rglob("*")):
            if entry.is_symlink():
                sys.exit("前端文件不能包含符号链接")
            if entry.is_file():
                tar.add(entry, arcname=str(entry.relative_to(dist)), recursive=False)


def duration(seconds):
    minutes, seconds = divmod(math.ceil(seconds), 60)
    return f"{minutes:02d}:{seconds:02d}"


def upload_line(sent, size, rate, idle):
    filled = 14 * sent // size
    bar = "#" * filled + "-" * (14 - filled)
    mib = 1024**2
    line = (
        f"上传 [{bar}] {100 * sent // size:3d}% {sent / mib:.2f}/{size / mib:.2f} MiB"
    )
    if sent == size:
        return line
    if idle >= 5:
        return f"{line}  {int(idle)} 秒无进展，等待传输"
    if not rate:
        return f"{line}  估算中…"
    speed = f"{rate / mib:.2f} MiB/s" if rate >= mib else f"{rate / 1024:.0f} KiB/s"
    return f"{line}  {speed}  预计剩余 {duration((size - sent) / rate)}"


def upload(command, data, size):
    # SSH shares the file offset. This measures bytes read locally, not a remote ACK.
    tty = sys.stdout.isatty()
    last_move = last_print = time.monotonic()
    samples = deque([(last_move, 0)])
    sent = 0
    print(f"正在上传发布包，共 {size / 1024**2:.2f} MiB", flush=True)
    with subprocess.Popen(command, stdin=data) as proc:
        while sent < size:
            try:
                proc.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                pass
            now = time.monotonic()
            position = os.lseek(data.fileno(), 0, os.SEEK_CUR)
            if position != sent:
                last_move = now
                sent = position
            if proc.returncode:
                raise subprocess.CalledProcessError(proc.returncode, command)
            if proc.returncode == 0 and sent != size:
                sys.exit("上传未完成，请用 make deploy-status 核对运行版本。")
            while len(samples) > 1 and now - samples[1][0] >= 8:
                samples.popleft()
            first_time, first_pos = samples[0]
            rate = (sent - first_pos) / max(now - first_time, 0.001)
            samples.append((now, sent))
            if not tty and sent < size and now - last_print < 10:
                continue
            last_print = now
            line = upload_line(sent, size, rate, now - last_move)
            print(
                ("\r\033[K" if tty else "") + line,
                end="\r" if tty and sent < size else "\n",
                flush=True,
            )
        if proc.poll() is None:
            print("本机已发送完毕，等待服务器校验和发布结果…", flush=True)
        waiting = time.monotonic()
        while proc.poll() is None:
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                print(
                    f"等待服务器返回发布结果，已等待 {duration(time.monotonic() - waiting)}",
                    flush=True,
                )
        if proc.returncode:
            raise subprocess.CalledProcessError(proc.returncode, command)


def publish(config, ssh, commit, source, mode):
    revision = commit[:12] + "-" + secrets.token_hex(4)
    if not re.fullmatch(r"[0-9a-f]{12,64}-[0-9a-f]{8}", revision):
        sys.exit("无法识别版本号")
    with tempfile.TemporaryDirectory(prefix="compose-publish-") as tmp:
        archive = Path(tmp) / "payload"
        web = Path(tmp) / "web.tar.gz"
        suffix = ""
        action = "publish" if mode == "legacy" else "publish-" + mode
        if mode in ("web", "both"):
            web_archive(source / config["split"]["web"] / "dist", web)
        if mode == "web":
            archive = web
        else:
            image_archive(
                source,
                config["repository"] + ":" + revision,
                archive,
                config.get("split"),
            )
            if mode == "both":
                # A single checksummed upload and server lock for the pair.
                suffix = f" {web.stat().st_size}"
                with archive.open("ab") as dest, web.open("rb") as data:
                    shutil.copyfileobj(data, dest)
        size = archive.stat().st_size
        digest = hashlib.sha256()
        with archive.open("rb") as data:
            for chunk in iter(lambda: data.read(1024 * 1024), b""):
                digest.update(chunk)
            data.seek(0)
            command = f"{action} {revision} {size} {digest.hexdigest()}{suffix}"
            upload([*ssh, command], data, size)
    print("发布成功", revision)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as exc:
        if exc.returncode == 255:
            sys.exit(
                "SSH 连接失败，请检查网络、来源 IP 白名单和本机密钥。用 make deploy-status 确认当前版本。"
            )
        sys.exit(f"步骤 {exc.cmd[0]} 失败，退出码 {exc.returncode}。请查看上方输出。")
