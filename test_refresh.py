"""Offline contract tests. No Xcode, login, device or configured project needed."""
import datetime as dt
import importlib.util
import json
from pathlib import Path
import plistlib
import sys
import tempfile
import unittest
from unittest.mock import patch


def guard(event, args):
    if event in ("subprocess.Popen", "os.system", "os.posix_spawn", "os.exec") or event.startswith("socket."):
        raise AssertionError("offline test denied " + event)


if __name__ == "__main__":
    sys.addaudithook(guard)

spec = importlib.util.spec_from_file_location("refresh", Path(__file__).with_name("refresh.py"))
r = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)


class Offline(unittest.TestCase):
    def mock(self, obj, key, **kw):
        p = patch.object(obj, key, **kw)
        self.addCleanup(p.stop)
        return p.start()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.mock(r, "ROOT", new=root)
        self.mock(r.log, "error")
        self.spawn = self.mock(r.subprocess, "Popen", side_effect=AssertionError("unexpected process"))
        self.tool = self.mock(r, "run", side_effect=self.reply)
        self.now = 2000000000
        self.clock = self.mock(r.time, "time", return_value=self.now)
        self.project = root / "Fixture.xcodeproj"
        self.project.mkdir()
        self.job = dict(id="one", enabled=False, scheme="Fixture", project=str(self.project),
                        udid="0"*8 + "-" + "0"*16, bundle="invalid.example.fixture",
                        team="Z"*10, lockPath=["locked"], unlockedValue=False)
        self.doc = dict(developerDir=str(root), jobs=[self.job])
        self.exp = self.now + r.HOUR
        self.approved = True
        self.locked = False
        self.present = True
        self.sign_error = False
        self.lost = False
        self.installs = []
        self.wrong = None
        self.app = self.product("one")
        self.assertEqual(self.cmd("register", "one", str(self.app)), 0)
        self.job["enabled"] = True
        self.exp = self.now + 7*24*r.HOUR
        self.tool.reset_mock()

    def tearDown(self):
        self.spawn.assert_not_called()

    def product(self, name):
        app = r.ROOT / "products" / name / "Fixture.app"
        app.mkdir(parents=True)
        (app / "Info.plist").write_bytes(plistlib.dumps(dict(CFBundleIdentifier=self.job["bundle"],
            CFBundlePackageType="APPL", CFBundleSupportedPlatforms=["iPhoneOS"])))
        return app

    def cmd(self, *args):
        return r.dispatch(self.doc, list(args))

    def state(self, name="one"):
        return json.loads((r.ROOT / ("state-" + name + ".json")).read_bytes())

    def reply(self, stage, args, seconds=45):
        if stage == "request approval":
            return b"approved" if self.approved else b"declined"
        c = self.job
        def arg(k):
            return args[args.index(k)+1]
        if args[1] == "devicectl":
            u = arg("--device")
            if args[3] == "install":
                self.assertEqual(args[4], "app")
                self.installs.append(u)
                if self.lost:
                    raise r.Stop("lost acknowledgement")
                result = {}
            elif args[4] == "lockState":
                result = dict(locked=self.locked)
            elif args[4] == "apps":
                result = dict(apps=[dict(bundleIdentifier=c["bundle"], teamIdentifier=c["team"])]
                              if self.present else [])
            else:
                raise AssertionError(args)
            Path(arg("--json-output")).write_text(json.dumps(dict(info=dict(outcome="success"), result=result)))
            return b""
        if stage == "check signing settings":
            self.assertNotIn("-allowProvisioningUpdates", args)
            t = dict(DEVELOPMENT_TEAM="Q"*10 if self.wrong == "settings" else c["team"],
                     PRODUCT_BUNDLE_IDENTIFIER=c["bundle"], CODE_SIGN_STYLE="Automatic",
                     PLATFORM_NAME="iphoneos", PRODUCT_TYPE="com.apple.product-type.application",
                     TARGET_BUILD_DIR=arg("-derivedDataPath"), FULL_PRODUCT_NAME=self.app.name)
            return json.dumps([dict(buildSettings=t)]).encode()
        if stage == "Xcode build and automatic signing":
            self.assertIn("-allowProvisioningUpdates", args)
            self.assertNotIn("-allowProvisioningDeviceRegistration", args)
            if self.sign_error:
                raise r.Stop("signing unavailable")
            return b""
        if stage == "verify signature":
            return b""
        e = {"application-identifier": c["team"] + "." + c["bundle"],
             "com.apple.developer.team-identifier": c["team"], "get-task-allow": True}
        if stage == "read entitlements":
            self.assertIn("--xml", args)
            if self.wrong == "bundle":
                e["application-identifier"] += ".other"
            return plistlib.dumps(e)
        if stage == "decode profile":
            return plistlib.dumps(dict(ExpirationDate=dt.datetime.fromtimestamp(
                self.exp, dt.timezone.utc).replace(tzinfo=None), TeamIdentifier=[c["team"]],
                Entitlements=e, ProvisionedDevices=[] if self.wrong == "device" else
                [j["udid"] for j in self.doc["jobs"]]))
        raise AssertionError(stage)

    def test_decline_prevents_build_and_install(self):
        self.approved = False
        self.assertEqual(self.cmd("tick"), 1)
        self.assertFalse(self.installs)
        stages = [call.args[0] for call in self.tool.call_args_list]
        self.assertIn("request approval", stages)
        self.assertNotIn("check signing settings", stages)
        self.assertNotIn("Xcode build and automatic signing", stages)

    def test_success_skips_next_tick(self):
        self.assertEqual(self.cmd("tick"), 0)
        self.assertEqual(self.installs, [self.job["udid"]])
        self.assertEqual(self.state()["expires"], self.exp)
        self.tool.reset_mock()
        self.assertEqual(self.cmd("tick"), 0)
        self.tool.assert_not_called()

    def test_disabled_and_check_are_local(self):
        self.job["enabled"] = False
        self.assertEqual(self.cmd("tick"), 0)
        self.assertEqual(self.cmd("check"), 0)
        self.tool.assert_not_called()

    def test_preview_does_not_commit(self):
        before = self.state()
        self.assertEqual(self.cmd("preview", "one"), 0)
        self.assertEqual(before, self.state())
        self.assertFalse(self.installs)

    def test_duplicate_rejected(self):
        self.doc["jobs"].append(dict(self.job, id="two", team="X"*10))
        with self.assertRaises(r.Stop):
            self.cmd("tick")
        self.tool.assert_not_called()

    def test_pin_drift(self):
        for key, value in (("team", "X"*10), ("bundle", "invalid.example.other"),
                           ("udid", "1"*40), ("scheme", "Other")):
            with patch.dict(self.job, {key: value}):
                self.assertEqual(self.cmd("tick"), 1)
        self.tool.assert_not_called()

    def test_missing_app_or_locked(self):
        for self.locked, self.present in ((True, True), (False, False), (0, True)):
            self.assertEqual(self.cmd("tick"), 1)
            self.clock.return_value += 901
        self.assertFalse(self.installs)

    def test_offline_then_awake_after_expiry(self):
        with patch.object(r, "device", side_effect=r.Stop("offline")):
            self.assertEqual(self.cmd("tick"), 1)
        self.assertFalse(self.installs)
        self.assertEqual(self.cmd("tick"), 0)
        self.tool.assert_not_called()
        self.clock.return_value += 2*r.HOUR
        self.assertEqual(self.cmd("tick"), 0)
        self.assertEqual(self.installs, [self.job["udid"]])

    def test_reused_profile(self):
        self.exp = self.state()["expires"]
        self.assertEqual(self.cmd("tick"), 1)
        self.assertFalse(self.installs)

    def test_bad_target_entitlement_or_device(self):
        for self.wrong in ("settings", "bundle", "device"):
            self.assertEqual(self.cmd("tick"), 1)
            self.clock.return_value += 4*r.HOUR
        self.assertFalse(self.installs)

    def test_signing_backoff(self):
        self.sign_error = True
        self.assertEqual(self.cmd("tick"), 1)
        self.tool.reset_mock()
        self.assertEqual(self.cmd("tick"), 0)
        self.tool.assert_not_called()
        self.sign_error = False
        self.clock.return_value += r.HOUR + 1
        self.assertEqual(self.cmd("tick"), 0)
        self.assertEqual(len(self.installs), 1)

    def test_ambiguous_install_blocks_replay(self):
        self.lost = True
        self.assertEqual(self.cmd("tick"), 1)
        self.assertIn("pending", self.state())
        self.clock.return_value += 24*r.HOUR
        self.assertEqual(self.cmd("tick"), 1)
        self.assertEqual(len(self.installs), 1)
        self.job["enabled"] = False
        self.assertEqual(self.cmd("reconcile", "one", str(self.app)), 0)
        self.assertNotIn("pending", self.state())

    def test_independent_devices(self):
        second = dict(self.job, id="two", udid="1"*40, enabled=False)
        self.doc["jobs"].append(second)
        self.exp = self.now + r.HOUR
        self.assertEqual(self.cmd("register", "two", str(self.product("two"))), 0)
        second["enabled"] = True
        self.exp += 5*24*r.HOUR
        self.job["scheme"] = "Changed"
        self.assertEqual(self.cmd("tick"), 1)
        self.assertEqual(self.installs, [second["udid"]])
        self.assertEqual(self.state("two")["expires"], self.exp)
        self.assertNotEqual(self.state()["expires"], self.exp)


if __name__ == "__main__":
    unittest.main()
