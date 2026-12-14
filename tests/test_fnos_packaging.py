import importlib.util
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import struct
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile


PACKAGE = Path(__file__).resolve().parents[1] / "packaging" / "fnos"


def load_build():
    spec = importlib.util.spec_from_file_location("fnos_build", PACKAGE / "build.py")
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    return build


class PackagingTests(unittest.TestCase):
    def test_packaged_sources_import_without_checkout(self):
        import runpy
        build = runpy.run_path(str(PACKAGE / 'build.py'))
        with tempfile.TemporaryDirectory() as folder:
            for name in build['PAYLOAD']:
                shutil.copyfile(build['ROOT'] / name, Path(folder) / name)
            subprocess.run([sys.executable, '-I', '-c',
                            'import sys; sys.path.insert(0, sys.argv[1]); import fnos_service', folder],
                           cwd=folder, check=True)

    def test_fnpack_build_command_probes_flags(self):
        build = load_build()
        for help_text, flags in (
            ("  -d, --directory string   Directory\n", []),
            ("  -d, --directory string   Directory\n      --nosign   Skip signing\n", ["--nosign"]),
            ("  -d, --directory string   Directory\n      --nosign-other   Other\n", []),
        ):
            with self.subTest(help_text=help_text), patch.object(build.subprocess, "run") as run:
                run.return_value.stdout = help_text
                self.assertEqual(build.fnpack_build_command("fnpack", Path("project")),
                                 ["fnpack", "build", *flags, "--directory", "project"])
                self.assertEqual(run.call_args.args[0], ["fnpack", "build", "--help"])
        with patch.object(build.subprocess, "run") as run:
            run.return_value.stdout = "Usage: fnpack build"
            with self.assertRaisesRegex(ValueError, "--directory"):
                build.fnpack_build_command("fnpack", Path("project"))

    def test_staging_generates_all_four_real_icons(self):
        build = load_build()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "assets").mkdir()
            shutil.copyfile(build.ROOT / "assets/app.ico", root / "assets/app.ico")
            for name in build.PAYLOAD:
                (root / name).write_text("synthetic\n", encoding="utf-8")
            core, wheel, project = root / "core.gz", root / "yaml.whl", root / "project"
            license_file = root / "LICENSE"
            license_file.write_bytes(b"synthetic license")
            core.write_bytes(gzip.compress(b"\x7fELF\x02\x01" + bytes(12) + b"\x3e\x00"))
            with ZipFile(wheel, "w") as archive:
                archive.writestr("yaml/__init__.py", "# synthetic")
            with patch.multiple(build, ROOT=root, CORE_SHA256=hashlib.sha256(core.read_bytes()).hexdigest(),
                                WHEEL_SHA256=hashlib.sha256(wheel.read_bytes()).hexdigest(),
                                CORE_LICENSE_SHA256=hashlib.sha256(license_file.read_bytes()).hexdigest()):
                build.stage(project, core, wheel, license_file)
            self.assertEqual((project / "app/bin/LICENSE.mihomo").read_bytes(), license_file.read_bytes())
            self.assertEqual((project / "app/bin/SOURCE.mihomo.txt").read_bytes(),
                             (PACKAGE / "SOURCE.mihomo.txt").read_bytes())
            for size, metadata_icon in ((64, "ICON.PNG"), (256, "ICON_256.PNG")):
                png = (project / metadata_icon).read_bytes()
                self.assertEqual(png[:16], b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
                self.assertEqual(struct.unpack_from(">II", png, 16), (size, size))
                self.assertEqual((project / f"app/ui/images/icon_{size}.png").read_bytes(), png)

    def test_manifest_and_admin_gateway_agree(self):
        manifest = dict(line.split("=", 1) for line in
                        (PACKAGE / "manifest").read_text(encoding="utf-8").splitlines() if line)
        self.assertEqual(manifest["appname"], "mihomo-multi-manager")
        self.assertEqual(manifest["platform"], "x86")
        self.assertNotIn("install_dep_apps", manifest)
        command = (PACKAGE / "cmd/main").read_text(encoding="utf-8")
        self.assertIn('exec /usr/bin/python3 -I -S -B', command)
        self.assertNotIn("python312", command)
        self.assertNotIn("service_port", manifest)
        entry = json.loads((PACKAGE / "app/ui/config").read_text(encoding="utf-8"))[".url"][manifest["desktop_applaunchname"]]
        self.assertEqual(entry["gatewayPrefix"], "/app/mihomo-multi-manager")
        self.assertEqual(entry["url"], entry["gatewayPrefix"])
        self.assertEqual(entry["gatewaySocket"], "app.sock")
        self.assertFalse(entry["allUsers"])
        self.assertEqual(entry["control"]["accessPerm"], "readonly")
        self.assertEqual(json.loads((PACKAGE / "config/privilege").read_text())["defaults"]["run-as"], "package")

    def test_build_rejects_untrusted_artifact(self):
        spec = importlib.util.spec_from_file_location("fnos_build", PACKAGE / "build.py")
        build = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(build)
        with tempfile.TemporaryDirectory() as folder:
            bogus = Path(folder) / "mihomo.gz"
            bogus.write_bytes(b"synthetic")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                build.verified(bogus, build.CORE_SHA256)

    def test_build_rejects_unverified_core_license_before_staging(self):
        build = load_build()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            core, wheel, license_file = root / "core.gz", root / "yaml.whl", root / "LICENSE"
            core.write_bytes(gzip.compress(b"\x7fELF\x02\x01" + bytes(12) + b"\x3e\x00"))
            wheel.write_bytes(b"synthetic wheel")
            license_file.write_bytes(b"unverified license")
            with patch.multiple(build, CORE_SHA256=hashlib.sha256(core.read_bytes()).hexdigest(),
                                WHEEL_SHA256=hashlib.sha256(wheel.read_bytes()).hexdigest()):
                for material, message in ((root / "missing", "缺少"), (license_file, "SHA-256")):
                    with self.subTest(material=material), self.assertRaisesRegex(ValueError, message):
                        build.stage(root / "project", core, wheel, material)
            self.assertFalse((root / "project").exists())

    def test_archive_verification_requires_both_core_delivery_files(self):
        from io import BytesIO

        build = load_build()
        source = (PACKAGE / "SOURCE.mihomo.txt").read_bytes()
        license_bytes = b"synthetic license"
        with tempfile.TemporaryDirectory() as folder, patch.object(
                build, "CORE_LICENSE_SHA256", hashlib.sha256(license_bytes).hexdigest()):
            bundle = Path(folder) / "bundle.fpk"
            for license_data, source_data, error in (
                (None, source, "缺少.*LICENSE"),
                (license_bytes, None, "缺少.*SOURCE"),
                (b"wrong", source, "不一致.*LICENSE"),
                (license_bytes, b"wrong", "不一致.*SOURCE"),
                (license_bytes, source, None),
            ):
                with self.subTest(error=error):
                    payload = BytesIO()
                    with tarfile.open(fileobj=payload, mode="w:gz") as archive:
                        for name, content in (("mihomo", b"test"), ("LICENSE.mihomo", license_data),
                                              ("SOURCE.mihomo.txt", source_data)):
                            if content is not None:
                                member = tarfile.TarInfo(f"app/bin/{name}")
                                member.size = len(content)
                                member.mode = 0o755 if name == "mihomo" else 0o644
                                archive.addfile(member, BytesIO(content))
                    with tarfile.open(bundle, mode="w") as archive:
                        member = tarfile.TarInfo("app.tgz")
                        member.size = payload.tell()
                        payload.seek(0)
                        archive.addfile(member, payload)
                    if error:
                        with self.assertRaisesRegex(ValueError, error):
                            build.check_executable_modes(bundle)
                    else:
                        build.check_executable_modes(bundle)

    @unittest.skipUnless(sys.platform == "linux", "需要 Linux pidfd、flock 和 Unix socket 凭据")
    def test_lifecycle_handles_stale_records_without_touching_unknown_owners(self):
        import fcntl
        import runpy

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            data = root / "mihomo-multi-manager"
            data.mkdir()
            control_dir = root / ".fnos-control"
            control_dir.mkdir()
            pid_file, socket_path = control_dir / "service.pid", root / "app.sock"
            env = dict.fromkeys(("TRIM_APPDEST", "TRIM_PKGVAR", "TRIM_PKGETC"), folder)
            env["TRIM_UID"] = str(os.geteuid() or 1000)
            env["FNOS_GATEWAY_UID"] = ""
            if not os.geteuid():
                (data / ".fnos-service.lock").touch()
                os.chown(data / ".fnos-service.lock", int(env["TRIM_UID"]), -1)
            control = runpy.run_path(str(PACKAGE / "app/control.py"))
            with patch.dict(os.environ, env), patch.object(os, "geteuid", return_value=int(env["TRIM_UID"])):
                def write_record(record):
                    pid_file.write_text(record)
                    if pid_file.stat().st_uid != int(env["TRIM_UID"]):
                        os.chown(pid_file, int(env["TRIM_UID"]), -1)

                # 根用户运行测试时，让模拟的包用户与测试 socket 属主一致。
                with socket.socket(socket.AF_UNIX) as server, subprocess.Popen([sys.executable, "-c", "pass"]) as dead:
                    dead.wait()
                    write_record(f"{dead.pid} 1\n")
                    server.bind(str(socket_path))
                    if socket_path.stat().st_uid != int(env["TRIM_UID"]):
                        os.chown(socket_path, int(env["TRIM_UID"]), -1)
                self.assertEqual(control["run"]("status"), 1)
                self.assertTrue(pid_file.exists())
                self.assertTrue(socket_path.exists())
                with (data / ".fnos-service.lock").open("a") as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX)
                    with self.assertRaises((ValueError, BlockingIOError)):
                        control["run"]("stop")
                    self.assertTrue(pid_file.exists())
                    self.assertTrue(socket_path.exists())
                self.assertEqual(control["run"]("stop"), 0)
                self.assertFalse(pid_file.exists())
                self.assertFalse(socket_path.exists())
                self.assertEqual(control["run"]("status"), 3)

                pid, started = os.getpid(), control["proc_state"](os.getpid())[1]
                for record in (f"{pid} {started}\n", "incomplete\n"):
                    write_record(record)
                    with self.assertRaises(ValueError):
                        control["run"]("stop")
                    self.assertEqual(pid_file.read_text(), record)
                pid_file.unlink()
                write_record(f"{pid} {int(started) + 1}\n")
                with self.assertRaisesRegex(ValueError, "FNOS_GATEWAY_UID"):
                    control["run"]("start")
                self.assertFalse(pid_file.exists())
                with socket.socket(socket.AF_UNIX) as server:
                    server.bind(str(socket_path))
                    if socket_path.stat().st_uid != int(env["TRIM_UID"]):
                        os.chown(socket_path, int(env["TRIM_UID"]), -1)
                    for listening in (False, True):
                        if listening:
                            server.listen()
                        with self.assertRaises(ValueError):
                            control["run"]("stop")
                        self.assertTrue(socket_path.exists())

                socket_path.unlink()
                socket_path.symlink_to(data / "missing")
                with self.assertRaises(ValueError):
                    control["run"]("stop")
                self.assertTrue(socket_path.is_symlink())

    def test_wheel_pin_is_for_system_python_311(self):
        spec = importlib.util.spec_from_file_location("fnos_build", PACKAGE / "build.py")
        build = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(build)
        self.assertEqual(build.WHEEL_SHA256, "3ad2a3decf9aaba3d29c8f537ac4b243e36bef957511b4766cb0057d32b0be85")

    def test_missing_vendor_does_not_load_other_yaml(self):
        with tempfile.TemporaryDirectory() as folder:
            result = subprocess.run([sys.executable, "-I", "-S", "-B", "-X", "utf8", "-c",
                                     "import pathlib, runpy, sys; "
                                     "runpy.run_path(sys.argv[1])['load_packaged_yaml'](pathlib.Path(sys.argv[2]))",
                                     str(PACKAGE / "app/control.py"), folder],
                                    capture_output=True, text=True, encoding="utf-8")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("缺少包内 PyYAML", result.stderr)

    def test_yaml_loading_does_not_accept_a_global_module(self):
        script = """
import runpy, sys
from pathlib import Path
from types import ModuleType
load = runpy.run_path(sys.argv[1])['load_packaged_yaml']
global_yaml = ModuleType('yaml')
global_yaml.__file__ = str(Path(sys.argv[2]) / 'system/yaml/__init__.py')
global_yaml.__spec__ = __import__('importlib').machinery.ModuleSpec('yaml', None, origin=global_yaml.__file__)
sys.modules['yaml'] = global_yaml
try:
    load(Path(sys.argv[2]))
except ValueError:
    pass
else:
    raise AssertionError('accepted global PyYAML')
"""
        with tempfile.TemporaryDirectory() as folder:
            subprocess.run([sys.executable, "-I", "-S", "-B", "-c", script,
                            str(PACKAGE / "app/control.py"), folder], check=True)

    @unittest.skipUnless(all(os.environ.get(key) for key in ("FNOS_TEST_CORE", "FNOS_TEST_WHEEL", "FNOS_TEST_FNPACK",
                                                           "FNOS_TEST_CORE_LICENSE")),
                         "需要固定的离线构建输入和 fnpack")
    def test_fnpack_with_synthetic_payload(self):
        spec = importlib.util.spec_from_file_location("fnos_build", PACKAGE / "build.py")
        build = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(build)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "assets").mkdir()
            shutil.copyfile(build.ROOT / "assets/app.ico", root / "assets/app.ico")
            build.ROOT = root
            for name in build.PAYLOAD:
                (root / name).write_text("synthetic\n", encoding="utf-8")
            (root / "data").mkdir()
            (root / "data/not-for-package").write_text("synthetic sentinel", encoding="utf-8")
            project = root / "project"
            license_file = Path(os.environ["FNOS_TEST_CORE_LICENSE"])
            build.stage(project, Path(os.environ["FNOS_TEST_CORE"]), Path(os.environ["FNOS_TEST_WHEEL"]), license_file)
            self.assertFalse((project / "app/data").exists())
            self.assertEqual(len(list((project / "app/vendor/yaml").glob("*cpython-311*x86_64*.so"))), 1)
            subprocess.run(build.fnpack_build_command(os.environ["FNOS_TEST_FNPACK"], project), cwd=root, check=True)
            artifact, = root.rglob("*.fpk")
            with tarfile.open(artifact) as bundle:
                members = {member.name.removeprefix("./"): member for member in bundle}
                self.assertIn("manifest", members)
                for icon in ("ICON.PNG", "ICON_256.PNG"):
                    self.assertEqual(bundle.extractfile(members[icon]).read(), (project / icon).read_bytes())
                payload, = (member for name, member in members.items() if name.startswith("app.") and member.isfile())
                with tarfile.open(fileobj=bundle.extractfile(payload)) as files:
                    installed = {member.name.removeprefix("./"): member for member in files}
                    self.assertTrue(any(name.endswith("bin/mihomo") for name in installed))
                    for name, expected in (("LICENSE.mihomo", license_file),
                                           ("SOURCE.mihomo.txt", PACKAGE / "SOURCE.mihomo.txt")):
                        member, = (member for path, member in installed.items() if path.endswith(f"bin/{name}"))
                        self.assertEqual(files.extractfile(member).read(), expected.read_bytes())
                    self.assertFalse(any("not-for-package" in name for name in installed))
                    for size in (64, 256):
                        suffix = f"ui/images/icon_{size}.png"
                        image, = (member for name, member in installed.items() if name.endswith(suffix))
                        self.assertEqual(files.extractfile(image).read(), (project / "app" / suffix).read_bytes())
            if os.name == "nt":
                with self.assertRaisesRegex(ValueError, "Unix 执行位"):
                    build.check_executable_modes(artifact)
            else:
                build.check_executable_modes(artifact)

    def test_gateway_config_has_no_fallback_and_is_not_shell_code(self):
        spec = importlib.util.spec_from_file_location("fnos_control", PACKAGE / "app/control.py")
        control = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(control)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with self.assertRaises(ValueError):
                control.gateway_config(root, {})
            with self.assertRaises(ValueError):
                control.gateway_config(root, {"FNOS_GATEWAY_UID": "1001", "FNOS_ORIGIN": "https://nas.invalid/evil"})
            (root / "gateway.json").write_text('{"uid":"1001","origin":"https://nas.invalid:8443"}')
            self.assertEqual(control.gateway_config(root, {}), (1001, "https://nas.invalid:8443"))
            with self.assertRaises(ValueError):
                control.gateway_config(root, {"FNOS_GATEWAY_UID": ""})

    def test_hooks_only_dispatch_package_actions(self):
        bash = shutil.which("bash") if os.name != "nt" else os.environ.get("FNOS_TEST_BASH")
        if not bash:
            self.skipTest("Windows 需通过 FNOS_TEST_BASH 指定 Git Bash")
        subprocess.run([bash, "-n", str(PACKAGE / "cmd/main")], check=True)
        for action, command in {"upgrade_init": "stop", "uninstall_init": "stop",
                                "install_callback": "configure", "config_callback": "configure"}.items():
            with self.subTest(action=action):
                script = PACKAGE / "cmd" / action
                subprocess.run([bash, "-n", str(script)], check=True)
                self.assertIn(f'"$0")/main" {command}', script.read_text(encoding="utf-8"))

    def test_gateway_multiple_origins_roundtrip_and_environment(self):
        import runpy
        control = runpy.run_path(str(PACKAGE / "app/control.py"))
        origins = ["http://192.168.50.10:5666", "https://192.168.50.10:5667"]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            control["save_config"](root, 1001, origins)
            self.assertEqual((1001, origins), control["gateway_config"](root, {}))
            self.assertEqual((1001, origins), control["gateway_config"](root, {"FNOS_ORIGIN": json.dumps(origins)}))
            for invalid in ([origins[0], "null"], ["https://u@nas.invalid"], ["https://nas.invalid/"],
                            ["https://nas.invalid?"], ["https://nas.invalid#"], [1], []):
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    control["gateway_config"](root, {"FNOS_ORIGIN": json.dumps(invalid)})



if __name__ == "__main__":
    unittest.main()
