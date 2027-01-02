"""Forced SSH command. Install as a root-owned file outside the application."""

import fcntl
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

MAX_UPLOAD = 750 * 1024**2
REV = re.compile(r"[a-f0-9]{12,64}-[a-f0-9]{8}")
COMMAND = re.compile(
    r"(publish-(?:web|api|both)) ([a-f0-9]{12,64}-[a-f0-9]{8}) ([1-9][0-9]{0,9}) ([a-f0-9]{64})(?: ([1-9][0-9]{0,8}))?"
)
COMPOSE = ("docker", "compose", "-f", "compose.yaml")


def check(ok, message):
    if not ok:
        raise ValueError(message)


def run(*args, timeout=150):
    # Do not send server command output, environment or logs to a publish key.
    return subprocess.run(
        args,
        check=True,
        timeout=timeout,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    ).stdout.strip()


def validate_image(archive, image):
    """Accept one named Docker or OCI image from docker save --platform. Never extract paths."""
    seen = set()
    total = 0
    with tarfile.open(archive, "r|gz") as tar:
        for obj in tar:
            name = obj.name
            if obj.isdir() and name in ("blobs", "blobs/sha256"):
                continue
            check(obj.isfile() and name not in seen, "无效的镜像文件")
            seen.add(name)
            total += obj.size
            check(total <= 3 * 1024**3 and len(seen) <= 512, "镜像过大")
            if re.fullmatch("blobs/sha256/[0-9a-f]{64}", name):
                continue
            check(
                name in ("index.json", "manifest.json", "oci-layout")
                and obj.size < 1024**2,
                "镜像格式不支持",
            )
            meta = json.load(tar.extractfile(obj))
            if name == "manifest.json":
                check(len(meta) == 1 and meta[0]["RepoTags"] == [image], "镜像标签错误")
            if name == "index.json":
                (manifest,) = meta["manifests"]
                tags = manifest["annotations"]
                check(
                    tags["io.containerd.image.name"] == "docker.io/library/" + image
                    and tags["org.opencontainers.image.ref.name"] == image.split(":")[1]
                    and manifest["mediaType"]
                    in {
                        "application/vnd.oci.image.manifest.v1+json",
                        "application/vnd.docker.distribution.manifest.v2+json",
                    },
                    "禁止载入其他镜像",
                )
    check({"index.json", "manifest.json", "oci-layout"} <= seen, "缺少镜像清单")


def upload(path, size, digest, source):
    check(0 < size <= MAX_UPLOAD, "发布包超过限制")
    sha = hashlib.sha256()
    with path.open("xb") as out:
        while size:
            data = source.read(min(size, 1024 * 1024))
            check(data, "传输中断")
            out.write(data)
            sha.update(data)
            size -= len(data)
    check(sha.hexdigest() == digest and not source.read(1), "发布包校验失败")


def health(config):
    service = config["service"]
    cid = run(*COMPOSE, "ps", "-q", service)
    check(cid, "容器未运行")
    image = run("docker", "inspect", "--format", "{{.Config.Image}}", cid)
    check(image.startswith(config["repository"] + ":"), "当前镜像与配置不符")
    for url in config["health"]:
        run(
            "curl", "--noproxy", "*", "-fsS", "--max-time", "25", "-o", "/dev/null", url
        )
    return image


def update_yaml(original, old, image):
    # Only an existing pinned image and its optional version marker may change.
    changed, count = re.subn(
        r"(?m)^( +image: +)" + re.escape(old) + "$", lambda m: m[1] + image, original
    )
    check(count == 1, "Compose 镜像必须唯一且与运行版本一致")
    return re.sub(
        r"(?m)^( +APP_REVISION: +).+$", lambda m: m[1] + image.split(":")[1], changed
    )


def activate(config, content, expected):
    with tempfile.NamedTemporaryFile(mode="w", dir=".", delete=False) as tmp:
        tmp.write(content)
    os.replace(tmp.name, "compose.yaml")
    run(*COMPOSE, "config", "--quiet")
    run(
        *COMPOSE,
        "up",
        "-d",
        "--no-deps",
        "--pull",
        "never",
        "--no-build",
        "--wait",
        "--wait-timeout",
        "120",
        config["service"],
        timeout=180,
    )
    check(health(config) == expected, "服务版本不匹配")


def web_files(folder):
    index = (folder / "index.html").read_text()
    assets = re.findall(
        r"""(?:src|href)=["']/((?:assets/)[a-zA-Z0-9_.-]+)["']""", index
    )
    check(any(path.endswith(".js") for path in assets), "首页缺少脚本")
    for name in assets:
        check((folder / name).is_file(), "首页引用的文件缺失")
    return ["index.html", *assets]


def stage_web(root, archive, rev):
    check(REV.fullmatch(rev) and not (root / rev).exists(), "前端版本无效")
    with (
        tempfile.TemporaryDirectory(dir=root) as tmp,
        tarfile.open(archive, "r|gz") as tar,
    ):
        folder = Path(tmp) / "ready"
        folder.mkdir()
        folder.chmod(0o755)
        (folder / "assets").mkdir()
        (folder / "assets").chmod(0o755)
        total = 0
        for n, item in enumerate(tar):
            total += item.size
            check(n < 2048 and 0 <= item.size and total <= 64 * 1024**2, "前端文件过大")
            check(
                item.isreg()
                and re.fullmatch(
                    r"index\.html|[a-zA-Z0-9_-]+\.svg|assets/[a-zA-Z0-9_-][a-zA-Z0-9_.-]*",
                    item.name,
                ),
                "前端文件非法",
            )
            target = folder / item.name
            with target.open("xb") as out:
                shutil.copyfileobj(tar.extractfile(item), out)
            target.chmod(0o644)
        web_files(folder)
        folder.rename(root / rev)


def verify_web(config):
    root = Path(config["web_root"])
    rev = os.readlink(root / "current")
    check(REV.fullmatch(rev), "前端版本异常")
    folder = root / rev
    for name in web_files(folder):
        url = config["web_url"] + "/" + ("" if name == "index.html" else name)
        data = subprocess.check_output(
            ["curl", "--noproxy", "*", "-fsS", "--max-time", "8", url],
            stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        check(data == (folder / name).read_bytes(), "线上前端内容不符")
    return rev


def switch_web(config, rev):
    root = Path(config["web_root"])
    current, previous = root / "current", root / "previous"
    old, older = os.readlink(current), os.readlink(previous)
    with tempfile.TemporaryDirectory(dir=root) as tmp:

        def point(link, target):
            staged = Path(tmp) / "link"
            staged.symlink_to(target)
            staged.replace(link)

        try:
            point(previous, old)
            point(current, rev)
            check(verify_web(config) == rev, "前端版本不符")
        except (OSError, ValueError, subprocess.SubprocessError):
            point(current, old)
            point(previous, older)
            verify_web(config)
            raise
    if older not in (old, rev) and REV.fullmatch(older):
        shutil.rmtree(root / older, ignore_errors=True)


def web_size(action, size, tail):
    check(action in ("publish-web", "publish-api", "publish-both"), "发布协议不匹配")
    check((action == "publish-both") == bool(tail), "发布包参数错误")
    length = size if action == "publish-web" else int(tail or 0)
    check(length <= 32 * 1024**2 and (not tail or length < size), "前端包大小错误")
    return length


def split_archive(archive, length):
    web = archive.with_name("web.tar.gz")
    with archive.open("r+b") as stream:
        end = stream.seek(-length, os.SEEK_END)
        web.write_bytes(stream.read(length))
        stream.truncate(end)
    return web


def prune_images(repository, current, previous):
    """Only our release tags. Never force-remove an image or touch another project."""
    try:
        tags = run(
            "docker", "image", "ls", "--format", "{{.Repository}}:{{.Tag}}", repository
        )
        used = set(run("docker", "ps", "-a", "--format", "{{.Image}}").splitlines())
        for tag in set(tags.splitlines()) - used - {current, previous}:
            prefix = repository + ":"
            if tag.startswith(prefix) and REV.fullmatch(tag[len(prefix) :]):
                run("docker", "image", "rm", tag)
    except (OSError, subprocess.SubprocessError):
        print("旧镜像清理未完成，请检查磁盘空间", flush=True)


def release(config, archive, image, web_revision=None):
    old = health(config)
    original = Path("compose.yaml").read_text()
    check(old != image, "该版本已部署")
    changed = update_yaml(original, old, image)
    validate_image(archive, image)
    run("docker", "load", "-q", "-i", str(archive), timeout=300)
    platform = run(
        "docker", "image", "inspect", "--format", "{{.Os}}/{{.Architecture}}", image
    )
    check(platform == "linux/amd64", "镜像架构不匹配")
    print("镜像校验通过，正在执行发布前检查和独立备份", flush=True)
    try:
        run(config["prepare"], image, timeout=900)
    except subprocess.CalledProcessError as error:
        if error.returncode == 12:
            raise RuntimeError(
                "数据库迁移发生变化，请另行安排迁移，未切换服务"
            ) from error
        raise RuntimeError("发布前检查或备份失败，未切换服务") from error
    run("docker", "tag", old, config["repository"] + ":rollback")
    print("备份完成，正在更新应用", flush=True)
    try:
        activate(config, changed, image)
        if web_revision:
            switch_web(config, web_revision)
    except (OSError, subprocess.SubprocessError, ValueError) as failure:
        try:
            activate(config, original, old)
            if web_revision:
                verify_web(config)
        except (OSError, subprocess.SubprocessError, ValueError):
            raise RuntimeError("回退未通过检查，请通过云控制台处理") from failure
        raise RuntimeError("新版本未通过检查，已恢复并验证旧版本") from failure
    print("健康检查通过", image, flush=True)
    prune_images(config["repository"], image, old)


def timeout_upload(_signal, _frame):
    raise TimeoutError("上传超时")


def main():
    os.umask(0o077)
    requested = os.environ.get("SSH_ORIGINAL_COMMAND", "")
    match = COMMAND.fullmatch(requested)
    check(requested == "status" or match, "此密钥仅允许发布和查看状态")
    config = json.loads(Path(sys.argv[1]).read_text())
    check(config.get("web_root"), "未配置独立前端目录")
    os.chdir(config["directory"])
    if requested == "status":
        print(
            "服务健康",
            health(config),
            "前端 " + verify_web(config),
        )
        return
    action, rev, size, checksum, tail = match.groups()
    length = web_size(action, int(size), tail)
    image = config["repository"] + ":" + rev
    with (
        open(".publish.lock", "a") as lock,
        tempfile.TemporaryDirectory(dir=Path.cwd()) as stage,
    ):
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        check(shutil.disk_usage(".").free > int(size) + 3 * 1024**3, "可用空间不足")
        archive = Path(stage) / "image.tar.gz"
        signal.signal(signal.SIGALRM, timeout_upload)
        signal.alarm(1200)
        upload(archive, int(size), checksum, sys.stdin.buffer)
        signal.alarm(0)
        # The client can disconnect during a restart. Finish the switch or rollback.
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        if length:
            web = split_archive(archive, length) if tail else archive
            root = Path(config["web_root"])
            stage_web(root, web, rev)
            try:
                if tail:
                    release(config, archive, image, rev)
                else:
                    switch_web(config, rev)
            finally:
                if os.readlink(root / "current") != rev:
                    shutil.rmtree(root / rev, ignore_errors=True)
            print("前端检查通过", rev, flush=True)
        else:
            release(config, archive, image)


if __name__ == "__main__":
    try:
        main()
    except BlockingIOError:
        sys.exit("已有发布正在进行")
    except (ValueError, RuntimeError) as error:
        sys.exit(str(error))
    except (
        OSError,
        subprocess.SubprocessError,
        KeyError,
        TypeError,
        tarfile.TarError,
    ) as error:
        sys.exit("发布检查失败，请从控制台检查服务状态 " + type(error).__name__)
