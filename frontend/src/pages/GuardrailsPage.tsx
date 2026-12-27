import Box from '@mui/material/Box'
import Typography from '@mui/material/Typography'

import { monoFont } from '../theme'

interface Rule {
  title: string
  gets: string
  where: string[]
  tags: string
}

const RULES: Rule[] = [
  {
    title: 'One re-attempt, never two',
    gets: 'A courier is never sent to the same parcel twice.',
    where: ['app/tms.py', 'idempotency_key', 'reattempt'],
    tags: 'FR-2.4 · FR-2.6',
  },
  {
    title: 'A lost reply cannot double-book',
    gets: 'If the transport system loses the answer to a write that succeeded, the shipment is read back before anything is retried.',
    where: ['app/tms.py', '_reconcile', '_write'],
    tags: 'FR-2.5',
  },
  {
    title: 'A different booking is never overwritten',
    gets: 'If the shipment already carries another re-attempt, the agent refuses and hands it to the ops desk.',
    where: ['app/tms.py', 'reattempt → conflict'],
    tags: 'FR-2.6 · REATTEMPT_CONFLICT',
  },
  {
    title: 'Nothing is written until the customer says yes',
    gets: 'The agent proposes an outcome, waits for confirmation, then writes.',
    where: ['app/agent.py', 'propose, consume, route_decision'],
    tags: 'FR-3.6',
  },
  {
    title: 'Confirmations are single-use and expire',
    gets: 'A confirmation cannot be replayed or held over; changing the proposal invalidates the previous token.',
    where: ['app/agent.py', 'Proposal, consume'],
    tags: 'FR-10.3 · 10 minute TTL',
  },
  {
    title: 'No customer data reaches the AI model',
    gets: 'Name, phone number, street address and pincode are never sent — the payload is built by allow-list, not by deleting fields.',
    where: ['app/safety.py', 'to_llm_context'],
    tags: 'FR-6.1',
  },
  {
    title: 'No customer data in any log line',
    gets: 'Phones and pincodes are redacted before a record is written.',
    where: ['app/safety.py', 'MaskingFilter'],
    tags: 'FR-6.2',
  },
  {
    title: 'No discount, no refund, no free delivery',
    gets: 'The agent may decline an offer request, but it can never make one. Every outbound message is checked before it is sent.',
    where: ['app/safety.py', 'promise_violation, guard_outbound'],
    tags: 'FR-6.3 · FR-6.7 · PROMISE_BLOCKED',
  },
  {
    title: 'STOP is final',
    gets: 'The customer is opted out at once, without a confirmation turn, and is never messaged again.',
    where: ['app/safety.py', 'is_stop → /opt-out'],
    tags: 'FR-6.4 · FR-6.5 · OPTED_OUT',
  },
  {
    title: 'Re-attempts stay inside the window',
    gets: 'Today to three days ahead, Indian time, never a Sunday. The nearest valid day is offered instead.',
    where: ['app/rules.py', 'check_reattempt_date, suggest_valid_date'],
    tags: 'D-2 · DATE_OUT_OF_WINDOW · DATE_IS_SUNDAY',
  },
  {
    title: 'A pincode is checked before an address is written',
    gets: 'A truncated or unserved pincode is rejected and re-asked, never padded. Serviceability, not just format, decides.',
    where: ['app/rules.py', 'check_address, check_pincode'],
    tags: 'FR-3.4 · D-3 · PINCODE_INVALID · PINCODE_UNSERVICEABLE',
  },
  {
    title: 'One reminder, then a human',
    gets: 'A silent customer gets exactly one nudge; after that the thread goes to the ops desk.',
    where: ['app/agent.py', 'reminder'],
    tags: 'FR-3.8',
  },
  {
    title: 'An operator can always take over',
    gets: 'Once the desk takes a conversation, the agent stops sending.',
    where: ['app/main.py', 'take_over, send_message'],
    tags: 'FR-5.4 · human_takeover',
  },
]

function Label({ children }: { children: string }) {
  return (
    <Typography
      sx={{ display: { xs: 'block', md: 'none' }, fontSize: 11, color: 'text.disabled', mb: 0.25 }}
    >
      {children}
    </Typography>
  )
}

export function GuardrailsPage() {
  return (
    <Box sx={{ maxWidth: 1080, mx: 'auto', px: { xs: 2, md: 3 }, py: 3 }}>
      <Typography sx={{ fontSize: 15, fontWeight: 600, letterSpacing: -0.2 }}>
        Guardrails — what stops a bad promise or a double booking
      </Typography>
      <Typography sx={{ mt: 1, fontSize: 12.5, color: 'text.secondary', maxWidth: '72ch' }}>
        Every rule below lives in server code, not in the model's instructions. The model reads the
        customer's message and drafts the wording; code decides what actually happens. Where a rule
        is enforced is named so it can be checked directly.
      </Typography>

      <Box sx={{ mt: 2.5, border: '1px solid', borderColor: 'divider', borderRadius: 2, bgcolor: 'background.paper' }}>
        <Box
          sx={{
            display: { xs: 'none', md: 'grid' },
            gridTemplateColumns: '1.05fr 1.6fr 1.25fr',
            gap: 2,
            px: 2,
            py: 1,
            borderBottom: '1px solid',
            borderColor: 'divider',
            bgcolor: '#fafafa',
          }}
        >
          {['Protection', 'What the customer gets', 'Where it is enforced'].map((heading) => (
            <Typography key={heading} sx={{ fontSize: 11.5, fontWeight: 500, color: 'text.secondary' }}>
              {heading}
            </Typography>
          ))}
        </Box>

        {RULES.map((rule, index) => (
          <Box
            key={rule.title}
            sx={{
              display: 'grid',
              gridTemplateColumns: { xs: '1fr', md: '1.05fr 1.6fr 1.25fr' },
              gap: { xs: 0.75, md: 2 },
              px: 2,
              py: 1.5,
              borderBottom: index === RULES.length - 1 ? 'none' : '1px solid',
              borderColor: 'divider',
            }}
          >
            <Box>
              <Typography sx={{ fontSize: 13, fontWeight: 550 }}>{rule.title}</Typography>
            </Box>
            <Box>
              <Label>What the customer gets</Label>
              <Typography sx={{ fontSize: 12.5, color: 'text.secondary' }}>{rule.gets}</Typography>
            </Box>
            <Box>
              <Label>Where it is enforced</Label>
              <Typography sx={{ fontSize: 12, color: 'text.primary' }}>
                {rule.where.map((part, partIndex) => (
                  <Box
                    key={part}
                    component="code"
                    sx={{
                      fontFamily: monoFont,
                      fontSize: 11.5,
                      color: partIndex === 0 ? 'text.primary' : 'text.secondary',
                      mr: 0.75,
                    }}
                  >
                    {part}
                  </Box>
                ))}
              </Typography>
              <Typography sx={{ fontSize: 11, color: 'text.disabled', mt: 0.25 }}>{rule.tags}</Typography>
            </Box>
          </Box>
        ))}
      </Box>

      <Typography sx={{ mt: 2, fontSize: 12, color: 'text.secondary', maxWidth: '78ch' }}>
        The rule ids above (FR-2.5, D-3, …) appear in the source comments and in the test names, so
        any of these can be traced with a single grep. Run <code>make test</code> to see the checks
        that hold them in place.
      </Typography>
    </Box>
  )
}
