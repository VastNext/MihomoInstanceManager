import errno
import json
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys
from tempfile import NamedTemporaryFile
import time
from urllib.parse import urlsplit


APP = "mihomo-multi-manager"
PYTHON_FLAGS = ("-I", "-S", "-B")
YAML_VERSION = "6.0.2"


def load_packaged_yaml(app):
    import importlib.util

    vendor = (app / "vendor").resolve()
    sys.path.insert(0, str(vendor))
    try:
        spec = importlib.util.find_spec("yaml")
        if spec is None or not spec.origin or Path(spec.origin).resolve() != vendor / "yaml/__init__.py":
            raise ValueError("缺少包内 PyYAML，不使用系统 PyYAML。")
        import yaml

        if (yaml.__version__ != YAML_VERSION or not yaml.__with_libyaml__
                or yaml.safe_load("test: true") != {"test": True}):
            raise ValueError("包内 PyYAML 版本、原生扩展或解析自检不匹配。")
    except (ImportError, AttributeError) as exc:
        raise ValueError("无法加载包内 PyYAML。") from exc


def gateway_config(directory, env):
    path = directory / "gateway.json"
    stored = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    uid = env.get("FNOS_GATEWAY_UID", env.get("wizard_gateway_uid", stored.get("uid", "")))
    explicit_pair = "wizard_http_origin" in env or "wizard_https_origin" in env
    if explicit_pair:
        origin = [env.get("wizard_http_origin", ""), env.get("wizard_https_origin", "")]
        origin = [value for value in origin if value]
    else:
        origin = env.get("FNOS_ORIGIN", env.get("wizard_origin", stored.get("origin", "")))
    if not isinstance(uid, str) or not re.fullmatch(r"[0-9]{1,10}", uid) or int(uid) >= 2**31:
        raise ValueError("必须设置有效的 FNOS_GATEWAY_UID。")
    if isinstance(origin, str) and origin.startswith("["):
        origin = json.loads(origin)
    origins = [origin] if isinstance(origin, str) else origin
    if not isinstance(origins, list) or not origins:
        raise ValueError("FNOS_ORIGIN 必须是来源字符串或非空 JSON 来源列表。")
    for value in origins:
        try:
            parsed = urlsplit(value)
            valid = (isinstance(value, str) and not re.search(r"[\s\x00-\x1f\x7f\\/?#]", value.split("://", 1)[-1])
                 and parsed.scheme in {"http", "https"} and parsed.hostname
                 and parsed.username is None and parsed.password is None
                 and value.lower() == f"{parsed.scheme}://{parsed.netloc}".lower()
                 and re.fullmatch(r"[a-zA-Z0-9.:%_\[\]-]+", parsed.netloc)
                 and not parsed.netloc.endswith(":") and parsed.port != 0)
        except (TypeError, ValueError, AttributeError):
            valid = False
        if not valid:
            raise ValueError("必须设置有效的 FNOS_ORIGIN，仅包含 HTTP(S) 协议、主机和可选端口。")
    if len(origins) != len(set(origins)):
        raise ValueError("可信来源不能重复。")
    if explicit_pair and any(urlsplit(value).port != port or urlsplit(value).scheme != scheme
                             for value, scheme, port in ((env.get("wizard_http_origin", ""), "http", 5666),
                                                         (env.get("wizard_https_origin", ""), "https", 5667))
                             if value):
        raise ValueError("HTTP 和 HTTPS 可信来源分别必须使用端口 5666 和 5667。")
    return int(uid), origins if len(origins) > 1 or isinstance(origin, list) else origins[0]


def save_config(directory, uid, origin):
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory, delete=False) as stream:
        temp = Path(stream.name)
        try:
            json.dump({"uid": str(uid), "origin": origin}, stream)
            stream.flush()
        except BaseException:
            stream.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp, directory / "gateway.json")
    finally:
        temp.unlink(missing_ok=True)


def proc_state(pid):
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return fields[0], fields[19]


def snapshot(path):
    try:
        result = path.lstat()
    except FileNotFoundError:
        return None
    return result.st_dev, result.st_ino, result.st_mode, result.st_uid, result.st_ctime_ns


def run(action):
    import fcntl
    import select
    import signal
    import socket

    if os.geteuid() == 0 or str(os.geteuid()) != os.environ.get("TRIM_UID"):
        raise ValueError("必须以 fnOS 专用包用户运行。")
    os.umask(0o077)
    if action == "serve":
        # 控制进程在发布 PID 记录前退出时，管道 EOF 阻止启动后端。
        with sys.stdin.buffer as gate:
            if gate.read(1) != b"1":
                return 1
        app = Path(__file__).resolve().parent
        load_packaged_yaml(app)
        sys.path.insert(1, str(app))
        from fnos_service import FnosService
        from instance_manager import InstanceManager

        # 包装层固定核心路径，不采用旧版入口脚本的 target/bin 推导。
        uid, origin = gateway_config(Path(os.environ["TRIM_PKGETC"]), os.environ)
        var = Path(os.environ["TRIM_PKGVAR"]).resolve()
        core = app / "bin/mihomo"
        manager = InstanceManager(var / APP, core_path=core)
        service = FnosService(app, var, gateway_uid=uid, admin_origin=origin, manager=manager)
        service.core_path = core
        signal.signal(signal.SIGTERM, service.stop)
        signal.signal(signal.SIGINT, service.stop)
        service.serve_forever()
        return 0

    app, var, etc = (Path(os.environ[key]).resolve() for key in ("TRIM_APPDEST", "TRIM_PKGVAR", "TRIM_PKGETC"))
    control = var / ".fnos-control"
    control.mkdir(mode=0o700, exist_ok=True)
    if control.is_symlink():
        raise ValueError("运行标记目录不能是符号链接。")
    data = var / APP
    socket_path = app / "app.sock"
    pid_file = control / "service.pid"
    argv = [sys.executable, *PYTHON_FLAGS, str(app / "control.py"), "serve"]

    def owned_handle(marker):
        if marker is None:
            return None, None
        if not stat.S_ISREG(marker[2]) or marker[3] != os.geteuid():
            raise ValueError("PID 记录类型或属主不明；不自动清理。")
        with os.fdopen(os.open(pid_file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as record:
            info = os.fstat(record.fileno())
            content = record.read(64) if stat.S_ISREG(info.st_mode) else b""
            match = re.fullmatch(rb"([1-9][0-9]{0,9}) ([0-9]{1,20})\n", content)
            if not match or snapshot(pid_file) != marker or (info.st_dev, info.st_ino) != marker[:2]:
                raise ValueError("PID 记录不完整或已变化；不自动清理。")
        pid, started = map(int, match.groups())
        if pid >= 2**31:
            raise ValueError("PID 记录超出有效范围；不自动清理。")
        try:
            fd = os.pidfd_open(pid)
        except ProcessLookupError:
            return None, None
        keep = False
        try:
            poll = select.poll()
            poll.register(fd, select.POLLIN)
            try:
                _, actual_start = proc_state(pid)
                cmdline = Path(f"/proc/{pid}/cmdline").read_bytes()
            except FileNotFoundError:
                if not poll.poll(0):
                    raise
                return None, None
            if poll.poll(0) or started != int(actual_start):
                return None, None
            if (cmdline != b"\0".join(map(os.fsencode, argv)) + b"\0"
                    or Path(f"/proc/{pid}").stat().st_uid != os.geteuid()):
                raise ValueError("存活进程的归属无法确认；不发送信号或清理记录。")
            keep = True
            return pid, fd
        finally:
            if not keep:
                os.close(fd)

    def socket_ready(pid):
        if socket_path.is_symlink() or not socket_path.is_socket():
            return False
        try:
            with socket.socket(socket.AF_UNIX) as sock:
                sock.settimeout(0.2)
                sock.connect(str(socket_path))
                peer_pid, uid, _ = struct.unpack("iII", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
                return (peer_pid, uid) == (pid, os.geteuid())
        except OSError:
            return False

    def clear_stale(marker):
        sock = snapshot(socket_path)
        if marker is None and sock is None and not os.path.lexists(data):
            return
        if data.is_symlink() or not data.is_dir():
            if sock is not None or os.path.lexists(data):
                raise ValueError("无法确认后端数据目录；不清理运行记录或 socket。")
            # 服务在创建后端目录之前退出，仅有 PID 记录可清理。
            if snapshot(pid_file) != marker:
                raise ValueError("PID 记录已变化；不自动清理。")
            pid_file.unlink()
            return
        # 与后端共用锁，包括尚未监听的服务启动阶段。
        lock_path = data / ".fnos-service.lock"
        with os.fdopen(os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600), "rb") as lock:
            info = os.fstat(lock.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
                raise ValueError("后端锁类型或属主不明。")
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ValueError("后端正在运行或启停；不清理运行记录或 socket。") from exc
            if sock is not None:
                if not stat.S_ISSOCK(sock[2]) or sock[3] != os.geteuid():
                    raise ValueError("网关 socket 类型或属主不明；不自动清理。")
                with socket.socket(socket.AF_UNIX) as probe:
                    probe.settimeout(0.2)
                    try:
                        probe.connect(str(socket_path))
                    except OSError as exc:
                        if exc.errno != errno.ECONNREFUSED:
                            raise ValueError("网关 socket 状态无法确认；不自动清理。") from exc
                    else:
                        raise ValueError("网关 socket 正在使用；不自动清理。")
                # 已 bind 但尚未 listen 的 socket 也可能返回 ECONNREFUSED。
                with Path("/proc/net/unix").open("rb") as entries:
                    for line in entries:
                        fields = line.rstrip(b"\n").split(maxsplit=7)
                        if len(fields) == 8 and not fields[7].startswith(b"@") and (
                            (os.path.isabs(fields[7]) and os.path.realpath(fields[7]) == os.fsencode(socket_path))
                            or (not os.path.isabs(fields[7]) and os.path.basename(fields[7]) == os.fsencode(socket_path.name))
                        ):
                            raise ValueError("发现可能仍绑定的网关 socket；不自动清理。")
            if (snapshot(pid_file) != marker or snapshot(socket_path) != sock
                    or not os.path.samestat(info, lock_path.lstat())):
                raise ValueError("生命周期记录已变化；不自动清理。")
            if sock is not None:
                socket_path.unlink()
            if marker is not None:
                pid_file.unlink()

    def signal_and_wait(fd):
        poll = select.poll()
        poll.register(fd, select.POLLIN)
        try:
            signal.pidfd_send_signal(fd, signal.SIGTERM)
        except ProcessLookupError:
            pass
        if not poll.poll(90_000):
            raise ValueError("服务停止超时；未强杀，禁止继续升级或卸载。")

    with os.fdopen(os.open(control / "lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600), "rb") as lock:
        if not stat.S_ISREG(os.fstat(lock.fileno()).st_mode):
            raise ValueError("包装层生命周期锁类型不明。")
        fcntl.flock(lock, fcntl.LOCK_EX)
        if action == "configure":
            save_config(etc, *gateway_config(etc, os.environ))
            return 0
        marker = snapshot(pid_file)
        pid, fd = owned_handle(marker)
        if fd is not None:
            try:
                if action == "stop":
                    if snapshot(pid_file) != marker:
                        raise ValueError("PID 记录已变化；不发送信号。")
                    signal_and_wait(fd)
                    clear_stale(marker)
                    return 0
                if not socket_ready(pid):
                    raise ValueError("服务进程存在，但网关 socket 未就绪。")
                return 0
            finally:
                os.close(fd)
        if action == "status":
            return 1 if os.path.lexists(socket_path) or marker is not None else 3
        clear_stale(marker)
        if action == "stop":
            return 0

        uid, origin = gateway_config(etc, os.environ)
        load_packaged_yaml(app)
        core = app / "bin" / "mihomo"
        if not core.is_file() or core.resolve() != core or not os.access(core, os.X_OK):
            raise ValueError("包内固定 Mihomo 核心缺失或不可执行。")
        acl = uid not in {0, os.geteuid()}
        if acl and not Path("/usr/bin/setfacl").is_file():
            raise ValueError("非 root 网关 UID 需要 setfacl 赋予 socket 的最小访问权限。")
        env = {**os.environ, "FNOS_GATEWAY_UID": str(uid),
               "FNOS_ORIGIN": json.dumps(origin) if isinstance(origin, list) else origin}
        env.pop("TRIM_API_TOKEN", None)
        process = subprocess.Popen(argv, cwd=app, env=env, start_new_session=True,
                                   stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            with process.stdin as writer:
                with NamedTemporaryFile(mode="w", encoding="ascii", dir=control, delete=False) as record:
                    temp = Path(record.name)
                    try:
                        record.write(f"{process.pid} {proc_state(process.pid)[1]}\n")
                        record.flush()
                        os.link(temp, pid_file)
                    finally:
                        temp.unlink()
                marker = snapshot(pid_file)
                writer.write(b"1")
            for _ in range(100):
                if process.poll() is not None:
                    break
                if socket_ready(process.pid):
                    if acl:
                        subprocess.run(["/usr/bin/setfacl", "-m", f"u:{uid}:rw", str(socket_path)],
                                       check=True, timeout=5, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    return 0
                time.sleep(0.1)
            raise ValueError("网关 socket 未能启动；请检查运行时和后端启动契约。")
        except Exception:
            process.terminate()
            process.wait(timeout=90)
            clear_stale(marker)
            raise


if __name__ == "__main__":
    try:
        raise SystemExit(run(sys.argv[1]))
    except (OSError, ValueError, KeyError, AttributeError, subprocess.SubprocessError) as exc:
        message = str(exc) if type(exc) is ValueError else "fnOS 包装操作失败，请检查包用户、运行时和目录权限。"
        print(message, file=sys.stderr)
        if log := os.environ.get("TRIM_TEMP_LOGFILE"):
            Path(log).write_text(message + "\n", encoding="utf-8")
        raise SystemExit(1)
