"""Sync five numbers only. The host owns all Nginx directives and paths."""

import fcntl
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# One literal directive per field. Reject missing, duplicated and malformed lines.
RULES = {
    "chat_per_min": "limit_req_zone $ag_chat_ip zone=ag_questions:1m rate={}r/m;",
    "api_per_sec": "limit_req_zone $ag_api_ip zone=ag_requests:1m rate={}r/s;",
    "chat_burst": "limit_req zone=ag_questions burst={} nodelay;",
    "api_burst": "limit_req zone=ag_requests burst={} nodelay;",
    "chat_active": "limit_conn ag_chat_active {};",
}
MARKER = 'return 200 "ag-limits-{}";'


def validate(values):
    if not isinstance(values, dict) or values.keys() != RULES.keys():
        raise ValueError("限流字段不匹配")
    for name, value in values.items():
        if type(value) is not int or not 1 <= value <= 65535:
            raise ValueError(f"{name} 必须为 1 到 65535 的整数")
    return values


def parse(source):
    result = {}
    for key, template in RULES.items():
        prefix, suffix = template.split("{}")
        pattern = re.escape(prefix) + r"([1-9][0-9]{0,4})" + re.escape(suffix)
        matches = re.findall(r"^[ \t]*" + pattern + r"[ \t]*$", source, re.MULTILINE)
        if len(matches) != 1:
            raise ValueError(f"请检查 {key} 指令的格式和数量")
        result[key] = int(matches[0])
    if (
        len(
            re.findall(r"^[ \t]*client_max_body_size 16k;[ \t]*$", source, re.MULTILINE)
        )
        != 1
    ):
        raise ValueError("请求体上限应与 ChatGuard 一致，保持 16k")
    return validate(result)


def version(values):
    return "-".join(str(values[key]) for key in RULES)


def render(source, values, *, marker=True):
    old = parse(source)
    validate(values)
    changes = [(rule, old[key], values[key]) for key, rule in RULES.items()]
    if marker:
        changes.append((MARKER, version(old), version(values)))
    for template, before, after in changes:
        pattern = r"^([ \t]*)" + re.escape(template.format(before)) + r"([ \t]*)$"
        source, count = re.subn(
            pattern,
            r"\g<1>" + template.format(after) + r"\g<2>",
            source,
            flags=re.MULTILINE,
        )
        if count != 1:
            raise ValueError("站点限流版本标记缺失或与配置不一致")
    return source


def atomic_write(path, content, info):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(content.encode())
            tmp.flush()
            os.fchown(tmp.fileno(), info.st_uid, info.st_gid)
            os.fchmod(tmp.fileno(), info.st_mode & 0o777)
            os.fsync(tmp.fileno())
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def command(*args):
    return subprocess.run(
        args, capture_output=True, check=True, timeout=10
    ).stdout.strip()


def verify(base, values):
    def get(route):
        return command(
            "curl", "--noproxy", "*", "--max-time", "2", "-fsS", base + route
        )

    expected = ("ag-limits-" + version(values)).encode()
    for _ in range(10):
        try:
            if (
                get("/_ag_limits") == expected
                and json.loads(get("/api/health"))["ok"] is True
            ):
                return
        except (subprocess.SubprocessError, ValueError, KeyError, TypeError):
            pass
        time.sleep(0.3)
    raise RuntimeError("无法确认已加载的限流版本或服务健康状态")


def update(path, base, values=None):
    if path.is_symlink() or not path.is_file() or path.suffix != ".conf":
        raise ValueError("需指定站点配置的真实 .conf 文件")
    source = path.read_text()
    old = parse(source)
    candidate = render(source, old if values is None else values)
    verify(base, old)
    if candidate == source:
        return old
    info = path.stat()
    atomic_write(path.with_suffix(".conf.bak"), source, info)
    atomic_write(path, candidate, info)
    reload_started = False
    try:
        command("nginx", "-t")
        reload_started = True
        command("systemctl", "reload", "nginx")
        verify(base, values)
    except Exception as exc:
        try:
            atomic_write(path, source, info)
            command("nginx", "-t")
            if reload_started:
                command("systemctl", "reload", "nginx")
            verify(base, old)
        except Exception as rollback:
            raise RuntimeError("回退未能确认，请立即检查站点与 .conf.bak") from rollback
        raise RuntimeError("应用失败，已恢复并验证原配置") from exc
    return values


def receive(path, base, lock):
    # Paths and loopback URL come exclusively from the administrator's forced command.
    action = os.environ.get("SSH_ORIGINAL_COMMAND")
    if action not in ("limits-status", "limits-apply") or not re.fullmatch(
        r"http://127\.0\.0\.1:[0-9]{1,5}", base
    ):
        raise ValueError("拒绝未知操作或非回环地址")
    values = None
    if action == "limits-apply":
        signal.alarm(10)
        payload = sys.stdin.buffer.read(513)
        signal.alarm(0)
        if len(payload) > 512:
            raise ValueError("请求过大")
        values = validate(json.loads(payload))
    # Do not abandon a reload or rollback if the SSH client disconnects.
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    with Path(lock).open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = update(Path(path), base, values)
    print(json.dumps(result))


def describe(label, v):
    print(
        f"{label}　问答 {v['chat_per_min']} 次/分钟，API {v['api_per_sec']} 次/秒，"
        f"额外突发 {v['chat_burst']}/{v['api_burst']}，问答并发 {v['chat_active']}",
        flush=True,
    )


def client(action):
    from publish import connection

    local = parse(Path("deploy/nginx.conf").read_text())
    describe("本地", local)
    access = connection(Path.cwd().resolve(), "nginx")
    apply = action == "deploy-nginx"
    if not access:
        message = "未接入 ECS，未连接、未同步。"
        if apply:
            sys.exit(message)
        print(message)
        return
    _, ssh = access
    result = subprocess.run(
        [*ssh, "limits-apply" if apply else "limits-status"],
        input=json.dumps(local).encode() if apply else b"",
        stdout=subprocess.PIPE,
        check=True,
        timeout=180,
    )
    remote = validate(json.loads(result.stdout))
    describe("服务器", remote)
    if apply and remote != local:
        raise RuntimeError("服务器返回的限流值不一致")
    print("五项一致，已验证生效" if remote == local else "五项配置存在差异")


if __name__ == "__main__":
    os.umask(0o077)
    try:
        if len(sys.argv) == 5 and sys.argv[1] == "receive":
            receive(*sys.argv[2:])
        elif sys.argv[1:] in (["nginx-status"], ["deploy-nginx"]):
            client(sys.argv[1])
        else:
            sys.exit("使用 make nginx-status 或 make deploy-nginx")
    except BlockingIOError:
        sys.exit("有发布正在进行，稍后重试")
    except (OSError, subprocess.SubprocessError):
        sys.exit("文件或命令执行失败，未确认同步结果，请核对权限与状态")
    except (ValueError, RuntimeError) as error:
        sys.exit(str(error))
