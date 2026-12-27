# 0003 — polling, not webhooks

**Decision.** A background poller walks `GET /v1/ndr?status=open` page by page (50 per page) and
ingests each event once.

**Why.** Karan, the TMS engineer, said it plainly in the kickoff: the webhook exists but drops events,
so poll anyway. Polling also makes the rate limit predictable — the limiter (30 requests per minute
per key, shared across every code path for that key) is the only thing pacing the feed.

**Rejected.** Webhook-first with polling as a fallback: two ingestion paths to keep in step, and the
one that is guaranteed to miss events becomes the one that notices a missed event.

**Accepted cost.** The first sight of an NDR can be up to one poll interval later. With a 30/minute
budget the interval is small enough that "reach every customer within 30 minutes" is not at risk.
