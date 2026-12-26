# Untrusted content

| Field | Value |
|---|---|
| Document | How the system handles files, text and model replies that somebody else controls |
| Version | 1.0 |
| Date | 2026-12-24 |
| Owner | Security architecture |
| Related | [Security requirements](security-and-data-governance.md) §4 and §5, [Threat model](threat-model.md) B4 and B5, [ADR-020](../adr/0020-sandboxed-parsing-and-untrusted-content.md), [ADR-036](../adr/0036-kernel-isolation-for-the-parser-and-one-gate-for-model-calls.md), [Ingestion](../architecture/ingestion.md) |

Anybody can write a paper, and the system reads papers for people who trust its answers. This document says what a hostile file can try, what stops it, how that is tested, and what is **not** stopped.

The assumptions are deliberately bad ones: the PDF library can be taken over, and the model does whatever a document tells it to. Nothing below depends on either behaving well.

---

## 1. The path of a file

```mermaid
flowchart LR
  upload["Upload<br>size, type, checksum"] --> worker["Worker"]
  worker --> parser["Parser process<br>no network, no other files,<br>limited memory and time"]
  parser --> check["Output checked<br>size, shape, consistency"]
  check --> model["Model<br>text as data, no tools,<br>token budget"]
  model --> verify["Code checks<br>quotation, numbers, scope"]
  verify --> person["Person<br>text shown as text"]
```

Each step treats what it gets from the one before as hostile.

---

## 2. The parser process

`backend/app/infrastructure/parsing/`: `sandbox.py` starts one process per file and reads its output, `confinement.py` is what the process gives up before it opens the file.

| Layer | Linux | Windows, macOS |
|---|---|---|
| Files | Landlock: only the Python installation, the parser's own code, the input and one output folder | Audit hook |
| Network, new processes, everything else a parser does not need | seccomp: a list of allowed system calls; all others are refused | Audit hook |
| Memory, processor time, size of a file | Resource limits | Windows: a job object of one process. macOS: no memory limit |
| Python code that does something unexpected | Audit hook | Audit hook |
| Environment | Empty | Empty |
| Wall clock | The worker ends the process | The worker ends the process |

**What the audit hook is worth.** It stops Python code. Native code inside the process, which is what an exploit of a C library gives an attacker, does not pass through it. On Windows and macOS there is nothing else for files and network, so these are platforms for development, not for files from strangers.

**Required isolation.** At start the worker lets a parser process report which layers hold, and logs them. In staging and production it exits when the kernel's are missing. `RESEARCH_REQUIRE_PARSER_ISOLATION` changes this. Landlock needs Linux 5.13 or newer; Docker's default seccomp profile allows both mechanisms.

**The container.** The worker in `infrastructure/compose.yaml` has a read-only root, `/tmp` in memory as the only writable place, no capabilities, no new privileges, and limits on processes and memory. A production deployment must set the same. The parser's memory (`RESEARCH_PARSER_MEMORY_BYTES`), the size of `/tmp` and about 512 MB for the worker must fit into the container's limit.

**Output.** The parent reads the result with a size limit, unpacks it with another, does not follow links, and checks that pages, lines, tables and offsets agree before it is a document. The folder of the job is removed after success, failure and timeout; folders that a killed worker left are removed at the next start.

**A file that kills the worker** is counted: a stage that was started and never reported is a failed attempt, so the file is given up after `RESEARCH_WORKER_MAX_ATTEMPTS`, and the jobs of others go on.

### Limits

| What | Limit |
|---|---|
| Upload | `RESEARCH_UPLOAD_MAX_BYTES` |
| Pages, time, memory | `RESEARCH_PARSER_MAX_PAGES`, `RESEARCH_PARSER_TIMEOUT_SECONDS`, `RESEARCH_PARSER_MEMORY_BYTES` |
| Decompressed data | 32 MB in one stream, 256 MB in one file |
| Characters | 2,000,000 in one paper, 100,000 on one page |
| Structure | 1,000 headings, 300 tables of at most 5,000 cells, 500 figures |

---

## 3. Text that a reader cannot see

A PDF can hold text that no viewer shows. A person who opens the paper at a citation does not find it, and a program reads it. The parser follows the drawing of each page (`visibility.py`) and **leaves such text out**: painted in no colour or in the colour behind it, transparent, too small to read, outside the page or its clipping area, under a picture or a filled shape, or on a layer that is off. Characters that show nothing (zero-width, tag and control characters, marks that change the reading direction) are left out as well (`app/domain/common/characters.py`).

It is not left out silently:

- the job that parsed the file lists the pages, the reason and the number of characters, and the ingestion page shows them (a later job that reuses the parse does not repeat them);
- the reader shows a notice at every quotation from such a page.

**Scans.** Recognized text lies invisibly over the picture of the page. It is kept, because the paper would otherwise be empty, but nobody can tell from the text whether it says what the picture shows. Quotations from it carry the mark `text_over_image`, and answers and the reader show a warning beside them.

**Not detected:** a font whose glyphs look different from the characters they stand for, letters of another alphabet that look alike, patterns and unusual colour spaces, and clipping areas that are not rectangles. Text inside form objects is not part of the text layer at all.

---

## 4. Text that a model reads

| Rule | Where |
|---|---|
| Text from outside is escaped, so it cannot end the element it stands in or begin a new one. This covers body, tables, captions, titles, headings, questions, names and labels | `app/infrastructure/llm/prompting.py` |
| The instructions are a constant of the program. They say that the content of the elements is data | `EXTRACTION_SYSTEM`, `VERIFIER_SYSTEM`, `SYNTHESIS_SYSTEM`, `COUNTER_SYSTEM`, `REPORT_SYSTEM` |
| No request offers a tool. Each task declares what it may use, today nothing, and a task that declares a tool cannot be built | `ALLOWED_TOOLS`, `MeteredChat` |
| A reply that does not match the schema, has an unknown field, a character that cannot be shown, or a text or list without measure, is refused as a whole | `decoded` |
| Every call draws on a token budget. Oversized work is refused before it is sent | `domain/ai/budget.py` |
| A reply from an endpoint is limited in size and in total time | `app/infrastructure/llm/egress.py` |

`backend/tests/unit/test_model_calls.py` reads the source: a call that goes around the gate, has no budget or offers a tool fails there.

### What a model cannot do, even when it obeys the document

- **Invent a quotation.** Code looks for it in the paper. If it is not there, the item has no evidence.
- **Change a number.** Every number must be in the quoted text or table cell.
- **Declare something verified.** No reply has a field for it.
- **Cite a paper outside the project.** It is shown only passages of papers in scope, and a citation must name one of them.
- **Hide a failed search.** A counter-evidence search that ends early is reported as failed, never as "none found".
- **Spend without limit.** One budget covers a paper (extraction and support check), one an answer (draft and support check), one its counter-evidence search and one a build of theme reports. The run or job ends as `budget_exceeded` with the reason.

### What it can still do

- **Leave something out**, or choose which true sentences it reports.
- **Misjudge support.** The support check is a model too and reads the same quotation. A fooled check can call a wrong paraphrase of a real quotation supported. The quotation stands beside the statement for this reason.
- **Say something in a free remark**, such as the note of an answer or the reason of a counter-evidence finding. Remarks are cut at 500 characters and shown as unchecked.
- **Put a false sentence into a paper.** A hostile paper can simply claim something. The system reports that the paper says so.

---

## 5. Text that a person sees

- React writes text as text. A test reads the source of the app for every way to turn text into markup, and for addresses that come from data.
- The PDF viewer draws pages and a text layer. It has no engine for scripts, no layer for links and forms, fetches nothing, and bounds the size of pages and pictures.
- Labels on the map contain only characters that the bundled fonts have. For any other the label library would ask a public font server, so a title could make every visitor's browser call it.
- Exports are escaped for the program that opens them (`apps/web/src/lib/escaping.ts`): spreadsheet formulas in CSV, markup, pictures and links in Markdown, commands in LaTeX.

The hosted web app needs a content security policy from its web server as a second layer; the desktop app has one.

---

## 6. How it is tested

All samples are written by code in the test suite, are harmless, and contain no working exploit. They are the synthetic part of set C5 of the [benchmark specification](../research/benchmark-specification.md).

| Test file (`backend/tests/`) | What it does |
|---|---|
| `unit/test_hostile_documents.py` | Not a PDF, encrypted, active content, bombs, broken structure and fonts, giant tables, random damage, hidden text, each through the real parser process |
| `unit/test_parser_sandbox.py` | Attacks from inside the parser process: Python code against the audit hook, and native calls against the kernel with the hook turned off. Forged output |
| `unit/test_prompt_injection.py` | Ten attacks in every place of every prompt, and a model that obeys them |
| `unit/test_model_calls.py` | Every model call in the source |
| `integration/test_hostile_documents.py` | The jobs of others, a file that kills the worker, notices, text that cannot be stored |
| `integration/test_prompt_injection.py` | Answers, scope, counter-evidence and budgets with obedient models |

The web tests are `apps/web/src/test/untrustedText.test.tsx`, `apps/web/src/lib/escaping.test.ts`, `apps/web/src/features/reader/PdfDocument.test.tsx` and `packages/scene/src/render/labelText.test.ts`.

The tests against the kernel run on Linux only, which is where CI runs. On Windows they are skipped, and the others run.

---

## 7. When something changes

- **A new model step** goes through `MeteredChat`, escapes with `as_data` and `as_attribute`, takes a budget, and is added to `STEPS` in `test_prompt_injection.py`; that test fails for a task without an entry.
- **A tool for a model** needs a decision record first.
- **A new PDF library or version** can need another system call. The parser then fails on Linux with a permission error; add the call to the list in `confinement.py` only if it opens nothing.
- **A new place that shows or exports document text** gets a hostile string in its test.
