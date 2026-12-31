"""Boots the shim as PID 1 of a throwaway container against a fake first-stage init.

This covers everything except the hardware: the ptrace handoff, the bind mounts, the profiles and
the ways the shim is supposed to fail open. It needs an NDK and Linux user namespaces. On Windows it
runs through WSL, which has to be requested with HZOS_WSL_TESTS=1 because it starts the WSL VM.
"""
import io
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from xml.etree import ElementTree

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]), str(HERE.parent)]
import assemble  # noqa: E402
import build  # noqa: E402

RC = """# comment
service first /vendor/bin/first
    class core

    user root
service target /vendor/bin/target --flag \\
    --more
    user system

    # still inside the block
    onrestart restart first
on boot
    start first
"""


def linux_command():
    if sys.platform.startswith("linux"):
        return [] if shutil.which("unshare") else None
    if os.environ.get("HZOS_WSL_TESTS") == "1" and shutil.which("wsl"):
        return ["wsl", "--"]
    return None


def linux_path(path):
    path = pathlib.Path(path).resolve()
    return f"/mnt/{path.drive[0].lower()}{path.as_posix()[2:]}" if path.drive else str(path)


@unittest.skipIf(linux_command() is None, "needs Linux user namespaces (on Windows: HZOS_WSL_TESTS=1)")
class BootTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="hzos-init-")
        root = pathlib.Path(cls.tmp.name)
        try:
            cls.shim = build.build_init("x86_64", root / "shim").read_bytes()
            cls.fake = build.compile_static(build.find_clang(), "x86_64", [HERE / "fake_init.c"], root / "fake",
                                            ["-static", "-O2", "-s"]).read_bytes()
        except build.BuildError as e:
            raise unittest.SkipTest(str(e))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def boot(self, config, overlay, image, payload=(), env=(), timeout=60, real_init=True):
        files = {
            "init": (self.shim, 0o750),
            "etc/hzos/boot.cfg": (config, 0o644),
            "etc/hzos/overlay.cfg": (overlay, 0o644),
            "image/system/bin/init": (self.fake, 0o755),
            "image/expect.txt": ("\n".join([*image, "/dev/hzos/status"]) + "\n", 0o644),
        }
        if real_init:
            files["init.real"] = (self.fake, 0o750)
        files.update({f"etc/hzos/payload/{n}": (d, 0o644) for n, d in dict(payload).items()})
        files.update({f"image{p}": d if isinstance(d, tuple) else (d, 0o644) for p, d in image.items()})
        archive = pathlib.Path(self.tmp.name) / "ramdisk.tar"
        with tarfile.open(archive, "w") as tar:
            for name in ("dev", "proc", "system", "image/dev", "image/proc"):
                info = tarfile.TarInfo(name)
                info.type, info.mode = tarfile.DIRTYPE, 0o755
                tar.addfile(info)
            for name, (data, mode) in files.items():
                data = data.encode() if isinstance(data, str) else data
                info = tarfile.TarInfo(name)
                info.size, info.mode = len(data), mode
                tar.addfile(info, io.BytesIO(data))
        cmd = [*linux_command(), "sh", linux_path(HERE / "run_boot.sh"), linux_path(archive), *env]
        r = subprocess.run(cmd, capture_output=True, timeout=timeout)
        self.log = r.stderr.decode(errors="replace").replace("\0", "")
        self.out = r.stdout.decode(errors="replace").replace("\0", "")
        return self.out

    def content(self, path):
        head = f"== {path}\n"
        self.assertIn(head, self.out, self.log)
        return self.out.split(head, 1)[1].split("-- mode=", 1)[0]

    def test_edits_are_in_place_before_second_stage(self):
        for mode in ("trace", "poll"):
            with self.subTest(handoff=mode):
                self.boot(f"target_dm=*\nhandoff={mode}\nsensors=stub\n", (
                    "drop-service /vendor/a.rc target\n"
                    "service-option /vendor/b.rc target setenv LD_PRELOAD /odm/bin/x\n"
                    "drop-lines /vendor/c.rc reboot_on_failure\n"
                    "replace /odm/build.prop zygote64_stub32 => zygote64_32\n"
                    "insert-after /system/f.xml <permissions =>     <feature/>\n"
                    "[sensors=stub]\nbind new.txt /odm/bound\n"
                    "[sensors=shim]\nbind new.txt /odm/untouched\n"
                    "[]\nstage tool /dev/tool 0755\n"
                    "?drop-service /vendor/missing.rc x\n"
                    "?drop-lines /odm/untouched nothing-like-this\n"
                ), {
                    "/vendor/a.rc": RC, "/vendor/b.rc": (RC, 0o600),
                    "/vendor/c.rc": "a\n  reboot_on_failure x\nb\n",
                    "/odm/build.prop": "ro.zygote=zygote64_stub32\nx=1", "/system/f.xml": "<permissions>\n</permissions>\n",
                    "/odm/bound": "old", "/odm/untouched": "same",
                    "/vendor/etc/selinux": "", "/odm/etc/selinux": "",
                }, {"new.txt": "new", "tool": "#!"}, ["second_stage_linger=1"])
                self.assertIn("second-stage done", self.out, self.log)
                self.assertIn("first-stage argv0=/init pid=1", self.out)
                self.assertIn("child exit=7", self.out)
                self.assertNotIn("LEFTOVER", self.out)
                self.assertIn("result=applied root_dm=any ok=7 skipped=2 failed=0", self.log)
                self.assertIn(f"mode={mode}", self.log)
                if mode == "poll":
                    continue  # nothing holds PID 1 back, so the edits may land after it looked
                a = self.content("/vendor/a.rc")
                self.assertNotIn("target", a)
                self.assertNotIn("onrestart", a)
                self.assertTrue(a.endswith("on boot\n    start first\n"), a)
                self.assertIn("    --more\n    setenv LD_PRELOAD /odm/bin/x\n    user system\n", self.content("/vendor/b.rc"))
                self.assertIn("-- mode=600", self.out)
                self.assertEqual(self.content("/vendor/c.rc"), "a\nb\n")
                self.assertEqual(self.content("/odm/build.prop"), "ro.zygote=zygote64_32\nx=1")
                self.assertEqual(self.content("/system/f.xml"), "<permissions>\n    <feature/>\n</permissions>\n")
                self.assertEqual(self.content("/odm/bound"), "new")
                self.assertEqual(self.content("/odm/untouched"), "same")
                self.assertIn("result=applied\n", self.content("/dev/hzos/status"))

    def test_unlisted_root_is_left_alone(self):
        self.boot("target_dm=system_gsi\n", "drop-lines /vendor/a.rc x\n", {"/vendor/a.rc": "x\ny\n"})
        self.assertIn("second-stage done", self.out, self.log)
        self.assertIn("reason=root_not_listed", self.log)
        self.assertEqual(self.content("/vendor/a.rc"), "x\ny\n")

    def test_root_device(self):
        overlay, image = "drop-lines /vendor/a.rc x\n", {"/vendor/a.rc": "x\ny\n"}
        for devices, applied in (("system_gsi", True), ("system-verity,system_gsi", True),
                                 ("system_a", False), ("system-verity,system_a", False)):
            with self.subTest(devices=devices):
                self.boot("", overlay, image, env=[f"fake_dm={devices}"])
                self.assertIn("second-stage done", self.out, self.log)
                self.assertEqual(self.content("/vendor/a.rc"), "y\n" if applied else "x\ny\n", self.log)
                if applied:
                    self.assertIn("root_dm=system_gsi", self.log)

    def test_bad_input_still_boots(self):
        self.boot("target_dm=*\nsensors=typo\nnonsense\nother=1\n", (
            "explode /vendor/a.rc\nstage new.txt /vendor/a.rc 0644\nbind gone.txt /vendor/a.rc\n"
            "[nope=1]\ndrop-lines /vendor/a.rc y\n[]\ndrop-lines /vendor/a.rc x\n"
        ), {"/vendor/a.rc": "x\ny\n"}, {"new.txt": "n"})
        self.assertIn("second-stage done", self.out, self.log)
        for text in ("config.invalid", "config.syntax", "config.unknown", "unknown operation",
                     "stage target must be under /dev/", "overlay.condition", "result=partial"):
            self.assertIn(text, self.log)
        self.assertEqual(self.content("/vendor/a.rc"), "y\n")

    def test_timeout_releases_pid1(self):
        self.boot("target_dm=*\noverlay_timeout_ms=1000\n", "drop-lines /vendor/a.rc x\n",
                  {"/vendor/a.rc": "x\ny\n"}, env=["first_stage_delay=3"])
        self.assertIn("handoff.timeout", self.log)
        self.assertIn("second-stage done", self.out, self.log)
        self.assertEqual(self.content("/vendor/a.rc"), "x\ny\n")

    def test_disabled(self):
        self.boot("enabled=0\ntarget_dm=*\n", "drop-lines /vendor/a.rc x\n", {"/vendor/a.rc": "x\n"})
        self.assertIn("reason=disabled", self.log)
        self.assertEqual(self.content("/vendor/a.rc"), "x\n")

    def test_deadman(self):
        # Inside a PID namespace reboot() kills the namespace instead of the machine.
        overlay, image = "drop-lines /vendor/a.rc x\n", {"/vendor/a.rc": "x\n"}
        start = time.monotonic()
        self.boot("target_dm=*\ndeadman_sec=2\n", overlay, image, env=["second_stage_linger=20"])
        self.assertIn("deadman.reboot", self.log)
        self.assertNotIn("second-stage done", self.out)
        self.assertLess(time.monotonic() - start, 18)
        self.boot("target_dm=*\ndeadman_sec=2\n", overlay, image, env=["second_stage_linger=4", "boot_ok=1"])
        self.assertIn("deadman.disarmed", self.log)
        self.assertIn("second-stage done", self.out, self.log)

    def test_profiles_apply_cleanly(self):
        """Every operation of the shipped profiles has to match files shaped like the real ones."""
        service = "service {} /odm/bin/x\n    class hal\n\non boot\n    start x\n"
        odm = "/odm/etc/init/"
        sensors = odm + "vendor.oculus.hardware.sensors@1.0-service.rc"
        wifi = odm + "vendor.oculus.hardware.wifi@1.0-service.rc"
        image = {
            sensors: service.format("vendor.oculus.sensors-hal-1-0"),
            wifi: service.format("vendor.oculus.wifi-hal-1-0"),
            odm + "odm.trackingservice.rc": service.format("trackingservice"),
            "/odm/etc/vintf/manifest/android.hardware.sensors@2.0-service.xml": "<manifest>old</manifest>",
            "/odm/etc/build.prop": "ro.zygote=zygote64_stub32\n", "/odm/bin/vrsensorsctl": ("tool", 0o755),
            "/odm/bin/display_tool": ("tool", 0o755), "/odm/bin/trackingservice": ("stock", 0o755),
            "/odm/etc/vintf/manifest/hal_tracking_manifest.xml": "<manifest>\n</manifest>\n",
            "/vendor/etc/init/hw/init.kona.rc": service.format("surfaceflinger"),
            "/vendor/etc/init/boringssl_self_test.rc": "  reboot_on_failure x\n",
            "/vendor/etc/fstab.hollywood": "u /data f2fs a l,fileencryption=ice:aes-256-cts:v1,"
                                           "keydirectory=/metadata/vold/metadata_encryption,quota\n",
            "/vendor/etc/selinux/plat_pub_versioned.cil": "old", "/vendor/etc/selinux/vendor_sepolicy.cil": "old",
            "/system/etc/init/apexd.rc": "old", "/system/etc/init/vold.rc": "  reboot_on_failure x\n",
            "/system/etc/init/hw/init.usb.rc": "service adbd /system/bin/adbd\n",
            "/system/etc/init/adbd.rc": "service adbd /system/bin/adbd\n",
            "/system/etc/permissions/android.hardware.bluetooth.xml": "<permissions>\n</permissions>\n",
            "/system/system_ext/etc/selinux/system_ext_sepolicy.cil": "old",
            "/system_ext/etc/selinux/system_ext_sepolicy.cil": "stock",
            "/product/media/bootanimation.zip": "old", "/system/product/media/bootanimation.zip": "old",
        }
        settings = assemble.known_settings()
        for profile, overrides in (("gsi", {}), ("hzos", {}), ("hzos", {"data": "plain"}),
                                   ("hzos", {"sensors": "shim", "tracking": "1", "vendor_wifi": "1"})):
            with self.subTest(profile=profile, **overrides):
                directory = assemble.PROFILES / profile
                spec = assemble.json.loads((directory / "profile.json").read_text(encoding="utf-8"))
                overlay = "\n[]\n".join((assemble.PROFILES / p).read_text(encoding="utf-8") for p in spec["overlay"])
                config = assemble.make_config((directory / "boot.cfg").read_text(encoding="utf-8"),
                                              {"target_dm": "*", **overrides}, settings)
                self.boot(config, overlay, image, {n: "patched:" + n for n in spec["payload"]})
                self.assertIn("second-stage done", self.out, self.log)
                self.assertIn("result=applied", self.log)
                self.assertIn(" skipped=0 failed=0", self.log)
                if overrides.get("sensors") == "shim":
                    self.assertIn('    setenv LD_PRELOAD "/odm/bin/vrsensorsctl /odm/bin/display_tool"', self.content(sensors))
                    self.assertEqual(self.content("/odm/bin/trackingservice"), "patched:trackingservice")
                    vintf = self.content("/odm/etc/vintf/manifest/hal_tracking_manifest.xml")
                    self.assertEqual((vintf.count("<hal "), vintf.count("</manifest>")), (12, 1))
                    ElementTree.fromstring(vintf)
                    self.assertIn("setenv LD_PRELOAD", self.content(odm + "odm.trackingservice.rc"))
                    self.assertEqual(self.content("/odm/bin/vrsensorsctl"), "patched:libmetalogshim.so")
                else:
                    self.assertEqual(self.content(sensors), "on boot\n    start x\n")
                    self.assertEqual(self.content(wifi), "on boot\n    start x\n")
                self.assertNotIn("surfaceflinger", self.content("/vendor/etc/init/hw/init.kona.rc"))
                self.assertEqual("fileencryption" in self.content("/vendor/etc/fstab.hollywood"),
                                 overrides.get("data") != "plain")
                gsi = profile == "gsi"
                self.assertEqual(self.content("/system/etc/init/apexd.rc"), "patched:apexd.rc" if gsi else "old")
                features = ElementTree.fromstring(self.content("/system/etc/permissions/android.hardware.bluetooth.xml"))
                self.assertEqual(sorted(f.get("name") for f in features),
                                 ["android.hardware.wifi", "android.hardware.wifi.direct"] if gsi else [])
                self.assertEqual(self.content("/system_ext/etc/selinux/system_ext_sepolicy.cil"),
                                 "patched:system_ext_sepolicy.cil" if gsi else "stock")


if __name__ == "__main__":
    unittest.main()
