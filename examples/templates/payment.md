---
type: "payment"
created: {{at|date:%Y-%m-%d %H:%M|json}}
{{?event}}
event: {{event|json}}
{{/event}}
{{?product}}
product: {{product|json}}
{{/product}}
{{?amount}}
amount: {{amount|json}}
{{/amount}}
{{?buyer}}
buyer: {{buyer|json}}
{{/buyer}}
{{?contract}}
contract: {{contract|json}}
{{/contract}}
daily: "[[{{at|date:%Y-%m-%d}}]]"
---
# {{title}}: {{?product}}{{product}}{{/product}}{{^product}}no product named{{/product}}

{{?amount}}
- **Amount:** {{amount}}
{{/amount}}
{{?buyer}}
- **Buyer:** {{buyer}}
{{/buyer}}
{{?status}}
- **Status:** {{status}}
{{/status}}
{{?reason}}
- **Reason:** {{reason}}
{{/reason}}

## Event

```json
{{event_json}}
```
