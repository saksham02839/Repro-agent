# Human-only tasks

These need something this build environment does not have (an API key,
Docker, GitHub access, the official Trap Pack). Each has the exact
command to run. **Do not mark these as verified here** — they are
pending until a human runs them.

## 1. Record real LLM cassettes

Add a model API key to `.env` (see `.env.example`), then record real
model responses once and commit them:

```
# in .env
LLM_MODE=record
ANTHROPIC_API_KEY=sk-...        # or OPENAI_API_KEY / OPENAI_BASE_URL
make record-cassettes
git add llm_cassettes/ && git commit -m "LLM cassettes: recorded real model responses"
```

After this, `LLM_MODE=replay make demo` runs the model-backed path
offline and reproducibly.

## 2. Verify the Docker sandbox backend

Run on a machine with Docker:

```
make verify-docker
SANDBOX_BACKEND=docker make demo
```

Report any differences honestly; do not fix silently.

## 3. Create the public GitHub repository

Create the repo, push this branch, and put the **real copyright holder**
in `LICENSE` (the shipped `LICENSE` is a template with a placeholder).

```
git remote add origin https://github.com/<owner>/<repo>.git
git push -u origin main
```

## 4. Optional: live mode against a throwaway GitHub repo

Create a throwaway test repo, create a **fine-scoped** token (read repo
+ Actions, write PR comments, push to `agent/*` only), set
`FORGE=github`, and run the demo:

```
# in .env
FORGE=github
GITHUB_TOKEN=...
LLM_MODE=live
make demo
```

## 5. Official Trap Pack

When the official Trap Pack is released, copy it into `traps/official/`,
run the suite, and commit the results:

```
cp -r <official-pack>/* traps/official/
make traps-official
git add traps/results/ && git commit -m "Official Trap Pack results"
```

## 6. Real-machine evaluation + soak

Run the evaluation and soak on the real machine and commit the
generated results:

```
make eval
make soak --n 20
git add eval/ && git commit -m "Evaluation + soak results (real machine)"
```

## 7. Demo video

Record a video of at most 3 minutes from a real `make demo` run,
following `docs/DEMO_SCRIPT.md`.
