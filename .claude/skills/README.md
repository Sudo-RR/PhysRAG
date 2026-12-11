# PhysRAG engineering skills

Project skills for agents working on PhysRAG's retrieval and context engine. Each `SKILL.md` is short, and detailed material sits in `references/`, loaded only when a task needs it. [AGENTS.md](../../AGENTS.md) and [SPECIFICATION.md](../../SPECIFICATION.md) still govern. A skill never overrides them.

| Skill | Use it when |
| --- | --- |
| [rag-architecture](rag-architecture/SKILL.md) | changing how the pipeline is put together, or choosing what to build next |
| [chunking-engineering](chunking-engineering/SKILL.md) | changing what one indexed unit is, or what text is embedded for it |
| [retrieval-engineering](retrieval-engineering/SKILL.md) | changing candidate generation, scoring, fusion, routing or re-ranking |
| [lean-knowledge-engineering](lean-knowledge-engineering/SKILL.md) | working with Lean declarations, names, signatures, modules or the City graph |
| [context-engineering](context-engineering/SKILL.md) | changing what is returned to an agent and how much of it |
| [experimental-methodology](experimental-methodology/SKILL.md) | measuring anything, or reporting a result |
| [agent-economics](agent-economics/SKILL.md) | estimating or measuring what an agent spends to find and use a declaration |

## Upstream material reviewed (11 December 2026)

Nothing below was installed, and no script, hook or plugin from them was run. No text was copied. Each skill here was written for PhysRAG, drawing on these sources' ideas where their licences allow and naming them where it does.

| Repository | Revision | Licence | Verdict |
| --- | --- | --- | --- |
| NVIDIA-AI-Blueprints/rag, `skills/` | `7406dc7dedd6` | Apache-2.0 | Operates NVIDIA's own GPU and NIM stack. Its evaluation references (accuracy against latency budgets) are the useful part. |
| borghei/Claude-Skills, `engineering/rag-architect` | `8af464db1719` | MIT + Commons Clause (not open source) | Generic advice on choosing a vector store, plus bundled Python scripts. Nothing adopted. |
| septapod/rag-expert | `9a3c94f70693` | MIT | Decision-first prose RAG guide: first decide whether RAG is needed at all, and name which stage failed before debugging. Ideas adopted in rag-architecture. |
| claude-dev-suite/claude-dev-suite, `skills/rag*` | `299af86d41e5` | MIT | Broad catalogue of LangChain and LlamaIndex recipes. Its tables of chunking and query-transform options were used as a checklist of options. |
| anthropics/skills | `c82f95bc9d46` | per skill | Its format, short `SKILL.md` files with detail in references, was followed. |
| leanprover/skills | `7d3da0282e7b` | Apache-2.0 | Lean and Mathlib workflow (proof, build, PRs), not retrieval. Consulted for Mathlib's conventions. |
| cameronfreer/lean4-skills | `3f913c66251b` | MIT | Its search scripts call LeanSearch (`leansearch.net`) and Loogle (`loogle.lean-lang.org`), outside services PhysRAG must not depend on. Loogle's type-pattern search is an idea worth testing locally. |

Reference implementations inspected for specific modules are listed in [rag-architecture/references/implementations.md](rag-architecture/references/implementations.md).
