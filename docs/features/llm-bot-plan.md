# Second computer player: an LLM through Codex CLI (plan)

Status: plan, nothing built. Written 2026-12-17 from measurements on this server.

Goal: two kinds of computer player. The room admin picks one per seat:

| Engine | What decides | Cost | Typical latency |
|---|---|---|---|
| `local` (today's bot) | `ml/serve.py`, our own trained model | CPU only | 0.07–1.7 s |
| `codex` (new) | an OpenAI model through `codex exec`, headless | tokens from a ChatGPT plan (or API key, see Decisions) | ~5 s |

Fallback chain on every decision: **codex → local → random**. A broken or slow LLM never stalls a round.

## Measurements so far (2026-12-17)

Prompt: black card + 10 white cards (Hungarian), answer forced by a JSON schema. Lean settings (below).

| Setup | Input tok | Output tok | Reasoning tok | Time | Note |
|---|---|---|---|---|---|
| codex 0.144.5, gpt-5.6-luna, effort low | 830 | 15 | 0 | 2.0 s | 3 built-in tools can't be switched off (~575 tok) |
| codex 0.164.0, gpt-6-luna, effort low | 532 | 93 | 76 | 5.3 s | 1 small built-in tool left |
| codex 0.164.0, gpt-5.6-luna, effort low | 532 | 80 | 63 | 5.5 s | |
| **codex 0.164.0, gpt-5.6-luna, effort none** | **532** | **15** | **0** | 5.1 s | same pick; cheapest |
| pick-2 card + `new_hand` option, saved thread | 1305 | 144 | 0 | 6.3 s | not ephemeral: costs more (see Threads) |
| 2nd turn, same thread (`codex exec resume`) | 3320 | 270 | 0 | 6.6 s | whole history re-sent, no cache hit |

- Where the 532 go: our prompt 197 (Hungarian: ~2.7 characters/token, English ~4), schema 42, one-line
  instruction 17, Codex's remaining tool ~250 and message framing.
- About 1–1.5 s of each call is the Codex process starting; the rest is network + model.
- Floor without Codex (direct API call): ~256 tokens, no tool overhead.

### Lean settings (what makes 13k tokens → ~530)

`codex exec - --json --output-schema <file> -o <file> --sandbox read-only --ephemeral --skip-git-repo-check
--ignore-user-config`, plus:

- `-c model_catalog_json=<lean copy>`: a copy of the model's catalog entry with `base_instructions` and
  `model_messages.instructions_template` replaced by one sentence; the tool-mode keys **removed** (`null` does
  not parse).
- `--disable <every enabled feature>`, `-c web_search=disabled`, `-c include_*_instructions=false`,
  `-c skills.include_instructions=false`, `-c project_doc_max_bytes=0`, `-c model_reasoning_effort=none`.
- These are internal Codex settings. **Pin the Codex version** in the image and alert on tokens per call
  (Monitoring): an upgrade that breaks a setting shows up as input tokens jumping into the thousands.
- The account's model list depends on the Codex version (0.144.5 offered only gpt-5.6-luna, 0.164.0 offers
  gpt-6-luna too). Read it with `codex debug models`.

## Architecture

```
game (bot.py) ── HTTP ──► eek-model   (local engine, exists)
             └── HTTP ──► eek-llm     (new: LangChain + Codex CLI subprocess)
                               └── falls back: the game calls eek-model, then random
```

A separate `eek-llm` service, like `eek-model`:

- The game container stays small (no Codex binary, no Node, no LangChain).
- The ChatGPT/API credential lives only in `eek-llm`, not in the game.
- `bot.py` already handles deadlines and fallback over HTTP; it gains an engine per seat.

### API: `POST /choose`

The local model returns a score per card; an LLM is better at choosing whole answers. So `eek-llm` gets its
own endpoint, and `bot.py` gets a small engine abstraction (`decide_submit`, `decide_vote`):

```
{"task": "submit", "black": "...", "pick": 2, "cards": ["...", ...]}
  -> {"picks": [6, 10], "new_hand": false, "usage": {...}, "model": "gpt-5.6-luna", "engine_version": "codex-0.164.0+p1"}
{"task": "judge", "black": "...", "submissions": [["..."], ["...", "..."]], "exclude": [2]}
  -> {"winner": 1, "usage": {...}, ...}
```

- `pick` 1–3: picks come back in blank order (tested with a pick-2 card: valid, ordered).
- Judging sees whole multi-card submissions; no averaging of card scores.
- `engine_version` = Codex version + prompt version, so a prompt change is a new "model version" in the log.

### New hands

Today the local bot may ask for a new hand up to 3 times a round when its best card scores below a cut-off.
For the LLM: the schema has `new_hand: true|false` ("no card is funny at all").

- Each new hand is another full call (~550 tokens, ~5 s). Within the 10 s deadline **at most 1 new hand**
  fits, so the cap for `codex` is 1 (config).
- Untested how often the model actually asks (1 sample: it didn't). LLMs rarely refuse to pick; measure the
  rate before tuning.

### Threads: one per game? Possible, not worth it

`codex exec resume <thread>` works, but every turn re-sends the whole history: turn 2 cost 3320 input tokens
against ~530 for a fresh call, with no prompt-cache discount. Each call is independent anyway (a new black
card and hand). Decision: **stateless, ephemeral calls**. If the bot should "remember" the game (running
jokes, not repeating itself), add a short summary of its earlier picks to the prompt ourselves: a few dozen
tokens, under our control.

## LangChain in `eek-llm`

LangChain has no Codex CLI integration, so we write one small adapter. What LangChain then gives us:

| Need | LangChain piece |
|---|---|
| Route by task (submit / judge) and engine | `RunnableBranch` / `RunnableLambda` router |
| Codex as a model | a custom `BaseChatModel` (`ChatCodexCLI`): subprocess, JSON events, `usage_metadata` |
| Structured answer, validated | output schema + a Pydantic parser; invalid → error path |
| codex → local → random | `.with_fallbacks([...])` (local and random wrapped as Runnables) |
| Token counting | `UsageMetadataCallbackHandler` per request → logs and metrics |
| Switch to an API key later | swap `ChatCodexCLI` for `ChatOpenAI`; nothing else changes |

Use `langchain-core` (plus `langchain-openai` only if we switch to the API), not the full `langchain` package.
No `.with_retry()` on the Codex path: a retry doesn't fit in the deadline; the fallback is the retry.

## Failure handling

| Failure | Detect | Do |
|---|---|---|
| Refusal / no answer | `turn.failed` event, empty or non-JSON last message | fallback; count `outcome="refused"` |
| Invalid answer | wrong count, out of range, duplicate, own submission when judging | fallback; `outcome="invalid"` |
| Timeout | the request deadline (from `bot.py`) minus a margin | kill the process group; `outcome="timeout"` |
| Network / 5xx | `error` event, non-zero exit | fallback; `outcome="error"` |
| Plan usage limit reached | the limit error message | circuit breaker: stop calling Codex until the limit resets; alert |
| Logged out / token expired | auth error | circuit breaker + alert (needs a human `codex login`) |
| Codex upgrade broke lean mode | input tokens per call > 1,000 | alert |
| Too many games at once | concurrency semaphore (e.g. 3 Codex processes) | no free slot within the deadline → fallback at once |
| Daily budget spent | token counter vs `daily_token_budget` | stop calling Codex for the rest of the day; `outcome="budget"` |

The circuit breaker opens after N consecutive failures and probes again after M minutes, so a dead Codex
doesn't add ~5 s of waiting to every turn.

## Logging and monitoring

**Gameplay log** (`server/gameplay_log.py`): the seat's model is already recorded; a Codex seat records
`codex:<model>` and `engine_version`, so the two bots stay separate and **training keeps excluding both**
(`is_model`). `probs` stays empty for Codex (it gives no probabilities).

**New table `llm_call`** (gameplay.db): game, round, seat, task, outcome, latency ms, input / cached / output /
reasoning tokens, new-hand count. No player data. This is the long-term record (Prometheus keeps 15 days).

**Prometheus** (`eek-llm` `/metrics`, scraped like `eek-model`):

- `eek_llm_requests_total{task, outcome}`
- `eek_llm_request_duration_seconds` (histogram)
- `eek_llm_tokens_total{kind}`: input, cached, output, reasoning
- `eek_llm_circuit_open` (0/1), `eek_llm_budget_remaining_tokens`
- game side: `eek_computer_player_decisions_total` gets an `engine` label

**Dashboard** "Computer players" row: decisions by engine and outcome, tokens per day
(`increase(eek_llm_tokens_total[1d])`), tokens per call, p95 latency by engine, fallback rate.
**Alerts:** circuit open > 15 min, tokens per call > 1,000, daily budget 80 % used.

**Comparing the bots:** share of rounds won by engine (the votes are blind), from the gameplay log.

## Privacy

Only card texts go to OpenAI: no names, chat, voice or IDs. Community cards ("Ti küldtétek") are
player-written text, so the privacy notice mentions that card texts are sent to an AI service when a
Codex computer player is in the game.

## Tests

- **No real calls in CI:** a fake `codex` executable that emits recorded `--json` event streams: ok, refusal,
  malformed answer, error, rate limit, slow (sleeps past the deadline). Tests cover the adapter, the
  validation, fallbacks, the circuit breaker, the budget and the token accounting.
- `bot.py`: engine selection per seat, deadline split, fallback to local then random, logging.
- `/choose` contract tests shared by both services' clients.
- **Manual smoke script** (costs tokens, never in CI): one submit, one pick-2, one judge against the real
  Codex, printing tokens; plus `--compare` to re-check the lean settings after a Codex upgrade.

## Rollout

1. **Decisions** (below).
2. `eek-llm` service with Codex adapter, fake-codex tests, metrics. Codex pinned in the image.
3. `bot.py` engines, `llm_call` table, lobby choice; **staging only**.
4. Dashboard row, alerts, daily budget. Production when it's quiet (the restart drops live rooms).
5. After a few weeks: win rate by engine; decide what stays.

## Decisions to make

- **Credential:** personal ChatGPT login vs an API key. OpenAI's Codex docs recommend an API key for
  programmatic use and warn against exposing Codex execution in public environments; the consumer terms
  forbid making an account available to others. A public game calling Codex on a personal login is a grey
  area. An API key is billed per token (with ~530 tokens per decision, cheap at this game's volume), and
  with it `ChatOpenAI` replaces the CLI entirely: no subprocess, ~256 tokens per call, faster.
- **Model and effort:** gpt-5.6-luna or gpt-6-luna at effort `none` (same tokens; pick by quality later).
- **Daily token budget**, and how many Codex seats per room (`max_bots`).
- **Lobby label** for the new computer player (Hungarian, short).
