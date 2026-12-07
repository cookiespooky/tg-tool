---
type: "tg-profile"
tg_id: {{tg_id|json}}
{{?name}}
name: {{name|json}}
{{/name}}
{{?username}}
username: {{username|json}}
{{/username}}
{{?bio}}
bio: {{bio|json}}
{{/bio}}
{{?personal_channel}}
personal_channel: {{personal_channel|json}}
{{/personal_channel}}
{{?birthdate}}
birthdate: {{birthdate|json}}
{{/birthdate}}
{{?person}}
person: {{person|json}}
{{/person}}
{{?seen_in}}
seen_in: {{seen_in|json}}
{{/seen_in}}
first_seen: {{?first_seen}}{{first_seen|json}}{{/first_seen}}{{^first_seen}}{{received|date:%Y-%m-%d|json}}{{/first_seen}}
updated: {{received|date:%Y-%m-%d %H:%M|json}}
{{?getchat}}
getchat: {{getchat|json}}
{{/getchat}}
---
# {{title}}

{{?bio}}{{bio}}{{/bio}}{{^bio}}No bio, or Telegram did not give it.{{/bio}}
