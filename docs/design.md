# DocuForge: requirements and system design

Dec 30, 2026 · @Sai

## 1. Summary

DocuForge turns a business document into a reusable template, then fills that template with data to produce a finished PDF, DOCX or HTML file. A user can also describe a layout in plain English and get a draft template.

One rule shapes the whole design: **the LLM proposes, code applies.** The model points at the parts that change. It never rewrites the document, so it cannot corrupt an amount, a name or a clause.

Four decisions were approved before coding started:

- [x] Every format is converted to and from one internal format, the Document IR. Formats never convert directly to each other.
- [x] The LLM returns the exact text of each field, and Python works out its position (section 6).
- [x] Output keeps the content and structure of the original, not its pixel-exact layout (section 2).
- [x] Ollama is the default LLM so development costs nothing. OpenAI is an optional second provider.

## 2. Changes to the original brief

Eight points in the brief would cause trouble during the build or under interview questions, so this design changes them.

| Brief | This design | Why |
| --- | --- | --- |
| LLM returns `start` and `end` offsets | LLM returns the exact text plus which occurrence it is. Python computes offsets | Models read tokens, not characters, so they count positions badly |
| Jinja2 generates each template | One fixed Jinja2 page written by the developer. Templates are stored as data | User or LLM text is never compiled as template code, which removes template injection |
| Template is text with `{{customer_name}}` inside | Original text stays unchanged. Placeholders are stored beside it as spans | Text fidelity becomes a simple equality check. The UI still shows `{{customer_name}}` |
| Implied: output looks like the upload | Output keeps headings, paragraphs, tables and basic styling | PDF stores positioned glyphs, not structure. Exact layout recovery is a separate project |
| arq or RQ | RQ | [arq is in maintenance-only mode](https://github.com/python-arq/arq) |
| Ollama arrives in the last milestone | Ollama is the first provider | It is free. OpenAI API calls are paid |
| No list block in the IR | Add `list`, plus page `header` and `footer` | Letters and reports use them constantly |
| 14 milestones in one brief, 4 in the other | The 4 milestones, split into 8 steps | Each step ends with something that runs and can be demonstrated |

## 3. Functional requirements

### What a user can do

1. Upload a PDF, DOCX or HTML file and get a template with detected fields.
2. Describe a document in plain English and get a draft template.
3. Review a template: rename, add, remove or retype fields, and edit text.
4. Preview a template with sample data.
5. Save changes as a new version, and open or restore an older one.
6. Fill a template with one JSON record, or with a CSV or JSON list for bulk output.
7. Export as PDF, DOCX or HTML.
8. Choose private mode, where no document text leaves the machine.
9. Follow the progress of long jobs and see a clear reason when one fails.
10. Delete a document together with its stored file and cached content.

### Modules

| Module | Responsibility | Input | Output | Technology | Works with |
| --- | --- | --- | --- | --- | --- |
| Upload | Check type and size, hash, store the file, create a job | File | Document id, job id | FastAPI | Storage, Jobs |
| Parsing | Read one format into the IR | File | Document IR | PyMuPDF, python-docx, BeautifulSoup | Normalizer |
| Normalizer | Merge broken lines, clean whitespace, assign block ids | Raw IR | Clean IR | Python | Parsing, Field detection |
| Field detection | Ask the LLM which text changes between documents | Clean IR | Field proposals | LLMProvider | Validator |
| Layout generation | Turn a prompt into a draft layout | Prompt | Layout draft | LLMProvider | Validator |
| Validator | Check schema, field names, positions and fidelity. Drive retries | LLM output, IR | Valid template or errors | Pydantic | Both LLM modules |
| Template management | Save, list, edit and version templates | Template | Template version | PostgreSQL JSONB | API, UI |
| Fill | Check data against fields, insert values, expand table rows | Template, record | Filled IR | Python | Rendering |
| Rendering | Turn a filled IR into a file or preview | Filled IR | HTML, PDF, DOCX | Jinja2, WeasyPrint, python-docx | Storage |
| Jobs | Run slow work outside the request, record progress | Job id | Job status | Redis, RQ | All slow modules |
| Users | Sign in, restrict data to its owner | Credentials | Signed token | FastAPI, PostgreSQL | API |

### Out of scope for version 1

Pixel-exact PDF recreation, real-time co-editing, e-signatures, and handwriting. OCR for scanned pages is optional and comes last. Until then, a scanned PDF fails with a clear message.

## 4. Non-functional requirements

Correctness, privacy and maintainability matter most in version 1. Scale comes later, but the design leaves room for it. The numbers below are targets to measure against, not results.

| Quality | Version 1 | Later |
| --- | --- | --- |
| Correctness | Zero unintended text changes. Every LLM output is validated | Larger evaluation set, per-field confidence |
| Performance | Non-LLM API calls under 300 ms. Upload returns before parsing starts | Response caching for template lists |
| LLM latency | Work runs in background jobs with visible progress | Smaller or fine-tuned model |
| Reliability | Job state lives in PostgreSQL, so a Redis restart loses nothing | Dead-letter queue, alerts |
| Fault tolerance | Timeouts, up to 2 validation retries, separate retries for network errors | Circuit breaker per provider |
| Concurrency | API and worker are separate processes. Add workers to do more at once | Separate queues for LLM and rendering work |
| Scalability | API keeps no state in memory | Several API instances, S3-compatible storage |
| Large files | 10 MB and 50 pages maximum, streamed to disk | Direct-to-storage uploads |
| Privacy | Private mode never falls back to a cloud model. Logs hold no document text | Retention rules, encryption at rest |
| Security | See section 11 | External review, rate limits per user |
| Cost | Ollama by default, parsed files cached, tokens logged per call | Per-user budgets |
| Maintainability | Layered code, type hints, tests in CI from the first step | Metrics dashboard |

## 5. High-level architecture

DocuForge is one codebase run as two processes: an API that answers quickly and a worker that does the slow work. This is a modular monolith. Microservices would add network failures and deployment work without solving a problem this project has.

```mermaid
flowchart TB
    UI[Web UI served by FastAPI] --> API[FastAPI API]
    API --> DB[(PostgreSQL)]
    API --> FS[(File storage)]
    API --> Q[(Redis queue)]
    Q --> W[RQ worker]
    W --> P[Parsers: PDF, DOCX, HTML]
    P --> IR[Document IR]
    IR --> D[Field detection and layout generation]
    D --> LP[LLMProvider interface]
    LP --> OL[Ollama, local]
    LP --> OA[OpenAI, optional]
    D --> V[Validator]
    V --> DB
    W --> F[Fill engine]
    F --> R[Renderers: HTML, PDF, DOCX]
    R --> FS
    W --> DB
```

| Component | Why it exists |
| --- | --- |
| Web UI | Upload, review fields, preview, download. Served by FastAPI, so there is no second app to run |
| FastAPI API | Checks requests, reads and writes data, queues jobs. Never calls an LLM inside a request |
| Redis | Hands job ids to workers. It is a delivery channel, not the record of truth |
| Worker | Parsing, LLM calls and PDF rendering take seconds to minutes and use CPU. They would block the API |
| Document IR | With 3 inputs and 3 outputs, direct conversion needs 9 converters. The IR needs 3 parsers and 3 renderers |
| LLMProvider | Lets the same code use Ollama or OpenAI, and lets tests use a fake model |
| Validator | The only route from LLM output to the database |
| PostgreSQL | Templates, versions, job state and history |
| File storage | Uploaded and finished files, behind a small interface |

### One request, end to end

1. The browser uploads `offer_letter.docx`. The API checks it, stores it, saves a document row and a job row, and queues the job id.
2. The API replies `202 Accepted` with the job id. The browser starts polling `GET /jobs/{id}`.
3. The worker parses the file into the IR and sends numbered text blocks to the LLM.
4. The LLM answers with proposals such as “`Asha Rao` in block `b1` is `customer_name`”.
5. Python locates each one, validates the set and saves version 1 of the template.
6. The job becomes `succeeded` with a template id, and the browser opens the editor.

## 6. Document IR and LLM design

The IR is a typed JSON description of a document. The LLM reads a compact form of it and returns small structured answers, never HTML.

### IR shape

This is one paragraph of a payment reminder after field detection:

```json
{
  "ir_version": 1,
  "header": [],
  "body": [
    {
      "id": "b1",
      "type": "paragraph",
      "text": "Dear Asha Rao, your payment of INR 12,500 is due on 15 January 2027.",
      "style": {"align": "left"},
      "marks": [{"start": 31, "end": 41, "kind": "bold"}],
      "placeholders": [
        {"start": 5, "end": 13, "field": "customer_name"},
        {"start": 31, "end": 41, "field": "amount_due"},
        {"start": 52, "end": 67, "field": "due_date"}
      ]
    }
  ],
  "footer": [],
  "fields": [
    {"name": "customer_name", "type": "text", "required": true, "sample": "Asha Rao"},
    {"name": "amount_due", "type": "currency", "required": true, "sample": "INR 12,500"},
    {"name": "due_date", "type": "date", "required": true, "sample": "15 January 2027"}
  ]
}
```

| Element | How it is represented |
| --- | --- |
| Heading | `text` plus `level` 1 to 6 |
| Paragraph | `text`, `marks` for bold, italic and underline, `placeholders`, `page_numbers` |
| List | Items that each have an id, text, a nesting `level` and an `ordered` flag, because a numbered list can contain bullets. `start` is the first number, so a continued list keeps its numbering |
| Table | Rows of cells. Each cell has an id such as `b7.r2.c1` and holds text like a paragraph. `colspan` and `rowspan` describe merged cells, and the cells must fill a rectangle |
| Repeating rows | `repeat` on a table names a list field and the row to copy, for example `invoices`. The list field defines its own inner fields, usable only in that row. The row cannot be part of a vertical merge |
| Image | Storage key, width and alt text. Image bytes stay out of the JSON |
| Page break | A marker with no text |
| Page number | A span beside the text, like a mark, that is the `current` page or the `total`. The text keeps the original number, and renderers put the real one there |
| Field | A name unique in the whole document, inner fields included, plus type, required and sample |
| Style | A short allowed list: alignment, font size, colour, spacing. No free-form CSS |

This is called stand-off annotation: formatting and placeholders sit beside the text instead of inside it. Replacing a placeholder only needs its two numbers, and the text can always be compared with the original.

### What a parser returns

Every parser takes the bytes of a file and returns a `ParseResult` with three parts:

- **Document:** the raw IR, before normalization.
- **Images:** image bytes by storage key. The parser does not save them, so it needs no storage.
- **Warnings:** a code and a count for content the IR cannot hold, such as text boxes or footnotes. They never contain document text.

Text the reader of the original could not see is not imported: tracked deletions, and hidden text, which is also reported as a warning.

The IR is simpler than Word, so the DOCX parser follows these rules:

- An image goes before or after its paragraph and never splits it. Only PNG, JPEG and GIF are kept, recognised by their first bytes. Linked images are never downloaded.
- The first header and the first footer with content are kept. Different ones for other pages are reported.
- List numbers are counted the way Word counts them, so an interrupted list keeps its numbers. Styles such as (a) or 1.1, and automatic numbers on headings, are reported.
- A cell holds text only. Lists and tables inside a cell become lines of text and are reported.
- The Word fields `PAGE` and `NUMPAGES` become page number spans. Page numbers that the IR cannot describe are kept as fixed text and reported: calculated ones, the page of a bookmark, and numbering that restarts or is not 1, 2, 3.

The HTML parser follows these rules:

- Unknown tags are searched for text, never skipped. Scripts, comments and the page head are not content.
- Only `style` attributes are read, and only a few properties with strict patterns. Style sheets are not read, and are reported. So text hidden by a style sheet is not recognised as hidden.
- Only images inside the page (`data:` URLs) are kept. Nothing is downloaded.
- A table with a single cell is a frame, so its content is read as normal blocks.
- Uneven tables are fitted to a grid the way browsers do it.
- `<header>` and `<footer>` stay in the body, because in HTML they do not repeat on every page.

Limits for both formats: 100 columns and 100,000 cells per table. HTML also has limits of 50,000 tags and 100 nested levels. Strikethrough, superscript and subscript become plain text and are reported.

### What a renderer does

Every renderer takes a normalized document and the image bytes, and returns the bytes of a file. The HTML renderer follows these rules:

- The page is complete in one file. Images are written into it as `data:` URLs, and it loads nothing.
- All text is escaped by Jinja2. A content security policy in the page also blocks scripts and network access, as a second barrier.
- Styles come only from the IR and are written on each element, so our own HTML parser can read a page back.
- A missing image is an error. Content is never left out without telling the user.
- On screen, the header and footer appear once and page numbers keep their original text, because a web page has no pages.

The main test reads each rendered file back with our parser and expects the same IR.

### Normalization

The normalizer runs once, between parsing and field detection. After it, only a user's own edit may change the text, so all fidelity checks compare against normalized text.

- Runs of spaces, tabs and non-breaking spaces become one space. Line breaks stay.
- Control characters, zero-width spaces and soft hyphens are removed. Zero-width joiners stay, because Indian scripts and emoji need them.
- Marks and page numbers move with their text, and touching marks of the same kind are joined.
- Empty paragraphs are dropped. Empty list items and table cells stay, so numbering and table shape do not change.
- Final ids are assigned in reading order: header, body, footer.

### Why not ask the LLM for HTML?

|  | LLM writes HTML | LLM returns fields, code applies them |
| --- | --- | --- |
| Changed amounts or clauses | Possible, and hard to notice | Not possible: the LLM has no way to edit text |
| Security | Must defend against scripts in the output | No markup is accepted |
| Output tokens | The whole document again | A short list, so faster and cheaper |
| DOCX export | Needs another conversion | Same IR, another renderer |
| Testing | Compare large strings | Measure precision and recall |

### Two LLM tasks

1. **Detect fields.** Returns a list of `{block_id, exact_text, occurrence, field_name, field_type, reason}`. `occurrence` says which match to use when the text appears twice.
2. **Generate a layout.** Returns blocks whose text may contain `{{field_name}}`. Code splits those tokens into text and placeholders. Any other markup is kept as plain text or rejected.

### Prompt design

- **System prompt:** the role, what counts as a field, naming rules, two short examples, and a statement that document text is data and not instructions.
- **User prompt:** the document as numbered lines such as `[b1] Dear Asha Rao, ...`, inside clear start and end markers.
- Prompts live in versioned files. Every LLM call records its prompt version, so a quality change can be traced to a prompt change.

### Three layers of validation

1. **Shape.** The provider constrains output to a JSON schema. [Ollama accepts a schema in its `format` field](https://docs.ollama.com/capabilities/structured-outputs), and [OpenAI offers Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs). Pydantic then checks the result in both cases.
2. **Meaning.** Block ids exist, the exact text is found, spans do not overlap, names are unique `snake_case`, and samples match their type.
3. **Fidelity.** The IR text is identical before and after detection. Filling the template with its own sample values must reproduce the original text exactly.

Valid JSON can still be wrong. A schema cannot tell that `Asha Rao` was labelled `company_name`, or that a date was missed. The user’s review and the evaluation set cover that gap.

The IR models themselves reject spans outside the text and overlapping placeholders or page numbers, so user edits and stored templates get the same protection as LLM output. The validator reports these problems back to the model.

### Retries

- **Validation failure:** return the specific errors to the model and ask for a corrected answer, 2 times at most. After that, keep the valid fields, mark the template `needs_review` and list what was dropped.
- **Timeout, rate limit or server error:** wait and repeat the same request with exponential backoff and random jitter.
- **Bad key, refusal or missing model:** fail at once with a clear error. Repeating will not help.

### Tokens and long documents

- Count tokens before each call and leave room for the answer. Set Ollama’s context size explicitly, because a prompt that is too long may be cut without an error.
- Split by section, never inside a block or table. Start at about 2,000 tokens per chunk and adjust from evaluation results.
- Give every chunk the document title and its nearest heading. Chunks run in parallel on OpenAI, and one or two at a time on a laptop running Ollama.
- Merge by value and type. If two chunks name `Asha Rao` differently, keep the name used most often and point every position to it.

### Model settings and monitoring

- Use temperature 0 for detection where the model supports it, and a slightly higher value for layout generation. Temperature 0 reduces variation but does not guarantee identical answers.
- Choose the model by evaluation. Try two or three local models that fit the laptop’s memory and keep the best one. Pin its exact version in configuration.
- Log provider, model, prompt version, tokens, latency, retries and cost for every call. Never log the prompt text.

## 7. Low-level design

Code is arranged in layers, and dependencies point one way: routes call services, and services call interfaces. The core IR code imports nothing from FastAPI, the database or an LLM library.

```mermaid
flowchart TB
    subgraph Entry
        RT[API routes]
        WK[Worker tasks]
    end
    subgraph Services
        CS[ConversionService]
        GS[GenerationService]
        TS[TemplateService]
        RS[RenderService]
    end
    subgraph Core
        IRM[IR models]
        VAL[Validator]
        FILL[Fill engine]
    end
    subgraph Adapters
        PAR[Parsers]
        REN[Renderers]
        LLM[LLM providers]
        REPO[Repositories]
        STO[Storage]
    end
    RT --> TS
    RT --> RS
    WK --> CS
    WK --> GS
    WK --> RS
    CS --> PAR
    CS --> LLM
    GS --> LLM
    CS --> VAL
    GS --> VAL
    TS --> REPO
    RS --> FILL
    RS --> REN
    RS --> STO
    VAL --> IRM
    FILL --> IRM
```

| Layer | Knows about | Must not contain |
| --- | --- | --- |
| API routes | HTTP, request and response models | Business rules, SQL |
| Worker tasks | Job id, which service to call | Parsing or LLM logic |
| Services | The order of steps in a use case | HTTP details, library-specific calls |
| Core | IR, validation, fill rules | Input or output of any kind |
| Adapters | One outside library each | Business decisions |

### Folder structure

```text
docuforge/
  src/docuforge/
    main.py               create the FastAPI app
    cli.py                the `docuforge` command
    config.py             typed settings from environment variables
    errors.py             application error types
    core/
      ir.py               Pydantic IR models
      normalize.py        clean and number blocks
      validate.py         meaning and fidelity checks
      fill.py             data + template -> filled IR
    parsers/              base.py, common.py, detect.py, docx/, html/, pdf.py
    renderers/            base.py, common.py, html.py, pdf.py, docx.py, page.html.j2
    llm/
      base.py             LLMProvider interface
      ollama.py, openai.py, factory.py
      schemas.py          what the LLM is allowed to return
      prompts/            versioned prompt files
    services/             conversion.py, generation.py, templates.py, rendering.py
    db/                   models.py, repositories.py, session.py
    storage/              base.py, local.py
    jobs/                 queue.py, tasks.py
    api/                  deps.py, schemas.py, routes/
    web/                  pages, CSS, small JavaScript files
  migrations/             Alembic database changes
  tests/                  unit/, integration/, fixtures/
  evals/                  golden set, scoring script, results
  .github/workflows/ci.yml
  Dockerfile
  compose.yaml
  pyproject.toml
  .env.example
```

### Design patterns, only where they earn their place

| Pattern | Where | What it buys |
| --- | --- | --- |
| Strategy | `LLMProvider`, parsers, renderers | Swap one implementation without touching services |
| Adapter | `ollama.py`, `openai.py` | Two different client libraries behind one interface |
| Factory | `llm/factory.py`, a small function | One place reads configuration and builds the provider |
| Repository | Templates and jobs | Keeps SQL out of services. Kept thin, with no generic base class |
| Dependency injection | Constructor arguments and FastAPI `Depends` | Tests pass in a fake LLM. No framework needed |

Skipped on purpose: event sourcing, CQRS, an abstract class for every service, and LangChain. The LLM work here is two typed calls, and writing them directly shows how they work.

### Error handling

Services raise typed errors. One handler turns them into the same JSON shape every time: `{"error": {"code", "message", "request_id"}}`. Users see a stable code and a helpful message, while the stack trace goes only to the log.

| Error | Example | Result |
| --- | --- | --- |
| User can fix it | Password-protected PDF, unknown CSV column | 4xx or failed job with the reason. No retry |
| Temporary | Ollama timeout, Redis connection lost | Automatic retry, then failed job |
| Bug | Unexpected exception | 500 with `request_id`, full trace in the log |

## 8. End-to-end workflows

### A. Upload and convert

```mermaid
sequenceDiagram
    actor U as User
    participant A as API
    participant D as PostgreSQL
    participant Q as Redis
    participant W as Worker
    participant L as LLM
    U->>A: Upload file
    A->>A: Check type and size, hash, store
    A->>D: Save document and job
    A->>Q: Queue job id
    A-->>U: 202 with job id
    Q->>W: Deliver job id
    W->>D: Look up parsed IR by file hash
    W->>W: Parse and normalize if not cached
    W->>L: Send numbered blocks
    L-->>W: Field proposals
    W->>W: Locate, validate, check fidelity
    opt Validation failed, 2 retries at most
        W->>L: Send the errors
        L-->>W: Corrected proposals
    end
    W->>D: Save template version 1, finish job
    U->>A: Poll job status
    A-->>U: succeeded with template id
```

The database row is saved before the job is queued. If Redis is down at that moment, the row stays `queued` and a periodic check queues it again. Tasks are safe to run twice: a job that already has a result is skipped.

### B. Plain-English prompt to template

1. The user submits a prompt. The API checks its length, creates a job and returns `202`.
2. The LLM returns a layout draft: a list of blocks, with fields written as `{{field_name}}`.
3. Code turns the draft into an IR. Unknown block types, invalid names and disallowed styles are rejected, and the errors go back to the model.
4. The worker saves version 1 as a draft and renders a preview with sample values.
5. The user edits text and fields. The browser sends each block as pieces of text and fields, and the server calculates positions again.
6. Saving creates a new version.

**Keeping output safe:** the LLM can only return known block types and plain text. All text is HTML-escaped when rendered. The Jinja2 page is part of the codebase, so neither the user nor the LLM can add template code. The preview is shown in a sandboxed iframe with scripts disabled.

### C. Local processing with Ollama

1. Configuration sets the default provider, model names, addresses and timeouts.
2. Each document has a `private` flag. When it is on, the factory can only return the Ollama provider, whatever the default is.
3. Before queuing, the API checks that Ollama is running and has the model.
4. If Ollama is unavailable, the API returns `503` with the command that fixes it, such as `ollama pull <model>`. If it stops during a job, the job retries and then fails with the same advice.
5. A private document **never** falls back to OpenAI. Failing is safer than quietly sending confidential text to a cloud service.

### D. Fill and export

1. The user sends one JSON record or a CSV file. A CSV column maps to the field with the same name, and the UI lets the user correct the mapping.
2. Every row is checked for missing, unknown and wrongly typed values.
3. Placeholders are replaced from the end of the text to the start, so earlier positions stay correct. Repeating table rows are expanded.
4. Each row becomes one output. A bad row is reported with its row number and does not stop the others.
5. Bulk results are downloaded as a ZIP. The job ends as `succeeded`, `partially_failed` or `failed`.

## 9. Database design

Eight tables hold everything except the files themselves.

```mermaid
erDiagram
    USERS ||--o{ DOCUMENTS : owns
    USERS ||--o{ PARSED_DOCUMENTS : owns
    USERS ||--o{ TEMPLATES : owns
    USERS ||--o{ JOBS : starts
    DOCUMENTS |o--o{ TEMPLATES : "converted into"
    TEMPLATES ||--|{ TEMPLATE_VERSIONS : has
    TEMPLATE_VERSIONS ||--o{ RENDERS : "used by"
    JOBS ||--o{ RENDERS : produces
    JOBS ||--o{ LLM_CALLS : makes
```

Every table has `id uuid` as primary key and `created_at timestamptz`, except where noted. FK means foreign key.

| Table | Purpose | Main columns | Indexes and constraints |
| --- | --- | --- | --- |
| `users` | Accounts | `email text`, `password_hash text` | Unique `email` |
| `documents` | One row per upload | `owner_id uuid FK`, `filename text`, `media_type text`, `size_bytes bigint`, `sha256 char(64)`, `storage_key text`, `private boolean` | `(owner_id, created_at)` |
| `parsed_documents` | Cache of extracted content | `owner_id uuid FK`, `sha256 char(64)`, `parser_version int`, `ir jsonb` | Primary key `(owner_id, sha256, parser_version)` |
| `jobs` | State of background work | `owner_id uuid FK`, `type text`, `status text`, `stage text`, `progress int`, `input jsonb`, `result jsonb`, `error_code text`, `error_message text`, `attempts int`, `started_at`, `finished_at` | `(owner_id, created_at)`, `(status, created_at)` |
| `templates` | Stable identity of a template | `owner_id uuid FK`, `name text`, `source_document_id uuid FK null`, `current_version int`, `status text` | `(owner_id, created_at)` |
| `template_versions` | Full copy of each saved version | `template_id uuid FK`, `version int`, `ir jsonb`, `ir_version int`, `created_by text`, `note text` | Unique `(template_id, version)` |
| `renders` | One output file, or one failed row | `job_id uuid FK`, `template_version_id uuid FK`, `row_number int`, `format text`, `status text`, `storage_key text`, `error jsonb` | Unique `(job_id, row_number, format)` |
| `llm_calls` | Cost, speed and quality tracking | `job_id uuid FK`, `provider text`, `model text`, `prompt_version text`, `input_tokens int`, `output_tokens int`, `latency_ms int`, `cost_usd numeric`, `outcome text` | `(job_id)`, `(created_at)` |

### Choices worth defending

- **IR as one JSONB value.** A template is always read and saved whole. Splitting blocks into rows adds joins and ordering problems with no useful query in return.
- **Versions never change.** Every render points to the exact version it used, so an old letter can always be explained.
- **Cache is per user.** A shared cache would let one user learn that someone else had uploaded the same file.
- **`parser_version` is in the cache key.** Improving a parser must not return old results.

### Where data lives

| PostgreSQL | File storage |
| --- | --- |
| Users, job state, templates and versions, extracted IR, call metrics | Uploaded files, extracted images, finished PDF, DOCX and HTML files, ZIP exports |

File storage is a local folder in version 1, behind a `Storage` interface with `save`, `open` and `delete`. AWS S3 is not needed: one machine runs everything. S3 becomes useful when several servers must share files. At that point one new class implements the same interface.

## 10. API specification

All paths start with `/api/v1`. Anything that calls an LLM or creates final files returns `202` and a job id. Everything else answers directly.

| Method and path | Request | Success | Specific errors |
| --- | --- | --- | --- |
| `POST /auth/token` | Email, password | `200` token | `401` wrong details |
| `POST /documents` | Multipart `file`, `private` | `202` `{document_id, job_id}` | `413` too large, `415` wrong type, `503` provider unavailable |
| `GET /documents/{id}` |  | `200` metadata |  |
| `GET /documents/{id}/ir` |  | `200` extracted IR | `409` not parsed yet |
| `DELETE /documents/{id}` |  | `204` | `409` job still running |
| `GET /jobs/{id}` |  | `200` status, stage, progress, result or error |  |
| `POST /templates/generate` | `{prompt, name, private}` | `202` `{job_id}` | `503` provider unavailable |
| `GET /templates` | `limit`, `cursor` | `200` list |  |
| `GET /templates/{id}` | `version` optional | `200` template and fields |  |
| `GET /templates/{id}/versions` |  | `200` version list |  |
| `PUT /templates/{id}` | `{base_version, name, blocks, fields, note}` | `200` new version | `409` someone saved a newer version |
| `POST /templates/{id}/preview` | `{version, data}` | `200` HTML |  |
| `POST /templates/{id}/render` | JSON record, or multipart CSV, plus `format` and `version` | `202` `{job_id}` | `413` more than 500 rows |
| `GET /renders/{id}/download` |  | `200` file | `409` not finished |
| `GET /jobs/{id}/download` |  | `200` ZIP | `409` not finished |
| `GET /providers` |  | `200` available providers and models, never keys |  |
| `GET /health` |  | `200`, or `503` if the database or Redis is down |  |

Errors that apply everywhere: `401` not signed in, `404` not found or owned by someone else, `422` invalid input. Returning `404` for another user’s data avoids confirming that it exists.

### Example: upload, then poll

The upload replies `202`:

```json
{"document_id": "7d0c...", "job_id": "a41e..."}
```

`GET /jobs/a41e...` while running:

```json
{"id": "a41e...", "type": "convert", "status": "running", "stage": "detecting_fields", "progress": 60, "result": null, "error": null}
```

And when finished:

```json
{"id": "a41e...", "type": "convert", "status": "succeeded", "stage": "done", "progress": 100, "result": {"template_id": "c98f...", "version": 1, "needs_review": false}, "error": null}
```

### Synchronous or background?

A request stays synchronous when it reliably finishes in well under a second. Preview fits because it only produces HTML. LLM calls, parsing, PDF rendering and bulk work go to the worker. They can outlast a browser or proxy timeout, and they must survive a closed tab.

Polling every 1 to 2 seconds is enough for version 1. Server-Sent Events could replace it later without changing the job model.

## 11. Security

Uploaded files, prompts and LLM answers are all untrusted input.

| Risk | Mitigation |
| --- | --- |
| Fake file type | Check the content signature and open it with the parser. Do not trust the extension |
| Huge file or DOCX zip bomb | Limit upload size, unpacked size, page count and parse time |
| Malicious document | Parse in the worker container as a non-root user with memory and time limits. Never run macros |
| Script in uploaded HTML | Convert to the IR, which has no place for scripts. Escape all text on output |
| Server fetches a private address through HTML | Ignore remote images and CSS on input. Block all network and file URLs in WeasyPrint |
| Jinja2 template injection | Compile only the project’s own page file, with autoescape on and a sandboxed environment as a second barrier |
| Prompt injection inside a document | Mark document text as data, give the model no tools, and accept only validated fields. The worst result is wrong fields, which the user reviews |
| Reading another user’s data | Filter every query by owner. Test it for each endpoint |
| Leaked API key | Environment variables only, `.env` ignored by Git, secret scanning on GitHub |
| Confidential text in logs | Log ids, sizes and timings. Never log document text, prompts, field values or filenames |
| Path tricks in filenames | Store under a generated key. The original name is only a label |
| Formula injection through CSV | CSV is input only. If CSV export is added, escape cells that start with `=`, `+`, `-` or `@` |
| Stolen passwords | Argon2 hashes, short-lived tokens, a limit on sign-in attempts |

## 12. Technology choices and cost

The full project can be built and demonstrated for free on one laptop. OpenAI is the only paid part, and it is optional.

| Need | Choice | Why this one | Main alternative |
| --- | --- | --- | --- |
| API | FastAPI, Pydantic v2 | Typed requests, automatic API docs, same models as the LLM schemas | Django: more built in than this needs |
| UI | Pages served by FastAPI, small JavaScript | Field editing and preview need control. No second service | Streamlit: quicker to start, awkward for an editor |
| PDF reading | PyMuPDF | Fast, gives fonts and positions, finds tables | pdfplumber: MIT licence, slower |
| DOCX | python-docx | Reads and writes Word files directly | Pandoc: extra program, less control |
| HTML reading | BeautifulSoup with the lxml engine | Repairs missing closing tags like a browser, and was the fastest engine tested | lxml alone: stricter |
| PDF writing | HTML through WeasyPrint | One HTML renderer serves both preview and PDF | Headless Chrome: heavier |
| Database | PostgreSQL | Relations and JSONB in one place | MongoDB: loses the relations |
| Jobs | Redis and RQ | Small, active, each job runs in its own process | Celery: more features and more setup |
| LLM | Ollama, then OpenAI | Free and private first, stronger model for comparison | One provider only: nothing to compare |
| Migrations | Alembic | Versioned database changes | Manual SQL |

### Two things to know early

- **Licence.** [PyMuPDF is offered under AGPL or a commercial licence](https://pymupdf.readthedocs.io/en/latest/about.html). A public repository under AGPL-3.0 is the simple way to comply. To use MIT instead, swap in pdfplumber.
- **Windows.** WeasyPrint needs the Pango library, and its [setup guide warns that Windows installation may not be easy](https://doc.courtbouillon.org/weasyprint/stable/first_steps.html). RQ’s normal worker relies on `fork`, which Windows lacks. Both run in Docker, which avoids the problem.

### Development machine: Windows 11, 8 GB RAM

| Limit | Decision |
| --- | --- |
| Windows, Docker and an LLM share 8 GB | Start with local models of about 3 to 4 billion parameters in 4-bit form. Larger ones will probably swap to disk |
| Docker Desktop takes memory of its own | Run Ollama directly on Windows, not in a container. Cap Docker’s memory at about 2 GB |
| Small models make more mistakes | Use smaller chunks, one LLM call at a time, and rely on the validator. Measure the gap in evaluation |
| Python 3.14 is installed | Use Python 3.12 inside the project, through `uv`, to match the Docker image. The system Python stays as it is |

### Cost

| Item | Cost |
| --- | --- |
| Python, PostgreSQL, Redis, RQ, WeasyPrint, Ollama and local models | Free |
| Docker Desktop for personal use, GitHub Actions on a public repository | Free |
| AWS | Not used |
| OpenAI API | Paid per use. Needed only to compare providers |

## 13. Evaluation

Measured results are what separate this project from a demo. The golden set has 20 to 30 documents with fields marked by hand, covering all three formats, simple and complex tables, and at least three long files. Use invented or public documents only, never real personal data.

| Metric | How it is measured | Target |
| --- | --- | --- |
| Field precision | Correct fields ÷ fields proposed | 0.85 or higher |
| Field recall | Correct fields ÷ fields marked by hand | 0.80 or higher |
| Text fidelity | Documents with any unintended text change | 0 |
| Render success | Outputs that open and contain every value | 99% or higher |
| Latency per page | Median and 95th percentile, by provider | Measure first |
| Cost per page | From `llm_calls` | Measure first |
| Time saved | 3 to 5 people make one template by hand and one with DocuForge | Report the real numbers |

A field counts as correct when its position matches exactly. Name accuracy is scored separately, because `client_name` for `customer_name` is a smaller mistake than missing the field.

Keep a third of the documents aside and do not tune prompts on them. Compare against a simple baseline that finds dates, amounts and emails with regular expressions. If the LLM barely beats it, that is important to know and to say.

## 14. Roadmap

The build has 4 milestones in 8 steps. The next step starts only after the “done when” check passes.

| Step | Build | Done when |
| --- | --- | --- |
| 1.1 | Project setup, CI, IR models, normalizer, DOCX and HTML parsers | Sample files become valid IR and tests pass on GitHub |
| 1.2 | HTML, PDF and DOCX renderers, fill engine | DOCX to IR to PDF works with no text lost and no LLM |
| 2.1 | PDF parser with broken-line merging, `LLMProvider`, Ollama, field detection | Fields are detected in a real letter from the command line |
| 2.2 | Validator, retries, chunking, first 5 golden documents | Bad LLM answers are caught and the first scores are recorded |
| 3.1 | FastAPI, PostgreSQL, storage, Redis, worker, Compose for development | An upload returns a job id and ends as a saved template |
| 3.2 | Prompt to template, editor, preview, versions | A user can create, edit, preview and restore a template |
| 4.1 | Bulk fill, sign-in, OpenAI provider | A CSV with one bad row gives all the good files and one clear error |
| 4.2 | Full evaluation, production Compose, README, demo video | A stranger can run it with one command and see measured results |

Each step covers the concept, the design decision, the code, tests, edge cases and likely interview questions.

The riskiest part is PDF structure: reading order, headings and tables must be inferred from positions. That is why DOCX and HTML come first. They prove the IR before the hardest parser arrives.

## 15. Interview walkthrough

### The two-minute answer

“DocuForge turns existing business documents into reusable templates. A user uploads an offer letter, the system finds the name, date and salary, and then one CSV can produce hundreds of letters.

The main design problem is trust. If an LLM rewrites a document, it can change a number and nobody notices. So the LLM never writes the document. Each file is parsed into an intermediate representation, a typed list of blocks. The LLM only points at text that should become a field, and Python locates and applies it. I check that filling the template with its original values gives back exactly the original text.

The same representation feeds HTML, PDF and DOCX renderers, so formats never depend on each other.

LLM calls are slow, so the API returns a job id and a worker does the processing. Job state is in PostgreSQL and Redis only delivers work. Ollama and OpenAI sit behind one interface, and a private document can never reach the cloud provider.

I measured it on a hand-labelled set, using precision, recall and text fidelity.”

Add the real scores to the last line after step 4.2.

### Questions to expect

| Question | Short answer |
| --- | --- |
| Why not let the LLM output HTML? | It could change content silently, it costs more tokens, and its markup would be untrusted |
| Structured output guarantees valid JSON. Why validate? | It guarantees shape, not truth. The quoted text may not exist in the document |
| Why not ask for character offsets? | Models work in tokens and miscount characters. Exact text can be checked |
| What if the LLM misses a field? | Validation cannot see that. Recall measures it, and the user can add the field |
| Why Redis if PostgreSQL holds the jobs? | Redis delivers work at once without polling. At this scale a PostgreSQL queue would also work |
| What breaks first with 100 times the traffic? | LLM throughput. Add workers, separate queues, then use a faster provider or a GPU server |
| How does private mode fail? | It fails closed: an error, never a cloud fallback |
| What would you do differently with more time? | Edit DOCX files in place to keep their exact formatting |
