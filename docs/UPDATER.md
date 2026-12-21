# Signed desktop updater (validation gate)

Ordinary unsigned previews never query the signed Tauri updater or install a downloaded binary automatically. They can discover an official newer preview from public GitHub Releases and open its release page for a user-controlled graphical installer download. Builds carry the CI source SHA so a later-published older commit is not offered as an upgrade. The desktop checks at startup and every six hours; the Updates dialog supports manual checks and an opt-out. Checks use anonymous public metadata, do not send workspace data, and are cached for five minutes. Network errors are shown as unavailable, not current. A signed build embeds the public verification key and enables only the native, local-window update commands. The fixed endpoint is the stable GitHub Releases latest.json; update candidates must be from this repository. Tauri verifies signed bytes and signed version before the backend is stopped. The renderer asks for consent and blocks updates while tasks are active. User data and SSH identity paths are outside the installation directory.

## One-time maintainer provisioning (never end users)

1. On a trusted owner computer, install the repository's build tools and dependencies. Create a private, access-restricted directory outside the checkout. Generate a **password-protected** Tauri updater key there using `npm run tauri -- signer generate -w /absolute/private/path/axon.key` (replace path for your OS). Do not use an empty password, send the key in chat, commit it, or generate a production key on a hosted runner. Back up the encrypted private key and password separately.
2. In the GitHub repository Settings → Environments, create `desktop-signing`. Restrict deployments to main and configure required reviewers if available. Sign in with GitHub CLI on the trusted owner computer.
3. Run `python scripts/setup_updater_signing.py /absolute/private/path/axon.key`. The helper checks the key/password and refuses to overwrite an existing configuration. It streams secrets to GitHub CLI through stdin, and sets the public key as a variable. Alternatively manually configure these environment entries in GitHub: secrets `TAURI_SIGNING_PRIVATE_KEY`, `TAURI_SIGNING_PRIVATE_KEY_PASSWORD`, variable `AXON_UPDATER_PUBLIC_KEY` (the contents of the .pub file). Never share private material.
4. Manually run Axon signed updater preparation on main. Inspect the platform candidates and signatures; these are test artifacts, not a public release. A stable release must use a new version, verify both platform signatures and signed version metadata, and pass installed signed update tests, invalid/tampered package rejection, downgrade rejection, interruption and state preservation. Only then publish a stable GitHub Release with platform assets and latest.json containing version, date, per-platform URL and signature. Do not publish a stable manifest with missing or unverified signatures.

The signing workflow has no release-write permission. Automatic stable publication is deliberately blocked until an owner-approved, end-to-end signed update gate exists. Windows Authenticode and Apple signing/notarization are distinct from Tauri's update authentication and require separate credentials. Existing unsigned previews cannot become signed automatically and will need a one-time installation of the first signed version.

### One-time local key generation shortcut

Once Node/npm dependencies and GitHub CLI are installed and the protected environment exists, use a **new dedicated private directory** outside your checkout. On Windows PowerShell, for example:

```powershell
python scripts/setup_updater_signing.py --generate "$HOME\.axon-signing\axon.key"
```

On macOS:

```bash
python3 scripts/setup_updater_signing.py --generate "$HOME/.axon-signing/axon.key"
```

The interactive helper restricts the fresh directory and key, uses Tauri's password prompt, verifies the key can sign, checks matching public/private key IDs, and places credentials in the protected environment through the local authenticated GitHub CLI. If you only want to generate and back up the key now, use `--generate-only`; rerun with the key path and no flag to provision GitHub later. Never rerun generation against an existing key directory, and do not put key material in chat.

The manual signed workflow now builds both platform candidates, runs installed-payload smoke tests, and independently checks final update bytes and the authenticated version comment using minisign on a separate Linux runner. It stages the final EXE, DMG, update archive, detached signatures, SHA256SUMS.txt and latest.json; no release-write permission is granted. The standalone updater signature verification workflow uses disposable test keys and checks wrong-key, tampered-byte and wrong-version rejection. These are not a substitute for an actual signed installed version-to-version upgrade on both target OSes. The manifest is a candidate for a new unique release version, not an invitation to publish before the remaining gates pass.
