<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/logo-dark.png">
    <img src="docs/logo.png" alt="Practice Booklet" width="560">
  </picture>
</p>

# Practice Booklet: AI-generated certification practice questions on AWS

A small, serverless study app for the **AWS Certified Generative AI Developer – Professional (AIP-C01)** exam. One Bedrock model drafts exam-style questions from your study notes; a **second model from a different family solves each one blind** and only questions where both agree get saved. Built as a study project: almost every piece maps to an exam topic.

<p align="center"><img src="docs/demo.gif" alt="Answering three questions: pick, check, explanation" width="760"></p>

## Screenshots

| Question | Answer and explanation |
|---|---|
| ![A question with answer bubbles](docs/screenshots/question.png) | ![Wrong pick in red, key in green, per-option explanation](docs/screenshots/reveal.png) |
| **End of round** | **Generating new questions** |
| ![End-of-round card with score, retry missed and next round](docs/screenshots/end-of-round.png) | ![Generation log with kept questions and rewrites](docs/screenshots/generate.png) |

## Architecture

![Architecture](docs/architecture.png)

## What it does

- **Generate**: pick a topic, ask for 1–5 questions. A Step Functions workflow drafts each with the generator model, has the judge answer it *without seeing the key*, and retries with the judge's feedback (up to 3 attempts). A question is kept only if the judge's blind answer matches the key, there is exactly one defensible answer, and the score is ≥ 8/10.
- **Practise**: rounds of 10/20/all, unseen-first / unseen-only / missed-only, bubble-sheet UI, explanations after each answer.
- **Progress**: per user, stored server-side (keyed by the verified Cognito `sub`), resettable per topic or all.
- **Share**: copy any question as text or as a PNG card, before answering (clean question) or after (your pick, the key and the explanation); the card matches the current theme.
- **Light and dark**: follows the system setting, with a toggle in the header that remembers your choice.

## Design notes (and the exam topic behind each)

| Piece | Why |
|---|---|
| Generator and judge from different model families, judge sees no answer key | LLM-as-a-judge without self-preference bias; quality gate |
| Structured output (JSON schema) on both calls | Reliable parsing, no regex on model text |
| Prompts in **Bedrock Prompt Management**, called by version ARN | Versioned prompts; production never points at the DRAFT |
| Active prompt versions in **AppConfig** with a JSON Schema validator | Change prompts without redeploying; bad config rejected at deploy time |
| CloudWatch alarm on judge rejection rate attached to the AppConfig environment | Automatic rollback of a bad prompt version during the bake |
| Target answer letter rotates per question | Removes the LLM "always A" position bias |
| Cognito (admin-created users only) → HTTP API JWT authorizer → Lambda | Least-overhead auth; identity from the token, never the request |
| CloudFront + Origin Access Control → private S3 | No public bucket; HTTPS only |
| Throttling + max questions per request | Cost guard on a paid model |
| Dashboard: spend via metric math, tokens, latency, errors, judge metrics | Cost visibility per model, quality per prompt version |
| Optional model invocation logging + Logs Insights "who calls what" | Audit; note the logs contain full prompts and responses |

## Prerequisites

- AWS CLI v2 and bash (Linux, macOS, WSL or Git Bash on Windows).
- An AWS account and Region where both models are available **through the inference profiles you choose**. Defaults: `us.anthropic.claude-opus-5-5` (generator) and `us.openai.gpt-6.2-astra` (judge). Override with parameters, e.g. `global.` profiles are about 10% cheaper; geographic (`us.`, `eu.`) profiles keep traffic in that geography.
- Permission to create IAM roles (the stack uses `CAPABILITY_IAM`).

## Deploy

```bash
./scripts/deploy.sh
# or with a different judge / stack name:
STACK=my-booklet ./scripts/deploy.sh JudgeModelId=us.anthropic.claude-sonnet-5-5 JudgeFoundationModel=anthropic.claude-sonnet-5-5
```

The script creates an artifacts bucket, runs `aws cloudformation package` + `deploy`, uploads the topic notes from `data/`, writes `ui/config.js` from the stack outputs, uploads the UI and invalidates CloudFront. It prints the site URL.

```bash
./scripts/add-user.sh alice alice@example.com   # prints a random temporary password; share it privately
```

Optional: `ENABLE_INVOCATION_LOGGING=1 ./scripts/deploy.sh` turns on Bedrock model invocation logging (text only) to the stack's log group. This is an **account- and Region-wide** setting; the script leaves an existing configuration untouched.

## Add your own topics

Each topic is a text file in `data/topics/` with **one decision per line** (the workflow picks one line as the focus of each question and uses the rest as distractor ideas), plus an entry in `data/topics.json`:

```json
{"id": "my-topic", "title": "My topic", "group": "My notes"}
```

Re-run `./scripts/deploy.sh`. No code changes: the API reads `topics.json` from the source bucket.

## Change a prompt safely

1. Edit the prompt in **Bedrock Prompt Management** and create a new version.
2. Try it on one run without touching production: start an execution of the state machine with
   `{"topic": "guardrails", "count": 2, "generatorPrompt": "<new version ARN>"}`.
3. In **AppConfig** → the stack's application → `prompts`, create a new hosted configuration version with the new ARN and deploy it to `prod` with `AppConfig.AllAtOnce` (10-minute bake). If the judge-rejection alarm fires during the bake, AppConfig rolls back automatically.

To change the prompts that ship with the stack, edit `prompts/*.txt` and run `python tools/build_template.py`. The state machine is generated by `tools/build_asl.py`.

After UI changes, `python tools/make_screenshots.py` re-renders the README screenshots and GIF, and `python tools/make_logo.py` the logo (both need Pillow and Edge or Chrome; no AWS access).

## Cost

With the default models, one saved question costs roughly **$0.05–0.06** (generator about 2k tokens, judge about 0.7k; more when retries happen). Everything else is pay-per-use and close to free at study-group scale; CloudFront, Cognito, DynamoDB on-demand and Lambda all have free tiers. Three custom metrics (about $0.30 each per month) and one alarm.

## Clean up

```bash
./scripts/destroy.sh
```

Empties both buckets, deletes the stack and the artifacts bucket, and turns invocation logging off if it points at this stack.

## Security notes

- Model output is rendered with `textContent` only, and the page ships a strict Content Security Policy.
- Only admin-created users can sign in; there is no self sign-up.
- Every role has an inline, resource-scoped policy (two actions that do not support resource-level permissions are noted in the template).
- Questions and progress are readable only through the authenticated API. If you load third-party question banks into the table, keep the site behind sign-in.

## Repository layout

```
template.yaml            CloudFormation (generated by tools/build_template.py)
statemachine/            Step Functions definition (generated by tools/build_asl.py)
src/api/app.py           Lambda behind the HTTP API
prompts/                 generator and judge prompt text
data/                    sample topics (AIP-C01 cheat-sheet notes) + topics.json
ui/                      static single-page app (no build step, no dependencies)
scripts/                 deploy, add-user, destroy
docs/architecture.png    the diagram above (AWS Architecture Icons)
docs/screenshots, demo.gif  README media, rendered from the real UI with mock data
docs/demo/               mock API + scene driver used by tools/make_screenshots.py
```

Questions are AI-generated: verify anything surprising against the AWS documentation.

## Credits

Built by Yassir Douslimi with [Claude Code](https://claude.com/claude-code) as a pair-programming partner (design, code, tests and the README media). Architecture diagram uses the official [AWS Architecture Icons](https://aws.amazon.com/architecture/icons/).
