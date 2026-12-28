# Try PAI on your Windows PC

**Tell it what you need and it finishes the job:** receipts into an Excel table, a messy folder in order, a pile of mail into a list with drafted answers. Your memory stays on your computer. Public beta 0.20.1, free, no admin rights.

**What you need:** a Windows 10 or 11 PC, and one AI account to do the thinking. One is enough:
- **ChatGPT Plus or higher.** PAI works through Codex, and OpenAI lists that program for Plus and up. On Free or Go it may not work.
- **A Grok account.** PAI works through Grok Build; xAI decides how much each plan gets.
- **A Claude API key.** This one costs money for each task. A Claude Pro or Max plan does not work here.

**The short way:** open the Start menu, type `PowerShell`, press Enter, paste this line and press Enter. Windows then has no downloaded file to stop.
```
irm https://raw.githubusercontent.com/tantanpq/PAI/main/get.ps1 | iex
```
It takes the newest zip from our Releases page, checks that it arrived unchanged and starts the install ([read it first](get.ps1)). Then go on with the two questions in step 2.

**Or by hand, three steps:**
1. Download `PAI-0.20.1.zip` from [Releases](https://github.com/tantanpq/PAI/releases). Right-click it, choose **Extract all**, and open the `PAI` folder.
2. Double-click **Install PAI** and answer two questions: who does the thinking, and how far PAI may act.
3. TOM, the chat page, opens in your browser. Say what you need, or tap an example.

[Windows warns about the file?](beta/README.md#if-windows-stops-the-file) · [What it does](beta/README.md) · [Full guide](beta/packages/installer/README.en.md) · [Tiếng Việt](beta/packages/installer/README.vi.md) · [Tell us what breaks](https://github.com/tantanpq/pai/issues/new/choose)

The rest of this page is about the source packages in this repository, for people who build software.

---

> **STATUS - 2026-10-30: This repository is the maintained public face of PAI's Open Foundation, refreshed on 2026-10-30.**
> This repository publishes four bounded executable source packages. Public capability claims are limited to the code, tests and synthetic benchmarks included here. Private runtime descriptions and related-site links are not audited results from this repository.

---
# PAI

## Personal Assistant Intelligence

**PAI is a user-owned intelligence project for continuity, useful autonomy, reusable capability, and verifiable outcomes.**

The long-term goal is not another chatbot that starts over every time a conversation changes. PAI is being built toward an assistant that can preserve a user's trajectory, understand current reality, continue meaningful work across time, learn from evidence, and act within explicit authority while keeping important decisions with the user.

> Help people spend less effort remembering, reconstructing, coordinating and rechecking work, and gain more time, capability, useful assets and autonomy.

This repository is the **public Open Foundation** of PAI. It is intentionally smaller than the complete private PAI system.

- [`VISION.md`](VISION.md) — why PAI exists, its principles and long-term product direction.
- [`FOUNDER.md`](FOUNDER.md) — founder perspective and project intent.
- [`PORTFOLIO.md`](PORTFOLIO.md) — what is public and usable now.
- [`ROADMAP.md`](ROADMAP.md) — release-oriented public milestones and evidence gates.

## What PAI is

PAI stands for **Personal Assistant Intelligence**.

A mature PAI should be able to preserve continuity across conversations, tools, devices and changing model providers; keep a grounded picture of goals and decisions; resume long-running objectives; verify results against evidence; learn from qualified outcomes; reuse capabilities; and know when to **act, ask, wait or surface** based on authority and uncertainty.

PAI is not intended to be one permanent model. Models, tools and executors are replaceable components. The durable value is the continuity, evidence, learning, capability and authority structure around them.

## Canonical vocabulary

The public documentation uses the following architecture vocabulary. The root identity is **ONE PAI = MIND + BODY**: one personal intelligence (the Mind) acting through replaceable execution surfaces (the Body). Documentation terms include **PAI Personal**, **One PAI**, **Mind**, **Body**, **Chief** (the coordinating role inside the Mind), **Host**, **Farm**, **Program**, **Campaign**, **Work Seed**, **Result Event** and **Operator Intent**. **Farm** means a multi-host capacity topology for the one Body - never another scheduler, graph or authority.

## Public evidence boundary

The executable surfaces are Context Kit, Context Economy, W_Flow Core and the synthetic SimLab Core pilot. Their code, tests, benchmarks and public-boundary checks are included in this repository.

Private mission cycles, internal evaluators, signed outcome systems, control-plane operations and learning systems are outside this checkout. Their implementation, operational evidence and independent verification are not established by the public suite.

## Why PAI exists

Modern AI can generate impressive work, but the surrounding user experience is still fragmented:

- useful context disappears between chats and tools;
- users repeatedly restate goals and reconstruct old decisions;
- long-running work becomes tied to one session or provider;
- generated output is often confused with a verified result;
- automation can become hard to resume, replay or trust;
- greater autonomy can arrive without equally clear ownership and effect boundaries.

PAI is exploring a different path: **user-owned continuity + evidence-backed work + bounded autonomy**.

## Product map

| Horizon | Surface | Purpose | Current public state |
| --- | --- | --- | --- |
| **Available now** | Context Kit | bounded context capsules, metadata-first exact-JIT retrieval and protected continuity carriers | **0.2.0 RELEASE CANDIDATE / 0.1.0 TAGGED** |
| **Available now** | Context Economy | source-excerpt budgets, compact health views, tool-result envelopes, capability projections and repository-map selection | **0.1.0 SOURCE PACKAGE** |
| **Available now** | W_Flow Core | provider-neutral replayable work-loop and state semantics | **0.1.0 PUBLIC_FOUNDATION** |
| **Available now** | SimLab Core | deterministic synthetic verification and minimized counterexamples | **0.1.0 PUBLIC PILOT / PILOT_ONLY** (bounded synthetic public extract) |
| **Public beta** | PAI Personal | user-owned continuity and productive assistance across long-running work | **[beta 0.20.1 for Windows](beta/README.md)**, not yet a supported product |
| **Building toward** | Zline Assurance | evidence-backed verification for AI-assisted engineering and operations (the public assurance line) | **direction only; no service readiness or internal-case result established here** |
| **Longer horizon** | PAI Work / Group, domain intelligence, business capabilities, richer local execution | extend continuity and useful capability into shared and specialized work | **future / dependency-gated** |

Roadmap presence is not a readiness claim. Future directions remain bounded by evidence, safety, authority and product value.

## Problems this repository is trying to solve

| Problem | Public PAI response | Boundary |
| --- | --- | --- |
| AI work loses context between chats, tools and providers | deterministic source resolution, bounded context packaging and source-aware resume patterns | public patterns do not include private Personal memory, proprietary retrieval/ranking or hosted-chat capture claims |
| Long-running AI work becomes fragile, non-replayable or dependent on one provider | provider-neutral W_Flow contracts, resumable state, replay/idempotency and explicit local-blocker/authority semantics | W_Flow is not PAI's private Program/Claim/Farm control plane |
| Green tests are mistaken for proof that the right thing shipped | evidence-first assurance, PASS/LIVE/DONE separation, release-scope integrity and reachable-path policy checks | no certification, warranty, formal proof or zero-defect claim |
| AI-generated tests miss failure modes or produce unreproducible failures | deterministic SimLab scenarios, explicit PASS/FAIL/UNKNOWN, known-bad mutants and minimized reproducible counterexamples | public SimLab is synthetic-only; real OS/service/provider claims still require real canary evidence |
| Public releases drift beyond their authorized scope | provenance, release contracts, bounded publication classes and independent integrity checks | private/core/customer/security-sensitive material remains excluded |
| Teams want reusable AI engineering patterns without surrendering their private implementation | small Skills, workflows, Packs and package surfaces with explicit licenses and protected boundaries | the public foundation is not a source dump of `pai-core-private` |

## Public capability families

PAI is currently converging around three public capability families:

- **Context & Continuity** — deterministic, bounded context packaging and source-aware resume patterns.
- **W_Flow** — reusable, resumable work-loop specifications and verification-friendly workflows.
- **Assurance & SimLab** — evidence-first verification patterns, deterministic synthetic test surfaces, minimized counterexamples, and reproducible failure analysis.

The public repository also hosts reusable **Skills, Tools, Packs, Labs, examples, and documentation** when they pass the public release boundary.

## Start here

- [`VISION.md`](VISION.md) — understand the project thesis before the internals.
- [`capabilities/context/README.md`](capabilities/context/README.md) — Context Kit 0.2.0 candidate, deterministic capsules, Retrieval Economy and Continuity Carrier.
- [`capabilities/context-economy/README.md`](capabilities/context-economy/README.md) - Context Economy 0.1.0 and its synthetic checks.
- [`capabilities/wflow/README.md`](capabilities/wflow/README.md) — W_Flow Core 0.1.0, provider-neutral replayable work-loop semantics.
- [`capabilities/simlab/README.md`](capabilities/simlab/README.md) — SimLab Core 0.1.0 public pilot for deterministic synthetic verification.
- [`docs/QUICKSTART.md`](docs/QUICKSTART.md) — use the current Open Foundation in a few bounded steps.
- [`PORTFOLIO.md`](PORTFOLIO.md) — current public capability and portfolio map.
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — how public PAI relates to the protected private core.
- [`docs/PUBLIC_RELEASE_POLICY.md`](docs/PUBLIC_RELEASE_POLICY.md) — what is allowed to become public and how releases are qualified.
- [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md) — current verification baselines and benchmark gates.
- [`LICENSE.md`](LICENSE.md) — Apache-2.0 software scope, CC-BY-4.0 public-content scope, trademark and protected-core boundaries.
- [`workflows/community-assurance-baseline.md`](workflows/community-assurance-baseline.md) — a reusable evidence-first assurance workflow.
- [`runbooks/source-only-resume.md`](runbooks/source-only-resume.md) — resume durable work without treating chat memory as authority.
- [`skills/deterministic-source-resolution.md`](skills/deterministic-source-resolution.md) — resolve durable sources without promoting stale hints into truth.
- [`skills/reachable-path-policy-integrity.md`](skills/reachable-path-policy-integrity.md) — verify that every route to a protected effect enforces the same invariant.
- [`skills/release-scope-integrity.md`](skills/release-scope-integrity.md) — verify that a release contains only the change it was supposed to contain.

## Public repository layout

```text
PAI/
  foundation/      public contracts, standards and conformance guidance
  capabilities/    four source packages across Context, W_Flow and SimLab
  catalog/         public asset catalog and migration records
  skills/          reusable bounded skill recipes
  patterns/        reusable engineering patterns and checklists
  workflows/       generic operational workflows
  runbooks/        bounded operational guides
  case-studies/    curated engineering narratives (external source evidence)
  demos/           bounded evidence demos
  examples/        independently usable examples
  packs/           versioned distributions and examples
  docs/            architecture, release and trust documentation
```

## Open Foundation, not a source dump

Public PAI is curated. A useful internal result does **not** automatically become public code.

Public candidates must be useful on their own, bounded by evidence, sanitized, rights-cleared, versionable, testable, and safe to separate from the protected implementation.

Protected material stays private, including deep Mind/Chief internals, proprietary continuity/routing intelligence, private evaluation and failure corpora, sensitive authority/execution machinery, customer/private evidence, credentials, trust roots, and private/sovereign execution details.

## Evidence-first release discipline

PAI keeps these states distinct:

`planned → materialized → running → PASS/FAIL → released/live → terminal outcome`

A passing test is not automatically a production claim. A public claim must remain narrower than or equal to the evidence behind it.

## Licensing

The public licensing strategy is:

- **Apache-2.0** for original PAI software intentionally published as reusable software;
- **CC BY 4.0** for original public non-code material such as documentation, Skills, workflows/W_Flows, patterns and synthetic educational content;
- **trademarks reserved**;
- third-party/migrated assets keep their exact upstream terms.

See [`LICENSE.md`](LICENSE.md) for scope and exclusions. A future change to this licensing strategy remains a founder/legal gate.

## Reliability evidence archive

Earlier public reliability work remains available at [`tantanpq/pai-reliability-evidence`](https://github.com/tantanpq/pai-reliability-evidence).

That repository is treated as a linked evidence/provenance archive while reusable material is progressively curated into this repository. Existing evidence and failure history are preserved rather than silently rewritten.

## Related public repositories

- [`tantanpq/pai-cp-free`](https://github.com/tantanpq/pai-cp-free) - the free public subset of the control-plane family.
- [`tantanpq/leona-scoring-standards`](https://github.com/tantanpq/leona-scoring-standards) - published scoring standards.
- [`tantanpq/business-idea-scorer`](https://github.com/tantanpq/business-idea-scorer) - the public business-idea scoring specification (V3).
- [`tantanpq/pai-reliability-evidence`](https://github.com/tantanpq/pai-reliability-evidence) - the reliability evidence archive (also linked above).

## Current maturity

This repository contains four executable source packages: Context Kit, Context Economy, W_Flow Core and the SimLab Core synthetic pilot. The public tests establish bounded behavior of those packages; they do not verify private operations or supported-product readiness.

**Context Kit 0.1.0** remains the tagged public executable Open Foundation release. The compatible **0.2.0 release candidate** keeps its source-locked compiler API and adds metadata-first exact-JIT retrieval, exact archive/hash recovery, stable-ID lifecycle convergence, protected continuity carriers, and a two-axis economy/continuity benchmark. The distribution is the source package in this repository; no npm-registry publication is claimed.

**W_Flow Core 0.1.0** is the second public executable package. Five recovered core artifacts are source-hash pinned; exact PR and public-main revisions passed the original 8/8 core suite, a 1,000-iteration deterministic replay benchmark, independent public-boundary QA, wheel build and clean virtualenv installation/use. W_Flow declares work-loop semantics only: it is not an executor, scheduler, Claim service or authority system. No PyPI publication is claimed.

**SimLab Core 0.1.0** is a `PUBLIC PILOT / PILOT_ONLY` executable surface. Exact PR and public-main revisions passed 6/6 public tests, a 1,000-replay deterministic benchmark with one digest, known-good `PASS`, known-bad mutant `FAIL`, missing-evidence `UNKNOWN`, counterexample minimization from 3 events to 2, independent public-boundary QA, `npm pack`, protected-R7 exclusion checks, and clean-consumer use. The public package is synthetic-only and intentionally does not contain protected R7 evaluator/property intelligence. No npm-registry publication is claimed, and no general production-platform maturity is claimed.

## Claim boundary

PAI is not a certification authority, security warranty, uptime guarantee, or claim of zero defects.

Its public engineering goal is more concrete: **make useful AI work resumable, reusable, and easier to verify against actual evidence while keeping the user in control.**
