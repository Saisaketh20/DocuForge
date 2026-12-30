# DocuForge

An LLM-powered tool that turns PDF, DOCX and HTML documents into reusable templates and fills them with data.
The full design is in `docs/design.md`. Read it before planning any step. Its section 14 is the roadmap.

## Who this is for

I am building this as a portfolio project for GenAI Engineer interviews. I must be able to explain and defend every part of it. Working code that I do not understand is a failure.

## How to work with me

- Build one roadmap step at a time (1.1, 1.2, 2.1 ...). Never start the next step until I say so.
- Within a step, work in small pieces: one module and its tests, then stop and let me read it.
- Before each piece, explain in plain words: what we are building, why, the concept behind it, and the alternatives.
- After each piece, walk me through the important lines, show me how to run it, and cover likely failures and edge cases.
- Run the tests yourself and show the real output. Never say something works without running it.
- Challenge my decisions when they are poor, and suggest something better.
- If the code needs to differ from the design, tell me why first, then update `docs/design.md`.
- At the end of each step: a short summary, how it connects to earlier steps, 5 interview questions with short answers, and a check I can do myself. Then stop.

## Rules that must not be broken

1. The LLM proposes, code applies. The LLM never rewrites document text.
2. The LLM returns `block_id`, exact text and occurrence. Python computes character offsets.
3. All conversion goes through the Document IR. No direct format-to-format code.
4. User or LLM text is never compiled as a Jinja2 template.
5. A private document never reaches a cloud provider, including as a fallback.
6. Logs never contain document text, prompts, field values, filenames or keys.
7. `core/` imports nothing from FastAPI, the database, or LLM libraries.

## Environment

- Windows 11, PowerShell, 8 GB RAM. Give me PowerShell commands, not bash.
- Python 3.12 through `uv`. The system Python is 3.14: do not use it or change it.
- Docker 29 with Compose v5 is installed. It is not needed for step 1.1.
- WeasyPrint and the RQ worker run in Docker, not directly on Windows.
- Ollama runs directly on Windows, with models of about 3 to 4 billion parameters.
- Everything must be free. Ask before adding anything that costs money.

## Code standards

- `src/` layout, type hints everywhere, small functions, typed errors.
- `uv run ruff check .`, `uv run ruff format --check .` and `uv run pytest` must pass before a piece is done.
- Settings come from environment variables. Keep secrets in `.env`, and list the names in `.env.example`.
- Add a dependency only in the step that needs it, and say why.
- Test documents must be invented. Never use real personal data.
- Commit only when I ask, with a short, clear message.
