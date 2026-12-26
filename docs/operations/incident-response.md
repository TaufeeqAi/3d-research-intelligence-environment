# Incident response

| Field | Value |
|---|---|
| Document | Incident response |
| Version | 1.0 |
| Date | 2026-12-24 |
| Owner | Security owner, Platform/SRE |
| Status | Written for milestone M11. Not yet practised with a team |
| Related | [Runbooks](runbooks/README.md), [Observability](observability.md), [Security and Data Governance](../security/security-and-data-governance.md) |

What to do when something goes seriously wrong. The runbooks say how to repair a certain fault. This page says who decides, who is told, and what must not be lost on the way.

An incident is anything that harms users or their data, or soon will. If you are not sure, treat it as one. Nobody is blamed for a false alarm.

---

## 1. How serious is it?

| Level | Meaning | Examples | First action | News |
|---|---|---|---|---|
| **SEV1** | Data was disclosed, lost or falsified, or may have been. Or: the service is down for everybody | Suspected cross-tenant leak, leaked master key, database gone, API down | At once, day and night | Every 60 minutes |
| **SEV2** | An important function is out for many. Or: a security problem that is contained | Search fails, no worker runs, a leaked provider key, a compromised account | Within 1 hour in working hours | Every 4 hours |
| **SEV3** | A nuisance, or a problem with a way around it | One slow route, papers fail for one customer | The same working day | When it is solved |

Choose the higher level when in doubt. Lowering it later is easy. A critical alert is at least SEV2 until somebody has looked at it.

## 2. Roles

One person can have several roles in a small team. But **say aloud who has which**.

| Role | Does | Does not |
|---|---|---|
| **Incident lead** | Decides: level, containment, who is called, when it is over | Repair it alone in silence |
| **Repair** | Follows the runbook, says what they are about to do before they do it | Try several things at once |
| **Communication** | Writes to users and customers, answers questions | Guess at causes |
| **Notes** | Writes down times, findings, decisions and commands | Rely on memory |

Whoever notices the incident is the lead until somebody takes over with the words "I have the lead".

Names, telephone numbers and deputies are in the on-call list of the team. It is not in this public repository. **It has to be written before the first customer.**

## 3. The first 15 minutes

1. **Minute 0–2.** Say that there is an incident, in the channel of the team. Name the level and the lead. Start the notes with the time.
2. **Minute 2–5.** Look at the dashboard "Service levels": which alerts, since when, one part or everything? What changed just before: a release, a setting, a large import?
3. **Minute 5–8.** Is it a security case? Then [preserve the evidence](#4-preserve-the-evidence) now, before anything is restarted.
4. **Minute 8–12.** Contain it. Stop the damage first, find the cause later:
   - A release caused it: go back to the previous version.
   - Data is leaking: stop the API. Being down is better than leaking.
   - One account or tenant does the damage: [lock it](runbooks/compromised-account.md).
   - One part is broken: leave the rest running.
5. **Minute 12–15.** Tell the people who are affected, even if you know little. Agree when you talk again.

Then follow the [runbook](runbooks/README.md). Change one thing at a time, and write it down before you do it.

**Without the lead's agreement, never** delete data, restore a backup, rotate the master key or write to customers.

## 4. Preserve the evidence

Do this for every security case, before a restart, and before the retention periods end: **traces 7 days, logs 14 days, metrics 31 days**.

1. Write down the time, with time zone, and who noticed what.
2. Save the logs of the processes. A container that is removed takes its logs with it.

   ```sh
   docker compose -f infrastructure/compose.yaml --profile app logs --no-color --timestamps api ingestion-worker > incident-logs.txt
   ```

3. Save the logs and traces from Grafana: Explore, the query of the runbook, then "Download". For traces, note the trace IDs and download each as JSON.
4. Save the audit trail of the time in question. It cannot be changed or deleted by the application, and it is part of every backup.

   ```sql
   SELECT * FROM audit_events
   WHERE created_at BETWEEN '<start>' AND '<end>' ORDER BY created_at;
   ```

5. Mark the last backup from before the incident so that it is not deleted.
6. Note a checksum of every file (`sha256sum incident-logs.txt`), and put all of it in one place that only the people working on the incident can read. The files name tenants and people. They never go into this repository, an issue or a chat.
7. Change nothing on a machine that may be compromised. Take it off the network, but leave it running if you can.

## 5. Communication

**To users**, for SEV1 and SEV2. Short, without guesses:

> Since 14:20 UTC, searches fail for all users. Your papers and notes are not affected. We are working on it and will write again by 15:30 UTC.

- What is wrong, for whom, since when. What is **not** affected. When the next news comes. Keep that time, even with nothing new to say.
- Never the name of a customer, never a cause that is not proven, never technical details that help an attacker while the hole is open.
- When it is over: what happened, whether they have to do anything, what is done so that it does not happen again.

**If personal data was disclosed, or may have been:** tell whoever is responsible for data protection at once. In the EU the authority must be told within **72 hours** of the discovery (GDPR, article 33), and the clock starts when you notice, not when you understand it. Customers with a contract on data processing have to be told without delay. What to write, and to whom, is decided with legal advice, not by the person who repairs.

**To a provider or the maker of a library:** through their security contact, without data of customers.

A security problem in this project that others found should reach the maintainers in private. How to report one has to be published before the first release to customers. That does not exist yet.

## 6. When is it over?

The lead ends the incident when the harm has stopped, the alert has ended, waiting work has been done (see the queues on "Service levels"), and the people affected know. Then:

- Undo what was done in a hurry: locked accounts, stopped parts, rights that were given.
- Change every secret that anybody saw during the work.
- Agree on the date of the review: within 5 working days for SEV1 and SEV2.

## 7. Review after an incident

The review looks for what made the mistake possible, not for who made it. Copy this template to a place where the team can read it. Leave out customers' names.

```markdown
# Review: <what happened, in one line>

| | |
|---|---|
| Level | SEV_ |
| Started, noticed, contained, over | <four times, with time zone> |
| Lead | <role> |
| Affected | <how many users or tenants, which functions, which data> |

## What happened

Three sentences that somebody outside the team understands.

## Timeline

| Time | What was seen, decided or done |
|---|---|

## Why it happened

The cause, and the conditions that let it through: why did no test, review or limit stop it?

## How it was noticed

By an alert or by a user? How long after it began? If a user was first, which alert was missing?

## What went well, what did not

Runbook, access, communication, luck.

## What changes

| Action | Kind (prevent, notice sooner, repair faster) | Owner | Due |
|---|---|---|---|

Was the runbook right? Correct it now.
```

## 8. Practice

Twice a year, and before the first customer: one person invents a case, the others act on it with the runbooks. Good first cases:

- **The outbox stalls.** Start the worker with a wrong `RESEARCH_QDRANT_URL` and upload a paper. After about seven minutes `OutboxStalled` fires. This was done on 24 December 2026 on a local machine: from the alert, the traces and the logs named the cause in three steps. With the address repaired and the delivery started again by hand, the paper was indexed within 12 seconds.
- **A cross-tenant leak is reported.** Only talk it through: who is told, what is saved, what is stopped?
