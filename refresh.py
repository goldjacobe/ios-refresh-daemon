"""Profile-aware iOS development updates for a user LaunchAgent."""
import datetime as dt
import fcntl
import json
import logging
import math
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import plistlib
import re
import signal
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parent
HOUR = 3600
WINDOW = 48 * HOUR
X = "/usr/bin/xcrun"
log = logging.getLogger("refresh")


class Stop(Exception):
    pass


def need(ok, why):
    if not ok:
        raise Stop(why)


def stamp(t):
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).isoformat()


def save(path, s):
    tmp = path.with_suffix(".new")
    with tmp.open("w") as f:
        json.dump(s, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def run(stage, args, seconds=45):
    # Keep tool output (potentially sensitive) out of persistent logs.
    log.info("start %s", stage)
    with tempfile.TemporaryFile() as out:
        p = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=out,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            p.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            p.wait()
            raise Stop(stage + " timed out")
        need(p.returncode == 0, f"{stage} failed ({p.returncode})")
        out.seek(0)
        return out.read()


def unique(pairs):
    obj = dict(pairs)
    need(len(obj) == len(pairs), "duplicate JSON field")
    return obj


def validate(doc):
    need(set(doc) == {"developerDir", "jobs"}, "expected developerDir and jobs")
    d = doc["developerDir"]
    need(isinstance(d, str) and Path(d).is_absolute() and "<" not in d, "set developerDir")
    jobs = doc["jobs"]
    need(isinstance(jobs, list) and jobs, "expected nonempty jobs array")
    names, targets = set(), set()
    keys = {"id", "project", "scheme", "team", "bundle", "udid", "enabled",
            "lockPath", "unlockedValue"}
    for c in jobs:
        need(set(c) == keys, "check job fields")
        for key in keys - {"enabled", "lockPath", "unlockedValue"}:
            v = c[key]
            need(isinstance(v, str) and v.strip() and "<" not in v and "\0" not in v,
                 "missing or placeholder " + key)
        need(type(c["enabled"]) is bool, "enabled must be boolean")
        need(re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", c["id"]), "invalid job id")
        need(re.fullmatch(r"[A-Z0-9]{10}", c["team"]), "invalid team ID")
        need(re.fullmatch(r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", c["bundle"]), "invalid bundle ID")
        need(re.fullmatch(r"(?i)(?:[a-f0-9]{8}-[a-f0-9]{16}|[a-f0-9]{40})",
                          c["udid"]), "expected hardware UDID")
        path = Path(c["project"])
        need(path.is_absolute() and path.suffix == ".xcodeproj", "absolute .xcodeproj required")
        need(not c["scheme"].startswith("-"), "invalid scheme")
        need(isinstance(c["lockPath"], list) and c["lockPath"] and
             all(isinstance(k, str) and k and "<" not in k for k in c["lockPath"])
             and type(c["unlockedValue"]) in (str, bool, int), "configure lock check")
        target = (c["udid"].lower(), c["bundle"].lower())
        need(c["id"] not in names and target not in targets, "duplicate id or device/bundle")
        names.add(c["id"])
        targets.add(target)
    return jobs


def device(c, *args, timeout=35):
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "reply.json"
        stage = "devicectl " + " ".join(args[:2])
        run(stage, [X, "devicectl", "device", *args, "--device", c["udid"],
                    "--timeout", str(timeout), "--json-output", str(path)], timeout + 15)
        r = json.loads(path.read_bytes())
        need(r["info"]["outcome"] == "success", stage + " unsuccessful")
        return r["result"]


def available(c):
    value = device(c, "info", "lockState")
    need(isinstance(c["lockPath"], list) and c["lockPath"], "configure lockPath")
    for key in c["lockPath"]:
        need(isinstance(value, dict) and key in value, "review lockPath against Xcode JSON")
        value = value[key]
    expected = c["unlockedValue"]
    need(type(expected) in (str, bool, int) and type(value) is type(expected)
         and value == expected, "locked or unknown lock state")
    apps = device(c, "info", "apps")["apps"]
    matches = [a for a in apps if a.get("bundleIdentifier") == c["bundle"]]
    need(len(matches) == 1, "existing app not uniquely confirmed")
    a = matches[0]
    for k in ("teamIdentifier", "teamID"):
        if k in a:
            need(a[k] == c["team"], "installed team mismatch")
    if "applicationIdentifier" in a:
        need(a["applicationIdentifier"] == c["team"] + "." + c["bundle"],
             "installed application ID mismatch")


def inspect(c, app):
    need(app.is_dir() and app.suffix == ".app" and not app.is_symlink(), "bad app path")
    need(not any(app.rglob("*.appex")) and not any(app.rglob("*.app")),
         "only a standalone app is supported")
    info = plistlib.loads((app / "Info.plist").read_bytes())
    need(info["CFBundleIdentifier"] == c["bundle"] and info["CFBundlePackageType"] == "APPL"
         and info["CFBundleSupportedPlatforms"] == ["iPhoneOS"], "wrong product")
    run("verify signature", ["/usr/bin/codesign", "--verify", "--strict", "--deep", str(app)])
    ent = plistlib.loads(run("read entitlements", ["/usr/bin/codesign", "-d",
                          "--entitlements", "-", "--xml", str(app)]))
    profile = plistlib.loads(run("decode profile", ["/usr/bin/security", "cms", "-D",
                             "-i", str(app / "embedded.mobileprovision")]))
    for e in (ent, profile["Entitlements"]):
        need(e["application-identifier"] == c["team"] + "." + c["bundle"]
             and e["com.apple.developer.team-identifier"] == c["team"]
             and e["get-task-allow"] is True, "wrong signed identity or development rights")
    need(profile["TeamIdentifier"] == [c["team"]] and
         c["udid"].lower() in [u.lower() for u in profile["ProvisionedDevices"]],
         "wrong profile team or device")
    exp = profile["ExpirationDate"].replace(tzinfo=dt.timezone.utc).timestamp()
    log.info("embedded profile expires %s", stamp(exp))
    return exp


def approve(c):
    script = """on run argv
set msg to "Job: " & item 1 of argv & return
set msg to msg & "Project: " & item 2 of argv & return
set msg to msg & "Scheme: " & item 3 of argv & return
set msg to msg & "Bundle: " & item 4 of argv & return
set msg to msg & "Device: " & item 5 of argv & return & return
set msg to msg & "Xcode may create or change certificates, App IDs, "
set msg to msg & "or profiles. Current source will be built. "
set msg to msg & "A newer profile may update the app in place. "
set msg to msg & "App data may be affected. Allow this one attempt?"
set answer to display dialog msg with title "iOS Refresh" ¬
    buttons {"Not now", "Allow Once"} default button "Not now" ¬
    cancel button "Not now" giving up after 120
if gave up of answer then return "declined"
if button returned of answer is "Allow Once" then return "approved"
return "declined"
end run"""
    result = run("request approval", ["/usr/bin/osascript", "-e", script,
                 c["id"], c["project"], c["scheme"], c["bundle"], c["udid"]], 135)
    need(result.strip() == b"approved", "approval not granted")


def build(c):
    need(Path(c["project"]).is_dir(), "project inaccessible")
    dd = ROOT / "products" / c["id"]
    args = [X, "xcodebuild", "-project", c["project"], "-scheme", c["scheme"],
            "-configuration", "Debug", "-destination", "platform=iOS,id=" + c["udid"],
            "-destination-timeout", "30", "-derivedDataPath", str(dd),
            "-disableAutomaticPackageResolution", "-skipPackageUpdates"]
    settings = json.loads(run("check signing settings", args + ["-showBuildSettings", "-json"], 120))
    targets = [r["buildSettings"] for r in settings]
    need(len(targets) == 1, "use a single app build target")
    t = targets[0]
    for key, expected in dict(DEVELOPMENT_TEAM=c["team"], PRODUCT_BUNDLE_IDENTIFIER=c["bundle"],
                              CODE_SIGN_STYLE="Automatic", PLATFORM_NAME="iphoneos",
                              PRODUCT_TYPE="com.apple.product-type.application").items():
        need(t.get(key) == expected, "unexpected " + key)
    app = (Path(t["TARGET_BUILD_DIR"]) / t["FULL_PRODUCT_NAME"]).resolve()
    need(ROOT in dd.resolve().parents and dd.resolve() in app.parents, "unexpected build path")
    run("Xcode build and automatic signing", args + ["-allowProvisioningUpdates", "build"], 600)
    return app


def process(c, mode, product=None):
    path = ROOT / ("state-" + c["id"] + ".json")
    pins = {k: c[k] for k in ("udid", "bundle", "team", "project", "scheme")}
    s = json.loads(path.read_text(), object_pairs_hook=unique) if path.exists() else None
    if s is not None:
        need(s["pins"] == pins, "registration changed; refused")
    if mode == "probe":
        available(c)
        log.info("unlocked and existing app found")
        return
    if mode in ("register", "reconcile"):
        need(not c["enabled"], "disable this job before manual registration")
        need((s is None) == (mode == "register"), "register requires new state; reconcile requires existing state")
        available(c)
        exp = inspect(c, Path(product))
        save(path, dict(pins=pins, expires=exp, source="operator-confirmed build", retry=0))
        log.info("recorded operator baseline")
        return
    need(mode in ("check", "tick", "preview"), "unknown operation")
    need(s is not None, "baseline required")
    exp = s["expires"]
    for value in (exp, s["retry"]):
        need(type(value) in (float, int) and math.isfinite(value) and value >= 0, "invalid time in state")
    now = time.time()
    if mode == "check":
        log.info("expires %s; window opens %s; retry after %s; pending=%s",
                 stamp(exp), stamp(exp-WINDOW), stamp(s["retry"]), s.get("pending"))
        return
    need("pending" not in s, "ambiguous install; reconcile manually before resuming")
    live = mode == "tick"
    if live and not c["enabled"]:
        return
    if live and now < max(exp-WINDOW, s["retry"]):
        return
    if live:
        s["retry"] = now + 900
        save(path, s)
    available(c)
    if live:
        s["retry"] = time.time() + (HOUR if exp-time.time() <= 12*HOUR else 3*HOUR)
        save(path, s)
    approve(c)
    app = build(c)
    new = inspect(c, app)
    need(new > exp and new > time.time() + WINDOW, "no useful extension; skipping install")
    if not live:
        log.info("preview eligible; no install")
        return
    s["retry"] = time.time() + 900
    save(path, s)
    available(c)
    need(inspect(c, app) == new, "candidate changed")
    need(new > time.time() + WINDOW, "candidate aged during check")
    s["pending"] = dict(started=stamp(time.time()), expires=new)
    save(path, s)
    # A lost reply may mean iOS committed the update. Never replay blindly.
    try:
        device(c, "install", "app", str(app), timeout=150)
    except Exception:
        log.error("install unconfirmed; automatic installs suspended pending reconciliation")
        raise
    save(path, dict(pins=pins, expires=new, source="devicectl success", retry=0,
              installed=stamp(time.time())))
    log.info("installed in place; profile expires %s", stamp(new))


def dispatch(doc, args):
    jobs = validate(doc)
    mode = args[0] if args else ""
    need((mode in ("validate", "tick", "check") and len(args) == 1)
         or (mode in ("probe", "preview") and len(args) == 2)
         or (mode in ("register", "reconcile") and len(args) == 3),
         "usage: validate | check | tick | probe ID | preview ID | register ID APP | reconcile ID APP")
    if mode == "validate":
        log.info("configuration valid")
        return 0
    if len(args) > 1:
        jobs = [c for c in jobs if c["id"] == args[1]]
        need(jobs, "unknown id")
    failed = 0
    for c in jobs:
        if mode == "tick" and not c["enabled"]:
            continue
        try:
            log.info("[%s] %s", c["id"], mode)
            process(c, mode, args[2] if len(args) == 3 else None)
        except Exception as err:
            log.error("[%s] %s", c["id"], err if isinstance(err, Stop) else type(err).__name__)
            failed = 1
    return failed


def main():
    os.umask(0o077)
    handlers = [RotatingFileHandler(ROOT / "refresh.log", maxBytes=262144, backupCount=2)]
    if sys.stderr.isatty():
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, handlers=handlers, format="%(asctime)s %(message)s")
    with (ROOT / "agent.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log.warning("already running")
            return 1
        try:
            doc = json.loads((ROOT / "config.json").read_text(), object_pairs_hook=unique)
            validate(doc)
            os.environ["DEVELOPER_DIR"] = doc["developerDir"]
            return dispatch(doc, sys.argv[1:])
        except Exception as err:
            log.error("%s", err if isinstance(err, Stop) else type(err).__name__)
            return 1


if __name__ == "__main__":
    sys.exit(main())
