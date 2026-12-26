# Backup and restore

How to back up an installation, how to get it back, and how to know that both work. The design and its reasons are in [ADR-032](../adr/0032-encrypted-backup-sets-and-restore-drill.md).

**Something is lost right now?** Go to [Restore, step by step](#3-restore-step-by-step).

---

## 1. What is backed up, and what is not

One backup is a *set*: a folder that holds the PostgreSQL database and every stored file, encrypted, as they were at one moment.

| | In the set? | Without it |
|---|---|---|
| Database: tenants, papers, claims, evidence, reviews, answers, jobs | yes | Everything is lost. |
| Stored files: uploaded PDFs and the outputs of parsing and extraction | yes | Papers cannot be opened and evidence cannot be shown in its place. |
| Search index, knowledge graph, community index | no, a restore builds them again | Nothing is lost. It takes time, and community reports written by a model cost money again. |
| **Backup key** (private key of age) | **no** | **No set can be read. Every backup is worthless.** Nobody can help. |
| **Credentials master key** (`RESEARCH_CREDENTIALS_KEY`) | **no** | Everything else works. The provider keys that organizations stored cannot be opened and have to be entered again. |
| Passwords of the database roles and of the object store | no | Set new ones; the restore creates the runtime role with the password from its settings. |
| `.env` and the settings of the hosts, the identity provider's own data | no | Keep them in your secret manager or configuration management. |

Keep the two keys **apart from the sets and apart from this installation**: in a password manager, and printed in a safe. Make the backup for two public keys whose private keys are in two places, and losing one is harmless.

---

## 2. Set up backups

**1. Make the key pair**, on a computer that is not the server:

```sh
age-keygen -o research-backup-key.txt        # prints the public key: age1...
```

`age` is in the packages of every Linux distribution, `winget install FiloSottile.age` on Windows. Without installing it: `docker compose -f infrastructure/compose.yaml run --rm --no-deps --entrypoint age-keygen backup`, which prints both keys. Store `research-backup-key.txt` in the two places from section 1 and delete it here.

**2. Choose where the sets go.** Another disk at least, not the one that holds the database. The folder must exist and belong to the user id 10001, which the tool runs as. Others may look into it: they can read `status.json`, and each set is closed to them.

```sh
sudo install -d -o 10001 -m 755 /srv/research-backups
```

**3. Write the settings** to a file that only administrators can read (`/etc/research-backup.env`, mode 600; on Windows for example `C:\ProgramData\research\backup.env`):

```sh
RESEARCH_BACKUP_RECIPIENTS=age1... age1...
RESEARCH_BACKUP_HOST_DIR=/srv/research-backups
# The passwords of this installation, as its compose file expects them:
POSTGRES_OWNER_PASSWORD=...
POSTGRES_APP_PASSWORD=...
OBJECT_STORAGE_ACCESS_KEY=...
OBJECT_STORAGE_SECRET_KEY=...
```

| Setting | Default | Meaning |
|---|---|---|
| `RESEARCH_BACKUP_RECIPIENTS` | none, required | Public keys, separated by spaces or commas. A private key here is refused. |
| `RESEARCH_BACKUP_HOST_DIR` | a Docker volume | Folder on the host for the sets (compose). The tool itself reads `RESEARCH_BACKUP_DIR`. |
| `RESEARCH_BACKUP_KEEP_DAILY`, `_WEEKLY`, `_MONTHLY` | 7, 4, 6 | How many days, weeks and months keep their newest set. |
| `RESEARCH_BACKUP_IDENTITY_FILE` | none | File with the private key. Only for `check` and `restore`. |
| `RESEARCH_BACKUP_PART_BYTES` | 512 MiB | Size of the parts the stored files are packed in. |
| `RESEARCH_BACKUP_RECHECK_SECONDS` | 60 | How long a running deletion gets before a missing file is reported as lost. |

**4. Try it:**

```sh
docker compose --env-file /etc/research-backup.env -f infrastructure/compose.yaml \
  run --rm --build backup create
```

The result names the set and its `digest`. Write the digest down somewhere the backup storage cannot change, for example in the ticket or the monitoring system.

### Schedule

**Linux** (systemd). Set `WorkingDirectory` in the service to the checkout, then:

```sh
sudo cp infrastructure/backup/schedule/research-backup.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now research-backup.timer
sudo systemctl start research-backup.service && journalctl -u research-backup.service -n 30
```

**Windows** (Task Scheduler). It runs while the user is signed in, because Docker Desktop does:

```powershell
./infrastructure/backup/schedule/Register-BackupTask.ps1 -EnvFile C:\ProgramData\research\backup.env
Start-ScheduledTask -TaskName 'Research backup'
```

Both run daily at 02:30, make up for a missed run, and remove expired sets after a successful one.

### Copy the sets to another place

A fire or a break-in takes the server and the disk next to it. Copy the folder to another site every day, with any tool; the sets are encrypted already. A set appears under its final name only when it is complete, so copying can run at any time. Leave out names that start with `.partial-`:

```sh
rclone copy --exclude ".partial-*/**" /srv/research-backups offsite:research-backups
```

Use a target where the server can add but not change or delete (object lock), so that whoever takes over the server cannot take the backups too.

### Is it still working?

`status.json` in the backup folder is written after every run. Set `RESEARCH_BACKUP_STATUS_FILE` of the API to its path, with the folder mounted read-only where the API runs in a container: the API then exports the age of the last good backup, and the alert fires when it is older than 26 hours ([observability](observability.md)). Mount the folder and not the file: the file is replaced, not rewritten.

```json
{
  "format": 1,
  "last_success_at": "2026-12-24T02:31:07+00:00",
  "set_id": "20261224T023000Z-9f2c41",
  "verified": false,
  "last_attempt": { "started_at": "...", "finished_at": "...", "ok": true, "error": null, "set_id": "..." },
  "last_success": {
    "finished_at": "2026-12-24T02:31:07+00:00",
    "set_id": "20261224T023000Z-9f2c41",
    "digest": "...",
    "data_as_of": "2026-12-24T02:30:01+00:00",
    "schema_revision": "0012",
    "objects": 1204,
    "encrypted_bytes": 2147483648,
    "verified": false
  },
  "last_verified": { "set_id": "...", "verified_at": "...", "how": "restore" },
  "sets": { "readable": 16, "unreadable": 0, "oldest": "...", "newest": "..." }
}
```

- `last_success_at`, `set_id` and `verified` are what the API reads. They are absent until the first good backup.
- `last_success` is the last *complete* set in detail. A failed run, or one that found files missing, leaves it and the three keys above alone, and is seen in `last_attempt.ok`.
- `verified` is true when that set was read completely with the private key (`how: "check"`) or restored without a problem (`how: "restore"`).
- `error` is a sentence for an operator and holds no secret.

**Once a month**, read a whole set with the key, on a computer you trust with it. **Once a quarter and before each release**, restore the latest set into an empty installation on another machine, by section 3, and enter it in the [drill log](#7-drill-log).

```sh
docker compose --env-file /etc/research-backup.env -f infrastructure/compose.yaml \
  run --rm --no-deps --user root -v /path/to/research-backup-key.txt:/run/backup-key:ro \
  -e RESEARCH_BACKUP_IDENTITY_FILE=/run/backup-key backup check latest
```

`--user root` is needed where the key file is readable for its owner only, as it should be.

---

## 3. Restore, step by step

Read each step to its end before you do it. Nothing here deletes data unless you name it.

**You need:** the sets (or their copy), the private backup key, `RESEARCH_CREDENTIALS_KEY`, and a checkout of the application in the version that ran, or a newer one.

### Step 1: Stop and look

- Stop the API and the workers, so that nobody works on data that is about to be replaced: `docker compose -f infrastructure/compose.yaml --profile app stop api ingestion-worker`.
- Pause the backup schedule: `sudo systemctl stop research-backup.timer`, or disable the task on Windows.
- Is it really lost? A service that is only down needs no restore: see [Failure modes](failure-modes.md). Only the search index is gone? `pnpm api:cli reindex --rebuild` for each workspace, nothing else.
- **Do not delete the damaged volumes.** If the disk allows it, keep them until the restore is accepted.

### Step 2: Start empty services

On the same machine with new volumes, or on another one. With the compose file of this repository, a second project name gives new, empty volumes; the old project must be stopped first, because both use the same ports:

```sh
docker compose -f infrastructure/compose.yaml stop
docker compose -p research-restored --env-file /etc/research-backup.env \
  -f infrastructure/compose.yaml up -d --wait postgres qdrant object-storage
```

Use `-p research-restored` in every command from here on, and afterwards for as long as the installation lives.

### Step 3: Choose the set

```sh
alias backup='docker compose -p research-restored --env-file /etc/research-backup.env \
  -f infrastructure/compose.yaml run --rm --build --user root \
  -v /path/to/research-backup-key.txt:/run/backup-key:ro \
  -e RESEARCH_BACKUP_IDENTITY_FILE=/run/backup-key backup'
backup list
```

Put `RESEARCH_CREDENTIALS_KEY` into the settings file for the restore, so that the check of the stored provider keys means something.

`latest` is the newest complete set. Take an older one when the damage is older than the newest set: a wrong bulk change, or an attack. `data_as_of` is the moment you go back to; everything after it is lost.

If somebody may have tampered with the backup storage, compare the set's `digest` with the one that was written down, and add `--expect-digest`.

### Step 4: Restore

```sh
backup restore latest
```

This reads the whole set first and refuses it if anything is wrong. Then it creates the runtime role, loads the database, compares every row count and security rule, writes the files, migrates the schema, applies deletions again, ends every session and API token, builds the search index and the graph, and checks the result. It prints each step with its time.

| It says | It means | Do |
|---|---|---|
| `refused, nothing was changed: ...` | The reason is in the sentence. The target is untouched. | See the rows below, or choose another set. |
| `... does not have its recorded checksum`, `... is missing` | The set is damaged. | Fetch the set again from the other place, or take the next older one. |
| `... cannot be decrypted: no identity matched any of the recipients` | Wrong private key. | Find the right one. The set names no key. |
| `the database "research" is not empty` | You are about to overwrite something. | Is this the right database? If so, add `--replace-database research`. |
| `the bucket is not empty` | Files survived. | Add `--merge-objects`: it keeps them and adds what is missing or damaged. |
| `... other connections use the database` | The API or a worker is still running. | Stop it. |
| `the role ... does not exist and this connection may not create it` | A managed database. | As its administrator: `CREATE ROLE research_app LOGIN PASSWORD '...' NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;` |
| `the set has the schema revision ..., which this version ... does not know` | The application here is older than the set. | Check out the version that made the set. |

Exit status: 0 restored and verified; 1 failed on the way; 2 refused; 3 restored, but a check failed.

After status 1, correct the cause and run it again with `--replace-database` and `--merge-objects`.

### Step 5: Apply deletions again

What people deleted after the backup was made came back with the restore. It has to go before anybody uses the system (SEC-DP-6). The restore does this with `reapply-deletions`, from the record of deletions in the file store. **If the file store was lost too**, that record is as old as the backup: add the list you keep outside the system, with `--deletions-file deletions.jsonl` in step 4, or afterwards:

```sh
pnpm api:cli reapply-deletions --ledger-file deletions.jsonl
```

Keep that list by running `pnpm api:cli list-deletions > deletions.jsonl` after every backup, and store it where the backups are copied to. It holds identifiers and times, no names and no content.

If a deletion could not be applied again, the restore ends with status 3 and says so. Nobody may use the system before `reapply-deletions` succeeds.

### Step 6: Access from before

A backup does not know what was ended after it was made. An API token that was revoked since, or a session that was ended because a laptop was stolen, would work again. The restore cannot tell which, so it ends **all** of them: everybody signs in once more, and every program needs a new token ([ADR-035](../adr/0035-api-tokens-for-programs-and-ending-sessions.md#after-a-restore)). `revoked_access` in the report says how many.

If this step failed, the restore ends with status 3. Nobody may use the system before this succeeds:

```sh
pnpm api:cli revoke-all-access
```

**Two things only you can do.** Accounts that were closed after the backup are open again, and roles that were taken away are back. Go through what happened since `recovery_point`, in your tickets and at the identity provider, and close them again:

```sh
pnpm api:cli disable-user --issuer <issuer> --subject <subject>
```

### Step 7: Read the report

The restore ends with a report. `ok` must be `true`. Every entry of `checks` says what was looked at:

- `stored files`: `missing` and `damaged` must be 0. `files_without_a_record` are files that are newer than the set; they do no harm.
- `evidence`: every quoted passage still stands where it says.
- `tenant isolation`: **if this one fails, do not let anybody in.**
- `knowledge graph`, `search`: if one fails, run `rebuild-graph` or `reindex --rebuild` for the workspace it names.
- `provider keys`: if some are unreadable, `RESEARCH_CREDENTIALS_KEY` is not the one they were stored under. Set the right one, or tell those organizations to enter their keys again.

`backup verify` runs the same checks again at any time, also on a healthy installation.

### Step 8: Go live

- Start the API and the workers: `docker compose -p research-restored -f infrastructure/compose.yaml --profile app up -d`. Papers that were being processed at the time of the backup are finished by themselves.
- Check `http://127.0.0.1:8000/api/v1/health/ready`, sign in, open a paper, ask a question.
- Tell people the moment from `recovery_point`: what they did after it has to be done again. Tell them too that they have to sign in again and that their programs need new API tokens.
- Start the backup schedule and make a backup at once.
- Enter the restore in the drill log, with its times.

---

## 4. When the backup itself fails

`create` ends with status 3 and `last_attempt.ok` is false when a file that a record refers to is missing or damaged. The set is kept and marked incomplete, older sets are not removed, and `last_success` still names the last good one. Act on it soon: older sets hold the missing file until they age out.

1. The message names the records. `backup verify` lists them again.
2. Find out why: a disk, a wrong clean-up, an attack.
3. Get the file back from an older set: restore that set into an empty installation (section 3) and copy the file from its bucket, under the same key.

`another backup of this database is running`: wait for it, or look for a container that hangs.

A run that is killed leaves a folder `.partial-...`. The next run that ends well removes it after a day.

---

## 5. What a restore cannot give back

- Work done after `data_as_of`.
- Provider keys, without the credentials master key.
- Anything, without the private backup key.
- Sessions and tokens of the identity provider: they are not here.
- API tokens. The set holds only their hashes, which nobody can sign in with, and the restore revokes them all (step 6).

---

## 6. The restore drill

```sh
python infrastructure/backup/drill.py --report drill-report
```

It needs Docker and Python, touches nothing that is already running, and removes everything it made. It fills two tenants through the API, stops a worker in the middle of its work, makes a backup while papers are being processed, destroys the database, the files and the index, tries five sets or keys that must be refused, restores, and compares what each tenant sees with what it saw before. At the end it removes a stored file, which the next backup has to report, and restores over the damaged installation with `--replace-database` and `--merge-objects`, which has to bring the file back. The workflow [`restore-drill.yml`](../../.github/workflows/restore-drill.yml) runs it every Monday, on demand, and when the backup, the migrations or the storage code change. Its report is kept for 90 days.

A drill that is killed hard, or whose machine restarts, cannot clean up after itself. Everything it made carries the label `research-restore-drill`. When no drill is running:

```sh
docker rm --force --volumes $(docker ps --all --quiet --filter label=research-restore-drill)
docker volume rm $(docker volume ls --quiet --filter label=research-restore-drill)
docker network rm $(docker network ls --quiet --filter label=research-restore-drill)
```

---

## 7. Drill log

Enter every restore here, drills with a real set above all. Name the place, not people.

| Date | Kind | Set | Rows / files | Backup took | Recovery time | Work lost | Result |
|---|---|---|---|---|---|---|---|
| 2026-12-24 | `drill.py`, Windows 11 with Docker Desktop, a slow and busy disk | `20261224T154107Z-75e63e`, schema 0012 | 698 / 37 | 23.8 s | **200 s** | 80 s | Passed: all 7 refusals and all 6 checks |
| 2026-12-24 | The same, earlier that day with less load | `20261224T150028Z-eded9e`, schema 0012 | 745 / 40 | 19.6 s | **153 s** | 60 s | Passed |
| 2026-12-24 | The same, now that a restore also ends every API token and session | `20261224T205156Z-f82a5b`, schema 0014 | 812 / 44 | 22.4 s | **113 s** | 89 s | Passed: all 7 refusals and all 6 checks |

*Recovery time* is from the restore command to an API that answers and a worker that works. It leaves out what a person needs to notice the loss, decide, and start empty services. *Work lost* is the time between the backup and the loss, which the drill chooses; with the daily schedule it is up to 24 hours.

Where the time went in the first of them, the slowest:

| Step | Seconds |
|---|---|
| Check the whole set (nothing is changed before this ends) | 0.5 |
| Database: roles, load, comparison of every count and rule | 18.4 |
| Stored files: 37, eight at a time | 16.1 |
| Migrations | 0.2 |
| Deletions | 4.0 |
| Search index, built again | 102.4 |
| Knowledge graph, built again | 1.1 |
| Community index, built again | 0.4 |
| Verification | 2.2 |
| Start of the containers, the API and a worker | 54.4 |

What the restore verified: 36 files intact and none missing or damaged; 68 of 68 quoted passages where they say they are; row-level security on 73 tables, tried as both tenants; a graph of 59 nodes and 99 edges in line with its records; a cited passage found by search in both workspaces; both provider keys readable.

**What this says about a large installation.** The search index step was mostly the creation of the empty index, which takes more than a minute on this disk and happens once. Files are what grows: a paper has about four, and one took 0.2 to 0.4 seconds here, so on a disk this slow the files of 10,000 papers alone would need two to five hours, and the target of four hours could be missed. This is an estimate, like the time to index as many papers; neither was measured. Measure your own installation in the first quarterly drill, before you promise anybody a time.
