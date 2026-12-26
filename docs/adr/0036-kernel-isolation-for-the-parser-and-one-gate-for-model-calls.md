# ADR-036: Kernel isolation for the parser and one gate for model calls

| Field | Value |
|---|---|
| ID | ADR-036 |
| Title | Kernel isolation for the parser and one gate for model calls |
| Status | Proposed |
| Date | 2026-12-24 |
| Deciders | Security architecture (pending approval) |
| Milestone | M11 Security and reliability hardening |

## Context

ADR-020 puts the parser into a restricted process and treats document text as data. The adversarial tests of M11 showed where the first version fell short:

- The restrictions were a Python audit hook and resource limits. Python code in the process could still read files of the worker's user: the deployment's `.env`, the environment of the worker with the database address and provider keys, and papers of other jobs. Native code could also open connections.
- What the process returned was believed.
- A file that killed the worker was handed to the next worker, for ever.
- Text that no reader can see was extracted and could be quoted as evidence.
- Two of five prompts did not escape document text, so a paper could end its own element. The support check and the search for counter-evidence had no token budget.

## Problem

Which mechanism contains a PDF library that has been taken over, without privileges and on a developer's machine too? And how is it ensured that every request to a model, including those written later, is escaped, budgeted and without tools?

## Decision

**Parser**

- The parser process must confine itself with the kernel before it opens the file: Landlock for files, seccomp with a list of allowed system calls for everything else. The audit hook and the resource limits stay as a second layer.
- The process reports which layers it applied. In staging and production the worker must not start without the kernel's; `RESEARCH_REQUIRE_PARSER_ISOLATION` states it explicitly.
- The parent must check the size and the consistency of the output before use.
- A stage that was started and never reported must count as a failed attempt.
- The worker's container must have a read-only root, no capabilities, no new privileges, and limits on processes and memory.

**Text**

- Text that a reader cannot see must not enter the text layer. The job records where and why. Recognized text on a scan is kept, and every quotation from it carries a mark that a reader is shown.

**Models**

- Every request to a model must go through `MeteredChat`, which requires a token budget, unescapes and checks the reply, and refuses a task that declares a tool. A test reads the source and fails for a call that does not.
- Text from outside must be escaped with the functions in `prompting.py`.
- One budget must cover all calls of one paper, one answer, one search for counter-evidence and one build of theme reports.

## Alternatives considered

| Alternative | Why not now |
|---|---|
| A container or microVM per file | Stronger, because it does not share the kernel. The worker would need the right to start containers, which is worth more to an attacker than what it protects. It wins when files of tenants who do not trust each other are parsed on one host at scale (gVisor or Firecracker behind a queue) |
| `bubblewrap` or `nsjail` | Another binary in the image, and user namespaces that many hosts turn off. Landlock and seccomp need neither |
| Only the hardened container | It protects the host, not the database address and the keys that the worker holds inside it |
| Render each page and read the picture instead of the text layer | It would find every kind of hidden text, at many times the cost and with recognition errors in every quotation. Possible later as a comparison for pages with a notice |
| Refuse a paper that has hidden text | Honest papers have it too: layers of figures, remarks left by an editor, text under a corrected box |
| Detect injected instructions with a model | A signal at best, and one more model to fool. It may be added beside the controls, not instead of them |

## Consequences

**Positive**

- Taking over the PDF library gives an attacker one file's content and a folder in memory, on Linux.
- What a model is told by a document has the same small effect in every task, and a new task cannot forget the controls.

**Negative / costs**

- Files are only contained by the audit hook on Windows and macOS.
- A new version of the PDF library may need another system call and then fails until the list is changed.
- Following the drawing costs time per page, and papers parsed before are parsed again when they are ingested again, because the parser's version changed.
- An answer or paper that needs many support checks can now end as `budget_exceeded` where it went on before.

## Security implications

Strengthens SEC-UC-2 to SEC-UC-6, SEC-PR-3 and SEC-PR-4. What remains is listed in [Untrusted content](../security/untrusted-content.md) §2 to §4.

## Operational implications

Hosts need Linux 5.13 or newer with Landlock enabled, and a container runtime whose seccomp profile allows `landlock_*` and `seccomp` (Docker's default does). The worker logs the layers at start. The memory limit of the container must hold the parser, `/tmp` and the worker.

## Migration implications

No change to the database. Prompts moved to version 1.1 and the parser to 1.1, so new runs are recorded beside old ones. Reversing the isolation is a setting; reversing the escaping is not supported.

## Validation criteria

- [x] With the audit hook off, native calls for sockets, processes and files of others are refused by the kernel (`backend/tests/unit/test_parser_sandbox.py`).
- [x] A worker that requires isolation does not start without it (same file).
- [x] Every file of the hostile set ends as a parsed paper or a failed job with a reason, and the next paper is parsed (`backend/tests/unit/test_hostile_documents.py`, `backend/tests/integration/test_hostile_documents.py`).
- [x] The frame of every prompt is the same with and without an attack in it (`backend/tests/unit/test_prompt_injection.py`).
- [x] A model call without a budget or outside the gate fails a test (`backend/tests/unit/test_model_calls.py`).

## Reconsider when

- Files of tenants who do not trust each other are parsed on shared hosts at scale.
- A task needs a tool.
- A kernel vulnerability shows that Landlock or seccomp does not hold.

## Related documents

- [ADR-020](0020-sandboxed-parsing-and-untrusted-content.md), [ADR-010](0010-claim-evidence-provenance-model.md), [ADR-027](0027-provider-keys-and-a-model-per-task.md)
- [Untrusted content](../security/untrusted-content.md), [Threat model](../security/threat-model.md)
