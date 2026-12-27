# 0005 — one OpenAI-compatible adapter

**Decision.** One `LLMClient` (`app/llm.py`) speaks `POST {base_url}/chat/completions` with JSON mode.
Provider, model and any provider-specific request fields come from env — `LLM_BASE_URL`,
`LLM_API_KEY`, `LLM_MODEL`, `LLM_EXTRA_BODY`.

**Why.** OpenAI, DeepSeek, Groq, Together, OpenRouter, Ollama and Gemini (via
`/v1beta/openai/`) all speak the same wire protocol, so a provider swap is an env change and the
tests reuse one fake transport. Cost comes from the public models.dev catalogue converted at the live
Frankfurter USD/INR rate, falling back to built-in rates when either lookup fails.

**Rejected.** A provider SDK per vendor: five adapters, five sets of types, and a hard dependency on
the one that is cheapest this week. Prompt-based cost claims: FR-5.6 says show the number.

**Accepted cost.** We only get what the compatible surface offers — Gemini's thinking settings and
DeepSeek's reasoning need `LLM_EXTRA_BODY` rather than a first-class option (the deployed config
turns thinking off: it bills as output tokens).
