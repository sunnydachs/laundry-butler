# Laundry Butler

A two-source laundry-drying index agent, traced end-to-end with [Sentry Agent Tracing](https://docs.sentry.io/platforms/python/agent-tracing/).

It fetches weather from two free, keyless APIs (Open-Meteo, MET Norway), normalizes
them into one schema (they disagree on units, timezone and vocabulary by default),
computes a deterministic laundry score, asks an LLM for a one-line morning message,
and **verifies its own forecasts** against Open-Meteo's own past-days model
data (not station observations - this may favor Open-Meteo) — judging which
source was closer, every cycle.

When Sentry shows tool failures, a bounded fixer reads the issues and adjusts
exactly two knobs in `knobs.toml` (retry backoff and retry count) —
never code — re-runs, and reverts the change if the rerun still fails.

## What's here

- `src/laundry_butler/` — the agent: `run` (one cycle), `verify` (forecast vs
  actual), `fix` (self-repair), `export` (public dashboard data)
- `docs/` — the static dashboard ([live](https://sunnydachs.github.io/laundry-butler/))
- `tests/` — all offline (network mocked)

## Sentry surfaces in use

- Agent Tracing: `invoke_agent` → `execute_tool` ×2 → `chat`, with token usage
- Conversations: daily runs grouped under one conversation id
- Crons: a monitor that notices if the daily run never happens
- Model Costs: computed automatically from model ids + token totals
- Logs: warnings land next to the errors they belong to

## Model

an open-weight model on a free-tier API for the one-line message — the
model id and endpoints come from `LAUNDRY_*` environment variables, so any
OpenAI-compatible chat API works. Everything else is deterministic Python.

## Attribution

- Weather data from [MET Norway](https://api.met.no/) (CC BY 4.0) and
  [Open-Meteo](https://open-meteo.com/) (CC BY 4.0, non-commercial).
- Sentry Agent Tracing by [Sentry](https://sentry.io/).

## License

MIT — see [LICENSE](LICENSE).
