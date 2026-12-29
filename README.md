# iOS Refresh

A macOS user LaunchAgent that periodically checks whether an existing iOS development app needs a newer provisioning profile. One configuration can cover several Xcode projects, shared schemes and physical devices. Each job represents one app on one device. MIT licensed.

**Experimental: neither renewal nor background refresh is guaranteed.** One supervised probe and preview on one Xcode setup reused the existing profile; no live refresh installation has been validated. Review and test locally before enabling.

Eligible builds require an interactive "Allow Once" dialog on the logged-in Mac. It authorizes that attempt's current source build, potential signing changes and, for a live tick, a possible in-place update. Decline, timeout or unavailable dialog stops the attempt. This is not unattended renewal.


## 1. Verify offline first

Use a disposable, offline macOS session with an existing Python 3.9+ interpreter. No Xcode setup, account, Apple tools, device, pairing, configuration, signing assets or LaunchAgent are needed for this step. From the extracted directory, after reviewing the two Python files:

```sh
python3 -I -B test_refresh.py -v
```

If no interpreter is already available, stop rather than accepting a tools download. The command uses only the standard library. The test entry point installs an audit hook before loading the source, rejects socket and process events, mocks the command runner and blocks Popen separately. State, fake products and JSON replies live under a temporary directory. The suite never reads a live configuration. The guard is a test assertion, not a security sandbox.

Expect all tests to report OK. Inspect the assertions for these outcomes:

- A later eligible expiration permits one mocked update. The next tick makes no tool calls.
- Locked or missing devices/apps, wrong settings, identity drift, a profile missing the device and a reused profile cannot cause an update.
- A signing failure backs off. An unknown install result blocks replay until explicit reconciliation.
- Two devices use separate state. A failing job does not prevent its healthy neighbor from updating.
- Disabled jobs, duplicate targets and preview behavior have explicit checks.

Tests exercise policy and argument handling against synthetic responses. They cannot validate Apple's actual JSON, account behavior, certificate issuance, installation, data retention or launchd scheduling. **Never use preview as the offline test.** It can make account changes.

## 2. Decide if this fits

Use only your own already-installed standalone iOS development apps, one app build target per shared scheme, Debug, automatic signing, a matching team prefix and explicit application identifier. Requires a full Xcode with xcodebuild, devicectl JSON support, codesign, security and an existing Apple-provided Python 3.9+. No dependency installation. Workspaces, multiple build targets per scheme, extensions, embedded apps, manual signing, distribution builds, simulators and wildcard profiles are outside scope.

Use trusted, stable local source without external dependencies, unreviewed scripts or custom scheme actions. Building runs project code under your user account. The project path and scheme are pinned but the source revision is not. A new checkout, edited code or database migration could change the app or its data. Avoid simultaneous edits, Xcode runs and other installers. Review updates before using them. Use a separate stable checkout if necessary.

**Data boundary.** Only an in-place devicectl device install app is requested. There is no uninstall, app launch, forced quit, data deletion, profile removal, keychain manipulation or fallback to another team/device. Back up important records before enabling. Updates can interrupt a session. App migrations, OS failures and races with other installers can affect data. Stop if iOS or Xcode suggests removing the existing app.

The agent requires an exact operator-confirmed installed product as a baseline. It looks up the installed bundle before building and before installing, compares team/application identifiers if exposed, and validates the signed candidate's app ID, team, development entitlements, profile device membership and expiration. Device listings may omit signing identity and expiry. In that case it relies on the confirmed baseline and iOS update enforcement. It cannot independently read back installed profile expiry or atomically enforce app presence during installation. A successful command is recorded as an acknowledgement, not independent proof the app launches. Never replace or remove the app independently while enabled.

## 3. Understand signing before connecting

Apple's Personal Team profiles expire seven days **from issuance**. Reinstalling with the same profile does not extend that date. Xcode may reuse cached profiles until near or after expiry. Only a newly signed product with a sufficiently later embedded expiry qualifies. There is no guaranteed early renewal trigger. Expect possible launch gaps. Apple also limits free App IDs, device registrations and installed apps. Check Apple's current rules below.

Both preview and an eligible live build use **xcodebuild -allowProvisioningUpdates**. Automatic signing may create or change App IDs, profiles and certificates, even if no installation follows. A new profile can reuse a valid certificate. Missing private keys, expired certificates, device registration expiry, account limits and capability changes may need your intervention. No explicit revocation or certificate replacement request is issued. The device registration flag is omitted. Xcode and Apple control signing asset lifecycle. Do not assume every change prompts. Review any replacement or revocation prompt carefully. Revoking a certificate invalidates profiles using it and can affect other apps. If automatic asset management is unacceptable, do not preview or enable jobs.

No Apple credentials, tokens or passwords are accepted or stored by this program. Xcode uses its existing account and login keychain. Account login, 2FA, terms, private key access, local network permission, pairing, trust, developer authorization or device unlock may need interactive attention. No prompts are automated. Never disable security checks, grant broad access or run with elevated privileges. If prerequisites are missing, leave the job disabled.

## 4. Prepare a private runtime copy

The remaining steps are for local setup after offline review. Start in the extracted directory. Use a fresh, user-only directory outside the repository. Stop if either destination exists and inspect the existing installation first. Keep the same shell for later snippets.

```sh
umask 077
D="$HOME/Library/Application Support/iOSRefresh"
P="$HOME/Library/LaunchAgents/org.iosrefresh.agent.plist"
J="gui/$(id -u)"
mkdir -p "$HOME/Library/Application Support" "$HOME/Library/LaunchAgents"
mkdir "$D" && cp refresh.py org.iosrefresh.agent.plist.in "$D/" &&
  cp config.example.json "$D/config.json"
```

Choose the existing Xcode installation for this shell only by setting DEVELOPER_DIR to its absolute developer directory. Review the commands available on this version:

```sh
export DEVELOPER_DIR='<ABSOLUTE_XCODE_DEVELOPER_DIRECTORY>'
PY="$(xcrun --find python3)"
"$PY" --version
xcrun xcodebuild -version
xcrun xcodebuild -help
xcrun devicectl help device info lockState
xcrun devicectl help device info apps
xcrun devicectl help device install app
iosrefresh() { "$PY" -I -B "$D/refresh.py" "$@"; }
```

Verify PY is an absolute Apple-provided interpreter path. If tools are absent, stop. In the private plist copy replace __ABSOLUTE_APPLE_PYTHON3__ with the value of PY and __ABSOLUTE_REFRESH_PY__ with the absolute path to the private refresh.py. XML-escape any special characters. launchd does not expand variables. The script sets DEVELOPER_DIR from config.json for child tools.

## 5. Register an app or add another device

For each new app or device, append one copy of the example job to the private jobs array. Keep existing jobs intact. No source edits or extra LaunchAgents are necessary. Pause scheduling before config edits, especially if an earlier job might be running. Edit only the private copy. Replace every placeholder. The shipped example deliberately fails validation.

| Field | Required value |
| --- | --- |
| developerDir | Top-level absolute Xcode developer directory for all jobs |
| id | Unique stable name, lowercase letter first, then lowercase letters, digits, hyphen or underscore, at most 48 characters |
| enabled | Boolean false until registration and review are complete |
| project | Absolute path to the existing .xcodeproj directory |
| scheme | Exact shared scheme name |
| team | Existing 10-character uppercase alphanumeric development team ID |
| bundle | Exact installed bundle identifier |
| udid | Physical hardware UDID from Xcode Devices and Simulators, not a nickname or CoreDevice UUID |
| lockPath | JSON array of successive keys under result for the current lock state |
| unlockedValue | Exact scalar value observed when unlocked, preserving its JSON type |

Reuse the same project and scheme with a different id and UDID for another device. A different app on the same device needs its own id and bundle. Duplicate device/bundle pairs are rejected even across teams. Invalid configuration stops the whole pass. An individual runtime failure leaves other jobs eligible.

### Verify the lock field per device

Use the already paired phone. For wireless testing disconnect USB and confirm Xcode sees it on the local network. Capture while unlocked and then while locked. Keep these outputs private.

```sh
U='<HARDWARE_UDID>'
T="$(mktemp -d)"
xcrun devicectl device info lockState --device "$U" --json-output "$T/open.json"
plutil -p "$T/open.json"
# Lock the screen before the next capture.
xcrun devicectl device info lockState --device "$U" --json-output "$T/locked.json"
plutil -p "$T/locked.json"
```

Use only a verified current-lock indicator. For instance, if result.locked actually switches from false to true, use ["locked"] and false. Never substitute “unlocked since boot” or passcode configuration. If ambiguous, leave disabled. Verify info.outcome is success, result.apps contains bundleIdentifier in the apps query, and codesign -d --entitlements - --xml produces a plist. Unknown schemas should be reviewed before deployment.

### Baseline and acceptance

```sh
ID='<JOB_ID>'
APP='<ABSOLUTE_PATH_TO_EXACT_INSTALLED_APP_PRODUCT>'
iosrefresh validate
iosrefresh probe "$ID"
# Unlock the phone and repeat. The locked probe must fail.
iosrefresh probe "$ID"
iosrefresh register "$ID" "$APP"
iosrefresh check
tail -n 40 "$D/refresh.log"
```

Validate checks structure locally. Probe queries the device without building or installing. Register requires a disabled job, checks the phone and local signature/profile, and records expiry. A random fresh build with the same version is insufficient. If uncertain, perform a supervised in-place Xcode Run with the original identity, verify records and use that exact signed product from Products → Show in Finder. No reliable baseline means no unattended operation.

Optional: **iosrefresh preview "$ID"** queries the phone and performs a real automatically signed build even for a disabled job and outside the window. It never installs or advances state. Reused profiles should be rejected. Confirm the build target and review any prompts.

Set enabled to true only for reviewed jobs. Run validate again. **iosrefresh tick is live for all enabled jobs.** Outside the window it skips device and build work. For a first supervised update, keep only the desired job enabled, let it become due naturally, back up data, unlock the phone, run tick, then check. Verify records on the device and repeat tick to confirm no second update. Do not manipulate the clock or state to force an install.

## 6. Schedule and monitor

Ensure P is unused. Loading can immediately perform a live tick.

```sh
plutil -lint "$D/org.iosrefresh.agent.plist.in" &&
  test ! -e "$P" &&
  cp "$D/org.iosrefresh.agent.plist.in" "$P" &&
  launchctl bootstrap "$J" "$P"
launchctl print "$J/org.iosrefresh.agent"
tail -n 40 "$D/refresh.log"
```

The agent runs at load and every 15 minutes in the logged-in GUI session. Sleep can skip intervals. It does not wake the Mac. Later ticks re-evaluate wall time, even after expiry. Wi-Fi discovery, internet access to Apple, login keychain availability and an unlocked phone all matter. Xcode may also use USB. No network security settings are changed.

Jobs run sequentially with a shared nonblocking lock, per-job build folders and atomic state replacement. Slow jobs delay others. Checks start 48 hours before recorded expiry. Offline or locked checks retry after 15 minutes. Build, signing or unchanged-profile failures wait about three hours, shortened to one hour in the last 12 hours and after expiry. Tool calls have deadlines. Only a later expiry with more than 48 hours remaining qualifies. No notification service is included.

Use iosrefresh check for local UTC deadlines, retry and pending state. Review logs near expiry. One failed job produces a nonzero pass status. Logs rotate at 256 KiB with two backups. Raw command output is suppressed. State, logs, temporary device output, build products and Xcode caches can contain private metadata. Never commit them or paste them into public issues.

## 7. Recovery, pause and removal

Wait for active work to finish before unloading, editing files or making independent installs. To pause, use the same shell variables:

```sh
launchctl bootout "$J/org.iosrefresh.agent"
launchctl print "$J/org.iosrefresh.agent"
```

Confirm the service is absent. Move the installed plist out of LaunchAgents to prevent next-login loading. For a temporary pause with the plist still present, resume with **launchctl bootstrap "$J" "$P"**. For removal, archive the private runtime directory and plist separately. Leave all apps, containers, projects, credentials, profiles, certificates and pairing untouched.

| Symptom | Safe response |
| --- | --- |
| Offline, locked or missed window | Wake the Mac, log in, keep the device awake and unlocked, verify connectivity in Xcode and retry probe. Leave an expired app installed. |
| Signing failed or same expiry | Review Xcode Accounts, signing key, quotas, developer registration and build diagnostics interactively. Wait for a later profile or perform a supervised in-place Run. Never delete profiles or revoke keys to force renewal. |
| Pending or uncertain install | An interrupted request may already have succeeded. The job blocks replay. Pause, disable that job, verify the exact installed product or perform a supervised same-identity Run. Confirm saved data. Then use iosrefresh reconcile "$ID" "$APP" with that confirmed product and check before re-enabling. |
| Independent Xcode update | Pause and reconcile the affected disabled job as above. Reconcile replaces the operator baseline, never installs, and cannot change pins. |
| Changed pins, missing app or corrupt state | Stop and investigate. Restore known-good configuration or state from a private backup. Do not hand-edit expiry or clear pending. If state is lost, verify the actual installation before registering again. Retire a job by removing its config entry while paused. Keep its state archived and never reuse its id for another identity. |
| No log or unexpected schema | Inspect launchctl print, Console, interpreter and plist paths, background item permissions and Xcode version. Check the lock mapping and device JSON again. Do not bypass prompts or relax validation. |

## Contributing

Submit minimal changes with new offline tests. Use synthetic fixtures only. Review the diff for private data and keep runtime files outside the checkout. Contributions are under the MIT license in LICENSE. This independent project is not affiliated with Apple.

- [Personal Team limits and expiration](https://developer.apple.com/help/account/basics/about-your-developer-account/)
- [Xcode device commands](https://developer.apple.com/documentation/xcode/interacting-with-devices-using-the-command-line)
- [Development provisioning](https://developer.apple.com/help/account/provisioning-profiles/create-a-development-provisioning-profile/)
- [Certificate revocation](https://developer.apple.com/help/account/certificates/revoke-a-certificate/)
- [Provisioning profile internals](https://developer.apple.com/documentation/technotes/tn3125-inside-code-signing-provisioning-profiles)
- Check local xcodebuild -help, xcrun devicectl help, man launchd.plist and man launchctl for your release.
