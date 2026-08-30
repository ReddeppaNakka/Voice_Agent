# Tools

Every capability NOVA can *do* is a tool: a class with a name, a description the router can read,
a pydantic input model, a risk level and a `run()` method. Core tools and plugin tools share the
same contract, registry, permission checks and audit log.

`nova --list-tools` prints the live table. `LOCAL` / `ONLINE` marks whether the tool can contact
the internet; ONLINE tools are blocked entirely unless `online.enabled` is true.

## Built-in tools

| Tool | Risk | LOCAL / ONLINE | What it does | Example utterances |
|---|---|---|---|---|
| `current_time` | LOW | LOCAL | Local time, date, weekday — deterministic, no LLM | "What time is it?", "What's the date today?" |
| `calculator` | LOW | LOCAL | Arithmetic, percentages, unit conversions, day counts. Uses a safe expression evaluator, never `eval` | "What's 25 times 91?", "15 percent of 480", "How many days until Dec 25?", "12 km in miles" |
| `system_info` | LOW | LOCAL | OS, Python, CPU count, memory usage | "How much memory is free?" |
| `memory` | LOW | LOCAL | Remember / recall / forget facts about you | "Remember that I prefer dark mode", "What do you remember about me?", "Forget that" |
| `notes` | LOW | LOCAL | Capture, search, list, delete notes | "Remember that the client meeting is on Friday", "What notes did I make this week?" |
| `task_manager` | LOW | LOCAL | Create, list, complete, update, delete tasks with priority and due date | "Add a high priority task to finish the API", "What do I need to finish today?", "Mark the API task as done" |
| `reminder` | LOW | LOCAL | Timed reminders, announced by voice | "Remind me in 30 minutes to stretch", "Remind me tomorrow evening to call Mom" |
| `calendar` | LOW | LOCAL | Local calendar events | "Add a meeting Friday at 3", "What's on my calendar this week?" |
| `daily_briefing` | LOW | LOCAL (+ONLINE extras) | Tasks, meetings, reminders, notes; weather and news when online | "Give me my morning briefing" |
| `filesystem` | LOW → HIGH | LOCAL | Find, list, read, summarise, open, create, delete inside allowed folders. `delete` and overwrite escalate to HIGH | "Find my resume", "Summarize this PDF", "Delete everything in Downloads" (asks first) |
| `git` | LOW | LOCAL | Read-only status, log, branches, diff stat | "Show git status", "What changed recently?" |
| `shell` | HIGH | LOCAL | Run one allowlisted executable without a shell | "Run the tests", "Run pip list" |
| `desktop_control` | LOW | LOCAL | Open/close/focus applications from the app catalog, list windows | "Open VS Code", "Switch to Chrome", "Close Spotify" |
| `input_control` | MEDIUM | LOCAL | Type text, keys, hotkeys, click, move, scroll | "Type hello world", "Press ctrl s", "Scroll down" |
| `browser` | MEDIUM | LOCAL | Playwright: open, search, read page text, fill forms | "Open github.com", "Search the web for Piper voices" |
| `screen` | LOW | LOCAL | Screenshot → vision model | "What's on my screen?", "Explain this error", "What does this chart show?" |
| `image` | LOW | LOCAL | Analyse an image file, read its text | "Describe the image on my desktop called chart.png" |
| `meeting` | LOW | LOCAL | Start / stop / status / summary of meetings | "Start meeting", "Stop meeting", "Summarize my meeting" |
| `study` | LOW | LOCAL | Explain, quiz, grade, track weak topics | "Teach me recursion", "Quiz me on binary trees" |
| `job` | LOW | LOCAL | Analyse a job description, compare with resume, interview practice, track applications | "Compare this job description with my resume", "Track an application at Acme" |
| `email` | LOW → HIGH | LOCAL / ONLINE | Summarise, draft (saved locally), send after confirmation | "Draft a reply to this email" … "Send it" |
| `weather` | LOW | ONLINE | Current conditions and forecast (Open-Meteo) | "What's the weather tomorrow in Hyderabad?" |
| `web_search` | LOW | ONLINE | DuckDuckGo search | "Search the web for Ollama vision models" |
| `news` | LOW | ONLINE | RSS headlines, optional topic filter | "Find today's AI news" |
| `github` | LOW | ONLINE | Latest repositories for a user, repo summary | "Show my latest GitHub repository" |

## Selection flow

```
utterance
  → IntentRouter: control words → deterministic rules → LLM classification (JSON)
  → Intent{intent, confidence, parameters}   (pydantic-validated)
  → Planner: Intent → ToolCall(tool, params)
  → Executor:
       tool.input_model(**params)            reject malformed input
       tool.effective_risk(params)           per-call risk (read vs delete)
       PermissionManager.check(...)          disabled? online blocked? needs confirmation?
       ConfirmationService.ask(...)          voice / stdin / UI dialog
       tool.execute(params, ctx)             ToolResult(success, output, data)
       AuditLog.record(...)                  who/what/risk/approval/result
       Diagnostics.observe("tool.<name>")    latency
```

The LLM only ever chooses *which* tool and *what* parameters; it cannot invent tools or bypass
the validation and permission steps.

## The `Tool` contract

```python
from pydantic import BaseModel, Field
from nova.security.risk_levels import RiskLevel
from nova.tools.base import Tool, ToolContext, ToolResult

class CountdownInput(BaseModel):
    event: str = Field(..., description="What the countdown is for")
    date: str = Field(..., description="Natural language date, e.g. 'next Friday'")

class CountdownTool(Tool):
    name = "countdown"
    description = "Tells how many days remain until an event."
    input_model = CountdownInput
    risk_level = RiskLevel.LOW
    requires_online = False
    modes = ()                       # empty = every mode; or ("productivity",)
    examples = ("how many days until my exam",)

    def run(self, params: CountdownInput, ctx: ToolContext) -> ToolResult:
        from nova.tools.dates import parse_when
        when = parse_when(params.date)
        if when is None:
            return ToolResult.fail(f"I couldn't understand the date '{params.date}'.")
        days = (when.date() - ctx.now.date()).days
        return ToolResult.ok(f"{days} days until {params.event}.", days=days)
```

* `output` is what NOVA says — keep it short and natural.
* `data` carries structured details for the UI and for follow-up steps.
* Return `ToolResult.fail()` for expected failures; unexpected exceptions are caught by
  `Tool.execute` and turned into a failed result (never a crash).
* Override `effective_risk(params)` when risk depends on the request.
* `ToolContext` gives access to `container`, the raw request text, the current mode and `now`.

Register in `nova/tools/builtin.py` (core) or ship it as a plugin (see [plugins.md](plugins.md)).

## Date parsing

`nova.tools.dates.parse_when` powers reminders, tasks, calendar and meeting deadlines. Rules run
first, `dateparser` is the fallback. Understood forms include:

```
today, tonight, tomorrow, day after tomorrow, tmrw
in 30 minutes, in two hours, after 2 hours, in a couple of days
Friday, next Monday, this weekend, end of week, end of month
at 5, 5 pm, 17:30, tomorrow evening, after lunch, tonight at 9
25 December, Aug 30, 2026-09-01
repu (Telugu: tomorrow), ellundi (day after), ivala (today), kal (Hindi: tomorrow/yesterday — flagged ambiguous)
```

When only a day is given, 09:00 is assumed. Ambiguous phrases (`kal`, bare "Friday" when today is
Friday) are flagged so the agent can confirm instead of guessing.

## Multilingual and code-mixed input

Intent rules and the date parser accept common Telugu/Hindi transliterations, so utterances such
as *"Repu meeting undi"*, *"Kal API complete karna hai"* and *"Tomorrow deployment ki ready
undali"* route to tasks/reminders without translation. The LLM classifier is prompted to treat
mixed-language text as normal input.
