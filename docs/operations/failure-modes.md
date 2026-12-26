# Failure modes

What happens when something the system depends on fails: what people see, what recovers by itself, and what an operator does. Every row names the test that proves it. The tests that stop real services run in the workflow [`restore-drill.yml`](../../.github/workflows/restore-drill.yml), weekly and on changes to the code they cover.

Related: [Backup and restore](backup-and-restore.md) for the loss of data, [Ingestion](../architecture/ingestion.md) for the pipeline, ADR-018 and ADR-021 for the design of jobs and the outbox.

---

## 1. What always holds

- **Nothing is wrongly marked complete.** A paper is `COMPLETED` only after its records were saved in one transaction and every projection (search index, graph) has taken them over.
- **Nothing is lost or duplicated.** A stage is saved in one transaction and can run again. Results of a worker that lost its job are refused by the database.
- **An outage uses no attempt.** Only a stage that failed and a worker that was killed in the middle of one do. A job that waits for the database, the file store or the search index keeps its attempts, says in its `error` field what it waits for (`"waiting": true`), and goes on by itself. There is no time limit.
- **Errors say what to do and nothing about the inside.** A dependency that is down gives a `503` problem document with the code `dependency_unavailable`; a defect gives a `500` with the code `internal_error`. Hosts, roles, paths and exception texts are only in the log, under the request id of the response.
- **`GET /api/v1/health`** answers `200` as long as the process runs, whatever is down. Use it to decide about a restart.
- **`GET /api/v1/health/ready`** answers within about three seconds and names what is missing: `503` without `database` or `search_index`, `200` without `object_storage`, because searches and questions need no file. Use it to decide about traffic. An answer is given again for one second, so that a flood of checks does not reach the services. Restarting a process that is not ready does not help.

---

## 2. Services that go away

| Failure | What people see | What recovers by itself | What the operator does | Proved by |
|---|---|---|---|---|
| **PostgreSQL is down or restarts** | Every request that needs data answers `503`, "try again shortly". | The API replaces its connections when the database is back. The worker stays alive, tries again after a pause that grows to 30 seconds, frees the jobs it held and finishes them. | Brings the database back. If its data is gone: [restore](backup-and-restore.md#3-restore-step-by-step). | `test_the_database_goes_away_and_comes_back` |
| **PostgreSQL hangs**: it accepts connections and never answers | Requests wait until it answers. | Health checks stay quick. Requests continue when it answers. | Finds the cause on the server (disk, locks); restarts it if needed. | `test_a_database_that_hangs_does_not_hang_the_health_checks` |
| **Qdrant is down** | Search, questions and other uses of the search index answer `503`. Papers, claims, the graph and uploads work. New papers stay in `INDEXING` and say why. | The outbox tries every 30 seconds without counting; papers finish when it is back. | Brings it back. If its data is gone: `pnpm api:cli reindex --rebuild` for each workspace. | `test_the_search_index_goes_away_and_comes_back`, `test_an_outage_of_any_length_never_gives_an_event_up` |
| **Object storage is down** | Uploads and opening a PDF answer `503`; an upload that was refused leaves no record. Jobs wait and say why. | Jobs try again every 30 seconds without using an attempt. The API and the worker can start while it is down. | Brings it back. | `test_the_object_storage_goes_away_and_comes_back`, `test_a_job_waits_for_the_file_store_without_using_an_attempt` |
| **Object storage or disk is full** | Uploads answer `503`. | Nothing half-written stays behind and stored files stay readable. Uploads work again when there is room. | Makes room. | `test_a_full_object_storage_refuses_writes_and_keeps_what_it_has`, `test_a_full_disk_refuses_an_upload_cleanly_and_leaves_nothing_behind` |
| **Redis is down** | Usually nothing. Somebody who works very fast may be asked to wait. | Redis holds only the counts of the request limits. Each API process counts for itself, allows a quarter of every limit, and uses Redis again when it is back. | Brings it back; an empty one will do. | `test_the_api_goes_on_without_redis_and_limits_more_strictly`, `test_a_store_that_does_not_answer_is_given_up_quickly` |

---

## 3. Model providers

| Failure | What people see | What recovers by itself | What the operator does | Proved by |
|---|---|---|---|---|
| **The provider times out, limits the rate, or answers with an error or garbage** during ingestion | The job shows `RETRY_PENDING` with the reason. After three attempts it is `FAILED` with a **Retry** button. | Three attempts with growing pauses. What earlier stages produced is kept. | Checks the provider's status, the key and the quota in Settings → AI models. After a long outage people press **Retry**, or an operator runs `pnpm api:cli reingest`. | `test_whatever_a_provider_sends_is_a_failure_that_is_tried_again`, `test_a_provider_that_fails_for_a_while_is_tried_again_by_itself` |
| **The same while a question is answered** | The run is stored as `failed` with the reason; the question can be asked again. | Nothing: a person is waiting and decides. | As above. | `test_whatever_a_provider_sends_is_a_failure_that_is_tried_again` |

A provider outage counts attempts on purpose, unlike an outage of the system's own services: a request that costs money is not repeated without end.

---

## 4. Workers

| Failure | What people see | What recovers by itself | What the operator does | Proved by |
|---|---|---|---|---|
| **A worker is killed** in the middle of any of the seven stages | The job stands still for up to five minutes, then shows `RETRY_PENDING` with "the worker stopped in the middle of this stage" for half a minute. | Its lease runs out (`RESEARCH_WORKER_LEASE_SECONDS`, 300) and another worker repeats the stage. A worker that comes back under the same name does not wait for the lease. The kill counts as one of three attempts, because the file may be what killed the worker. | If the same paper fails like this three times, looks at the file: [A malicious document was uploaded](runbooks/malicious-document.md). | `test_a_worker_killed_in_the_middle_of_a_stage_loses_and_duplicates_nothing` (once per stage), `test_a_worker_that_comes_back_under_its_name_goes_on_at_once` |
| **A worker is stopped** (SIGTERM, a deployment) | Nothing. | It finishes the stage it is in, hands the job back and ends. The next worker goes on with the next stage. | Gives it time: `stop_grace_period` is two minutes in the compose file. | `test_a_worker_asked_to_stop_finishes_its_stage_and_hands_the_job_back`; the restore drill does it with a real container |
| **Two workers want the same job** | Nothing. | The database gives it to one of them. | Nothing. | `test_two_workers_never_get_the_same_job` |
| **A stage takes longer than the lease** (a slow provider) | Nothing. | The worker renews the lease while it works, for at most two hours. | Nothing. | `test_a_slow_stage_keeps_its_job_by_renewing_the_lease` |
| **The lease runs out while the first worker still works** (its machine was suspended) | Nothing. | Another worker takes over. What the first one saves later is refused, and its extraction is closed as failed. | Nothing. | `test_a_worker_whose_lease_ran_out_cannot_overwrite_the_one_that_took_over` |

---

## 5. Events that cannot be delivered

Projections follow the canonical records through the outbox. An event whose handler fails for a reason other than an outage is tried eight times within about an hour, and is then **given up**: `outbox_events.failed_at` is set, `last_error` names the kind of failure without its message, and the log has `outbox.event_given_up`. Events of other records are not held up at any time, and later events of the same record are delivered from then on.

What people see: the paper is `FAILED` in the stage `INDEXING`, with "the paper was stored, but the search index and the graph could not be updated". Its claims and evidence are there; search and the graph do not know it.

What the operator does:

1. List what was given up: `pnpm api:cli failed-events`.
2. Find and fix the cause. It is a defect or a damaged record, never an outage.
3. Queue the events again: `pnpm api:cli failed-events --requeue all`, or one by its id. **Retry** on the paper does the same for its own event. If the search index or the graph is still behind afterwards, `reindex` and `rebuild-graph` build them from the records.

Proved by `test_a_poison_event_is_given_up_and_does_not_block_the_others` and `test_events_after_a_given_up_one_are_delivered`.

---

## 6. Known limits

- When the database is away for longer than a lease and several workers run, one of them can take up a job before the worker that held it gives it back. It then counts the outage as an attempt, once.
- A provider that accepts a question and never answers can keep the person who asked waiting for the client library's full time limit with its retries, up to about 40 minutes. The person can leave; the run is stored when it ends.
- An API process that is killed while it answers a question leaves that run `running`. It is not repeated. The question can be asked again.
- A worker that is killed while it builds a community index leaves the build `building`. It is taken as abandoned after an hour, at the next request for a build.
- Two containers with the same host name and process id that run at the same time would count as one worker. Give every container its own name (the default of Docker).
- While PostgreSQL hangs, requests wait for it. There is no limit on how long a statement may take.
