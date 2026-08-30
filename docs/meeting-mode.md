# Meeting mode

Meeting mode turns NOVA into a local note-taker: it records, transcribes, labels speakers and
produces a structured summary with action items. Everything stays on disk under
`data/meetings/` and in `data/nova.db`.

## Using it

```
"Start meeting."                     → begins recording ("Meeting Aug 25 15:33")
"Start meeting called sprint review" → named meeting
"Meeting status."                    → elapsed time, segments so far
"Stop meeting."                      → transcribe remaining audio, summarise, create tasks
"Summarize my meeting."              → spoken executive summary of the last meeting
```

or `nova --mode meeting`, or the **Meetings** page in the UI (start/stop, live segments, past
meetings with their summaries and tasks).

## Pipeline

```
Microphone
  → MeetingRecorder      chunks of meeting.segment_seconds (15 s), VAD-trimmed
  → transcription        Whisper, per chunk, on a worker thread while recording continues
  → DiarizationService   speaker label per segment
  → MeetingStore         segments saved with start/end, speaker, text
  → Summarizer           LLM (structured JSON) → MeetingSummary
  → DecisionExtractor    decisions and open questions
  → TaskExtractor        action items (rules first, LLM refinement optional)
  → tasks table          each confident action item becomes a task with source=meeting:<id>
```

## Output

`MeetingSummary` contains:

| Section | |
|---|---|
| Executive summary | 2–4 sentences |
| Participants | speaker labels, mapped to names when known |
| Topics | |
| Decisions | with the quote they came from |
| Tasks | title, assignee, assigned_by, deadline, priority, confidence, quote |
| Risks / Blockers | |
| Follow-ups | |

Summaries are stored as JSON and Markdown in `data/meetings/<id>/` alongside the transcript.

## Speaker identification

`meeting.diarization`:

| Engine | Needs | Behaviour |
|---|---|---|
| `none` | — | everything is `Speaker 1` |
| `energy` (default) | — | lightweight change detection on spectral/energy features; good enough to separate a few speakers in turn-taking conversations |
| `pyannote` | `pyannote.audio` + HF token | neural diarization, much better in overlapping speech, needs a GPU to be fast |

Labels are `Speaker 1`, `Speaker 2`, …. Map them to people:

```yaml
meeting:
  known_speakers:
    "Speaker 1": Reddy
    "Speaker 2": Manager
```

or by voice after a meeting: *"Speaker two is Munidhar."* Mappings persist in the `speakers`
table and are reused in later meetings.

## Action-item extraction

`nova.meeting.task_extractor` is deterministic first so it works with no LLM at all:

| Pattern | Example | Result |
|---|---|---|
| Direct assignment | "Reddy, finish the API by Friday." | assignee=Reddy, deadline=Friday, confidence=high |
| Please-form | "Munidhar please deploy this today." | assignee=Munidhar, confidence=high |
| Self commitment | "I'll finish the API." / "I can take care of testing." | assignee=speaker, confidence=high |
| Implicit / group | "We need to update the docs." | assignee=None, confidence=medium |
| Unclear | "Someone should fix this." | **Needs Confirmation**, confidence=low |
| Code-mixed | "Reddy, repu deployment ki ready undali." / "Kal API complete karna hai." | parsed the same way; `repu`/`kal` become dates |

Each extracted task keeps the original sentence in `quote`. Deadlines go through
`nova.tools.dates.parse_when`. Priority is inferred from words like *urgent*, *asap*, *critical*
(high) or *when you get a chance* (low).

Only tasks with high or medium confidence are created automatically; low-confidence ones are
listed under *Needs confirmation* in the summary and the UI, where one click (or "yes, add it")
creates them.

An optional LLM pass (`refine_with_llm`) can improve titles and catch assignments the rules
missed; its output is validated against the same `ExtractedTask` model.

## Privacy

Meeting audio is kept only as long as needed to transcribe the current chunk unless
`logging.store_audio` is true. Transcripts and summaries are local files; delete
`data/meetings/<id>` and the corresponding rows to remove a meeting (the UI has a delete
button).
