# 0001 — Python + FastAPI in one process

**Decision.** One Python process serves the ops console API, the customer chat, the eval hooks and
the background poller/reminder loop. No queue, no second service.

**Why.** The brief is one agent on one desk's shipments. A single process keeps the whole turn —
classify, decide, write to the TMS, reply — inside one `await`, so the eval hook can promise that
"the write-back is awaited before the response returns" (the contract in section 7). Splitting the
worker out would turn that promise into an eventual one and add a broker to run.

**Rejected.** A web + worker split on Redis/Celery: more moving parts than the traffic needs, and the
write-before-response guarantee becomes something to test rather than something structural.
Serverless: a cold start reads as a broken agent (NFR-1), and the poller has to be warm anyway.

**Accepted cost.** Background work shares the event loop with request handling, and the per-AWB lock
that prevents double-booking is in-process only — a second worker would need a database lock or a
conditional write on the TMS side. Both are named in the README limitations.
