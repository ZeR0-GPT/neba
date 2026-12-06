# Instructions for AI coding assistants
This project integrates TBC Bank APIs. Use TBC's official Agent Skills, vendored unchanged from
https://github.com/TBCBank/ai (commit 81dde9c, MIT, see third_party/TBCBank-ai-LICENSE):
.agents/skills/ (also in .claude/skills/): tbc-api, tbc-exchange-rates, tbc-online-installment, tbc-business-integration-services.
Card checkout (TPay) has no skill: read https://developers.tbcbank.ge/llms.txt and the checkout pages as Markdown.

Rules (from TBC's tbc-data-safety rule):
- Never write literal keys, secrets, tokens or merchant keys into source, tests, docs or committed config.
- Call TBC only from the server. Never log tokens, secrets or full bodies.
- Don't copy sample credentials from the docs into the codebase.
- Test environment only: this project must never call TBC production hosts.
