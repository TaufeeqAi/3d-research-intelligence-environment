# The updater signing key leaked

No alert. Signs: a release nobody made, or the key was seen outside its secret store.

## What it means

Installed desktop apps accept an update when two things are true: it comes from the latest release of this project on GitHub, and it is signed with the updater key. Whoever has only the key cannot reach the apps. Whoever has the key **and** may publish releases can run any program on the computers of all users.

## Check

1. Which releases exist, and who published them?

   ```sh
   gh release list
   gh api repos/{owner}/{repo}/releases --jq '.[] | [.tag_name, .author.login, .published_at] | @tsv'
   ```

2. Does the latest one belong to a run of the workflow that somebody approved?

   ```sh
   gh run list --workflow release-desktop.yml
   ```

3. Who may publish releases or read the secrets of the environment `desktop-release`?

## Fix

1. **A foreign release exists:** keep a copy of its files as evidence, then delete the release. Apps ask for the latest one, so the previous one counts again. This is a SEV1 incident. Users who installed it must be told to reinstall the app and to treat their computer as compromised.
2. Close the way in: remove `TAURI_SIGNING_PRIVATE_KEY` and `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` from the environment, end the sessions and tokens of the GitHub account in question, and check its second factor.
3. Make a new key on a trusted machine. Write it to a place outside the repository.

   ```sh
   pnpm --filter @research/desktop tauri signer generate -w <path outside the repository>
   ```

4. Publish **one** release that contains the new public key (`plugins.updater.pubkey` in `tauri.conf.json`) and is still signed with the **old** private key. Installed apps accept nothing else.
5. Leave it as the latest release until most users have it. Set `RESEARCH_MIN_DESKTOP_VERSION` to its version, so that older apps ask for the update.
6. From the next release on, sign with the new key. Destroy the old one. Whoever missed the release of step 4 has to install the app again by hand. Say so in the release notes.

## Escalate

At once, to the maintainer who holds the offline copy of the key. If only the key leaked and the GitHub account is safe: SEV2. If both: SEV1.
