# Security

NOVA can open applications, type on your keyboard, run commands and delete files. The security
layer exists so that it only ever does those things when you asked, in the way you asked, inside
the boundaries you set.

## Threat model

* The LLM is untrusted. It may hallucinate tools, parameters, paths or commands, and it may be
  steered by text it reads (web pages, documents, emails). Its output is data, never code.
* Tools are trusted code but are given the least capability needed.
* The user is the authority: risky actions need an explicit yes.

## Risk levels

`nova.security.risk_levels.RiskLevel`: `LOW < MEDIUM < HIGH < CRITICAL`.

| Level | Examples | Default behaviour |
|---|---|---|
| LOW | clock, calculator, search, open an app, read a file, create a task | runs |
| MEDIUM | create/modify a file, keyboard/mouse input, browser automation | runs (set `confirm_from_risk: MEDIUM` to ask) |
| HIGH | delete files, run a shell command, send an email | **asks** |
| CRITICAL | bulk/irreversible operations (delete a folder tree, overwrite many files) | **always asks**, cannot be pre-approved |

A tool declares its base `risk_level` and may raise it per call via `effective_risk(params)`:
`filesystem` is LOW for `read` but HIGH for `delete` and CRITICAL when the target is a directory
with many files.

## Permission manager

`PermissionManager.check(tool, risk, requires_online, effective_risk)` returns a
`PermissionDecision(allowed, needs_confirmation, reason)`:

1. `security.disabled_tools` → denied.
2. `requires_online` and online tools are off → denied ("Online tools are disabled").
3. risk ≥ `security.confirm_from_risk` → needs confirmation.
4. CRITICAL → needs confirmation even if the user said "always allow" this session.
5. `grant_for_session(tool)` remembers an *"always allow for this session"* answer for
   non-critical tools.

## Confirmation

`ConfirmationService` asks through a pluggable handler:

* **Voice** (`VoiceConfirmationHandler`): NOVA speaks the impact and listens for yes/no.
* **stdin** (`stdin_handler`): text prompt in the CLI.
* **UI** (`ConfirmationDialog`): modal dialog with the exact action and affected items.

The message always states the concrete impact, e.g.

```
This will delete 24 files from C:\Users\reddy\Downloads. Do you want to continue?
```

Anything other than a clear yes is treated as no. The answer, whichever way it was given, is
recorded in the audit log.

## Filesystem sandbox

`PathGuard` (`nova.security.sandbox`):

* every path is expanded and resolved (symlinks, `..`, `~`) before checking;
* null bytes are rejected;
* the path must be inside one of `security.allowed_paths` (default: your home directory);
* it must not be inside any of `security.denied_paths` (default `~/.ssh`, `~/.gnupg`, `~/.aws`);
* violations raise `SandboxViolation`, which tools turn into a friendly failure.

Used by the file assistant, RAG indexing, the image tool, notes export and plugins that opt in.

## Command sandbox

`CommandGuard` decides whether the `shell` tool may run a command:

* the executable must be in `security.shell_allowlist` (git, python, pip, pytest, npm, …);
* the command is split with `shlex` and executed **without a shell** — no `|`, `>`, `&&`, `;`,
  backticks or `$()` are honoured, and their presence is rejected outright;
* dangerous patterns are blocked regardless of allowlist: `rm -rf`, `del /s`, `format`,
  `shutdown`, `reboot`, `mkfs`, `dd`, `git push --force`, `pip install` from arbitrary URLs, …;
* `security.max_shell_timeout` kills runaway processes; output is truncated;
* the tool is HIGH risk, so it asks before every run by default.

The LLM cannot pass a raw command line to the OS under any configuration.

## Desktop and input control

Applications are launched only from the `AppCatalog` (VS Code, Chrome, Terminal, Explorer, …
plus whatever you add) — never from a free-form command. Keyboard/mouse control is MEDIUM risk
and disabled if `pyautogui` is missing. Screenshots are on-demand only.

## Structured output

Every LLM decision is parsed into a pydantic model (`Intent`, `ToolCall`, `ExtractedTask`,
`MeetingSummary`, …). `nova.llm.structured_output` extracts the JSON, validates it and rejects
anything that does not fit — unknown tools, missing required fields, wrong types. Rejected
output falls back to plain chat or a clarifying question.

## Secrets

* Read from environment variables / `.env` by `nova.security.secrets.get_secret()` at the moment
  a tool needs them.
* Never written to `config.yaml`, the database, transcripts or logs. The JSON logger redacts
  values of keys matching `token`, `password`, `secret`, `key`, `authorization`.
* `.env` and `config.yaml` are git-ignored; `.env.example` lists the names only.

## Audit log

Every tool execution writes an `audit_logs` row and a log line:

```
2026-08-25 11:20:04  request="delete temp files"  tool=filesystem  action=delete
risk=HIGH  approval=YES  result=success  latency_ms=42
```

Denied and refused actions are logged too (`approval=NO` / `DENIED`). The Diagnostics page shows
the recent audit trail.

## Privacy defaults

| Data | Default |
|---|---|
| Raw audio | not stored (`logging.store_audio: false`) |
| Screenshots | not stored (`vision.store_screenshots: false`) |
| Internet | off (`online.enabled: false`) |
| Everything else | `data/` on this machine |

## Security tests

`tests/security/` covers path traversal (`../../etc/passwd`, symlinks, null bytes), denied
directories, dangerous shell commands, shell metacharacters, disabled tools, online tools while
offline, CRITICAL always confirming, and malformed LLM JSON never reaching a tool.
