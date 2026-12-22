# Independent Windows x64 stable channel

Run **Axon Windows signed stable channel** on main and approve the existing
`desktop-signing` environment. The first candidate is 0.2.0. It builds NSIS
with the existing Tauri key, runs installed-runtime smoke, independently
verifies the binary and authenticated version using minisign, retrieves
the protected 0.1.1 baseline (never publishes it), and actually installs
both versions on a disposable Windows VM using the existing real workspace,
Reader, checkpoint, artifact, SSH identity and audit preservation harness.
Future releases use the previously published Windows signed release.

This is not a substitute for actual in-app Tauri check/download/install/restart
acceptance. Before enabling publication, a maintainer must perform and record
real Windows GUI updater acceptance for the source SHA using an isolated
signed test setup, including tamper/wrong-version rejection, interruption,
restart and retained state. Do not publish a test manifest or expose private
keys just to perform this test. The **Axon Windows GUI updater acceptance** workflow now builds both real
NSIS versions in detached worktrees: pinned Phase 13 source with 0.1.1
metadata and exact candidate source 0.2.0. It uses a distinct fixture app
identifier and ephemeral private key, changes only the fixed updater origins
to a loopback HTTP server in those fixture worktrees, and never enables
insecure transport or remote debugging in a production build. Linux
independently checks both fixture signatures and signed versions; a fresh
Windows hosted VM installs the prior fixture, attaches to its actual WebView2
through loopback-only CDP configured via Tauri WebView environment options
(not an environment override that elevated WebView2 can ignore). Startup
checks the port, process exit and exact local page origin without logging
credentials. It exercises UI buttons and consent without mocking native commands. It tests full-byte tampering, signed-version mismatch,
interrupted transfer, valid signed install, automatic restart (no manual
launch), downgrade and wrong Windows channel rejection, and retained
workspace, SQL checkpoint, artifact, SSH identities and audit history.
This is real GUI/update behavior with test-only signed packages, not execution
of production-key signed binaries in a GUI; the separate production signing
and installed native upgrade gates remain mandatory. It runs on PRs and is
called again inside the protected main Windows workflow. Publication checks
the same-run exact-SHA GUI report and plan digest, in addition to the
owner acceptance variable. This first-release procedure is explicitly pinned
to 0.1.1→0.2.0; review a new prior source/version for future releases. Do not set the acceptance
variable based on CI installer tests. Owner sets protected repository
variables `AXON_WINDOWS_STABLE_RELEASE_ENABLED=1` and
`AXON_WINDOWS_UPDATER_ACCEPTED_SHA=<exact tested main SHA>` only after
acceptance. Re-run on that exact main source, approve the protected jobs.
Changing source requires renewed acceptance. The existing two-platform
`AXON_NATIVE_UPDATER_ACCEPTED` remains independent and unchanged.

The publisher requires exact-main common and Windows regression jobs,
governance, signature verification, independent authenticated candidate and
baseline, a digest-pinned native test report, and the complete GUI acceptance report
from the same run. It
reserves `windows-v0.2.0`, creates a draft, uploads the EXE, signature,
Windows manifest and checksums, verifies remote digests and source tag,
then publishes as a full Windows-only release with GitHub Latest disabled.
It advances `windows-stable-feed/latest.json` by normal branch commit;
the manifest links only to the immutable version-specific assets. The
global `latest.json` filename is not included. A failed partial publication,
unexpected feed state, or existing tag/draft requires maintainer review;
never overwrite assets or force the feed branch.

Users of unsigned previews or the dual-channel build must manually install
the Windows signed channel once; subsequent Windows-channel updates use its
fixed feed. Tauri update signatures do not provide Windows Authenticode
publisher trust. Follow operating-system security policy; do not disable it.
The dual-platform channel and private original bootstrap artifacts remain
intact.
