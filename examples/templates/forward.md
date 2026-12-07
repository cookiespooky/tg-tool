---
type: "forwarded"
created: {{at|date:%Y-%m-%d %H:%M|json}}
source: "telegram-bot"
from: {{authors|json}}
{{?places}}
origin: {{places|json}}
{{/places}}
{{?written}}
written: {{written|date:%Y-%m-%d %H:%M|json}}
{{/written}}
messages: {{count}}
daily: "[[{{at|date:%Y-%m-%d}}]]"
---
# Forwarded: {{authors|join:, }}

{{?has_task}}
## Task

{{task}}
{{#task_files}}
{{.}}
{{/task_files}}

{{/has_task}}
## Messages

{{#lines}}
{{.}}
{{/lines}}

## Metadata

```json
{{metadata}}
```
