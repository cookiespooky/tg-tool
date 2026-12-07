# The intake bot's notes: sample templates

Plain `tg-tool bot pull` writes notes by these templates when `tg-tool.yaml` names their folder:

```yaml
bot_notes: templates
bot_files: inbox/files
```

Change every heading, property and path to the owner's storage conventions. Without `bot_notes`, plain `pull` is
`pull --json`; no notes are created. The template language and every available field are documented in
`tg_tool/bot/notes.py`.
