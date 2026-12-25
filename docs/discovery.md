# Discovery note — Dellivery NDR rescue

**To:** Ritu Malhotra, Head of Last-Mile Operations, Dellivery
**From:** Forward deployed engineer (5-day placement)
**Re:** NDR rescue pilot — what the data says, what we are building, what we are not

We read the 2,000 NDR events and the 300 sample conversations before proposing
anything. This is what they told us.

## 1. What the data says

| Failure reason | Share | What the courier wrote |
|---|---|---|
| Customer not reachable | 37.9% | phone switched off, no answer at door |
| Address issue | 23.1% | pincode mismatch, no house number, no landmark |
| Future delivery requested | 13.5% | customer asked to come later |
| Customer refused | 13.3% | refused at door, says not ordered |
| COD not ready | 12.3% | customer did not have cash |

Three findings change the design:

**Phone-first contact is the bottleneck, not the reason.** 87% of NDRs are not a
refusal. The customer is usually willing — they were not at the door when the
courier turned up.

**"Address issue" is a data-capture failure, not a customer failure.** The TMS
stores `line1, city, pincode` and nothing else. The courier needs a house
number and a landmark and the system has no field to put them in. A third of
address failures are a bad pincode alone.

**One in three shipments declares no language.** 613 of 2,000 have
`preferred_language: null`, so we cannot pre-pick the language. The agent has
to detect it from the customer's own message. In the samples, 88 of 300
conversations are Hinglish in Roman script and 49 are Tamil script — a
single-language bot misses two thirds of this.

## 2. Who this serves

| User | Today | With the agent |
|---|---|---|
| Customer | Missed the courier, no way to fix it | One chat, their language, within 30 minutes |
| NDR desk agent (40 people) | Manual calls from a spreadsheet, 35% reach rate | Takes only what the agent escalates; can take over anything |
| Ritu (ops head) | No visibility | Rescued %, time to resolve, ₹ per rescued shipment |

## 3. How it works today

The courier attempts delivery, marks an NDR, and the desk picks the row from a
spreadsheet and phones. 35% are reached, often after the courier has already
flagged the parcel for return — so even a "yes" cannot become a re-attempt.
Each RTO costs the brand ₹150–200 in two-way freight, and brands are leaving
over it.

## 4. What we are building

Five outcomes, each written back to the TMS so the courier app shows it on the
next run:

| Outcome | Triggered when |
|---|---|
| Re-attempt scheduled | customer names a day and a slot |
| Address corrected | customer gives house number, landmark and a pincode we serve |
| COD → prepaid | customer cannot pay cash and wants to pay online |
| RTO confirmed | customer refuses, or insists they never ordered |
| Opt-out | customer says STOP |

Three endings that write nothing to the TMS: close politely on abuse, steer an
off-topic message back to the parcel, and decline a discount request without
ending the conversation.

Two rules we are not bending: **no double-booked re-attempts** — writes carry a
deterministic idempotency key and we read the shipment back before any retry —
and **no customer phone number or address is ever sent to an AI model**.

## 5. Not in scope

- Voice calls on the mandatory path
- Refunds, returns, exchanges, or order changes beyond one address correction
- Any promise of a discount, refund, or free delivery
- Courier-side app or WMS changes

## 6. What success looks like

| Metric | Today | Target, 4 weeks |
|---|---|---|
| RTO rate, pilot brands | 31% | below 24% |
| Re-attempt success | — | above 70% |
| Median time to resolve | — | under 2 hours |
| Customers reached | 35% | 100%, within 30 minutes |
| ₹ per rescued shipment | manual desk | under ₹10 |

## 7. Risks

| Risk | Mitigation |
|---|---|
| TMS loses the response to a write that succeeded, agent retries, courier gets the shipment twice | Deterministic idempotency key per intent, read-back before retry, fault-injection test |
| A wrong reschedule reaches a courier | Never overwrite an existing `next_attempt`; surface the conflict to the desk |
| A customer who said STOP gets messaged again | Opt-out is sticky: endpoint called, no reminder, conversation never reopened |
| A discount or refund promised under pressure | Prompt rule plus an outbound deny-list guard; 17 of 300 sample conversations push on this |
| Customer PII in a third-party AI log | One choke point for the model payload, one for logging, both tested |
| The same failure handled wrong in another language | Language detected per message, not per shipment |

## 8. What we would measure in week 1

Contact rate within 30 minutes, and the rate of write-backs the courier can
actually act on. Not the RTO rate — it lags a full re-attempt window and
depends on the courier turning up, so a bad week one number says nothing.
