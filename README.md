# Dellivery NDR Rescue

An AI agent that saves failed cash-on-delivery shipments. It reaches the
customer on a WhatsApp-style chat within minutes of the failed delivery
attempt, in their own language, fixes what is fixable, and writes the outcome
back into the TMS so the courier sees it on the next run.

About 18% of COD orders fail on the first attempt. A 40-person desk phones
customers from a spreadsheet and reaches about 35% of them, usually after the
courier has already flagged the parcel for return. Each return-to-origin costs
the brand ₹150–200 in two-way freight. 87% of these failures are not refusals —
the customer was simply not reachable at the moment the courier arrived.

## Known limitations

- **No authentication.** Every route — the ops console, its API and the eval
  hooks — is open to anyone who can reach the server. The console has no
  login, no roles and no per-tenant scoping; a conversation id is all it takes
  to read a transcript or take a thread over. Run the demo on a private
  network, and put an authenticating proxy in front of it before it holds real
  customer data.
- The customer chat page writes through the eval hook, so it only works while
  `EVAL_HOOKS_ENABLED=true`.
- An operator reply is recorded in the transcript; there is no outbound
  customer channel behind it.
