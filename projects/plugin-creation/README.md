# Plugin Creation

[^jUjU software](../../README.md) · [Project directory](../README.md) · **Public and private plugins**

I kept asking the same question when I went back through a practice session. Where did I set up an idea, and how many bars later did it pay off?

**[Rate Freestyle](../rate-freestyle/README.md)** puts that question, the scoring criteria and the comparison format in one Codex plugin. I can use it on one transcript or compare two performances side by side.

## Inside Rate Freestyle 1.0.1

I use a short passage with a setup and a later callback to check the plugin. The response should identify both timestamps, explain how the later line changes the first one and give a separate reason for each writing score. I check those timestamps against the recording before I use the passage in an edit.

| Component | What it does |
| --- | --- |
| [Manifest](https://github.com/yandleyick/candlestick-creator-toolkit/blob/main/plugins/rate-freestyle-plugin/.codex-plugin/plugin.json) | Gives Codex the plugin name, version and description. |
| [Skill](https://github.com/yandleyick/candlestick-creator-toolkit/blob/main/plugins/rate-freestyle-plugin/skills/rate-freestyle/SKILL.md) | Describes how to select excerpts, keep timestamps and explain each score. |
| [Rubric](https://github.com/yandleyick/candlestick-creator-toolkit/blob/main/plugins/rate-freestyle-plugin/skills/rate-freestyle/references/rubric.md) | Defines what counts as complexity, depth and development across bars. |

[Install Rate Freestyle](https://github.com/yandleyick/candlestick-creator-toolkit/blob/main/docs/RATE-FREESTYLE.md) · [Browse the source](https://github.com/yandleyick/candlestick-creator-toolkit/tree/main/plugins/rate-freestyle-plugin) · [See the grading process](../automatic-grading-agents/README.md)

## Minority Report

My private [Minority Report plugin](../minority-report/README.md) organizes claims and supporting records for nine simulated judges. Each judge follows a different set of rules. I can trace a vote back to the evidence, read the dissent and see what changes when one record drops out.
