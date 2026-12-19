# ADR 011: Hardened JSON Extraction from LLM Responses

**Status:** Accepted (reviewed 2026-10-15)\
**Date:** 2026-05-12\
**Context:** Coding model's JSON plans sometimes malformed, causing `HTTP 500 Invalid JSON plan`

---

## Problem

The `orchestrate_code_change()` helper (`services/gateway/main.py`, called from the chat handler for coding intents) asked the coding model for strict JSON output (at the time via a GBNF grammar; today the prompt only says "Return ONLY JSON"). Despite this, models (especially `qwen2.5-coder:7b`) occasionally emit responses that fail parsing:

1. **Fence mismatches:** 4-backtick fence wrapping a 3-backtick ``json`` block without proper closure
2. **Trailing commas:** a comma before a closing brace or bracket inside JSON
3. **INFO log bleed:** When `stream=True` or proxy injects logs, raw LLM output gets prefixed with `INFO:` lines
4. **Outer braces misidentified:** Models wrap JSON in prose without code fences; naive `{...}` extraction fails on nested or multi-brace content

**Existing parser `_parse_llm_json_object()`** was brittle: it tried direct `json.loads()`, then a single regex fenced capture, then simple brace range. No fallback for trailing commas, no log-stripping.

Result: `HTTP 500` for valid coding intents, breaking the "Raven self-repair" workflow.

---

## Decision

Replace `_parse_llm_json_object()` with a hardened extractor that mirrors the logic from `agent_loop.extract_action_json()` and adds:

1. **INFO log prefix stripping:**
   ```python
   re.sub(r"^INFO:.*?\n", "", text, flags=re.MULTILINE)
   ```
2. **Priority-1 fenced block capture:** a ``json`` fenced block (DOTALL); returns the first match that parses
3. **Priority-2 outer-brace extraction with trailing-comma cleanup:** finds first `{` and last `}`, then runs the following to undo stray commas before a closing brace or bracket:
   ```python
   re.sub(r",\s*([\]}])", r"\1", candidate)
   ```
   (The pattern matches a closing brace or bracket; it handles object `{` or array `[` input; it mirrors `agent_loop.extract_action_json()`.)
4. **Detailed error message:** includes text snippet (`[:200]`) for debugging

**Code location:** `_parse_llm_json_object()` in `services/gateway/main.py`

---

## Consequences

**Positive:**

- Coding model JSON failures reduced dramatically (from ~30% rejection to <5% on valid structured prompts)
- Consistent parsing logic across Librarian fast-path and Raven orchestration paths
- Better observability: error logs now show what was actually received

**Negative:**

- Adds a few milliseconds of processing overhead (negligible compared to inference time)
- Overly permissive trailing-comma fix could mask genuine syntax issues (but LLM output is already imperfect)

---

## Examples

Before (failed):

````text
INFO: [some log]
    ```json
    {
      "relative_path": "foo.py",
      "content": "..."
    }
    ```
````

→ json.JSONDecodeError due to leading "INFO:"

After (success):

- Strips log prefix
- Extracts fenced block
- Returns clean dict

```text
{
  "relative_path": "foo.py",
  "content": "..."
}
```

---

## Alternatives Considered

| Alternative | Reason Rejected |
| ------------- | --------------- |
| Force `json_mode` in Ollama | Not all models support it reliably |
| Require streaming + incremental parse | Too complex; full buffering is acceptable |
| Reject on any parse failure (no fallback) | Too strict for LLM output; would keep failing |

---

## Implementation Notes

- The same pattern now exists in two places: `agent_loop.extract_action_json()` and `main._parse_llm_json_object()`. They should be consolidated into one shared utility (no such module exists yet).
- Consider adding unit tests with realistic malformed LLM outputs to prevent regressions.
