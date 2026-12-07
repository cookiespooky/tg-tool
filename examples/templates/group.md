---
type: "chat-log"
created: {{at|date:%Y-%m-%d %H:%M|json}}
source: "telegram-bot"
chat: {{chat|json}}
messages: {{count}}
daily: "[[{{at|date:%Y-%m-%d}}]]"
---
# {{chat}}

{{#lines}}
{{.}}
{{/lines}}

## Metadata

```json
{{metadata}}
```
