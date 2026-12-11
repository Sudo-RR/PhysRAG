---
name: chunking-engineering
description: Use when changing what one indexed unit of PhysRAG is (a declaration, a structure with its members, a docstring section) or what text is embedded for it, including multiple representations per declaration.
---

# Chunking engineering

In Lean the natural unit is the **declaration**, not a window of characters. Fixed-size, recursive and semantic splitters, the usual prose defaults, cut statements in the middle and are the wrong tool here.

## Practice

- **Unit = declaration** (City's kernel constant) is a reasonable baseline, not a proven optimum: no other unit has been measured. Larger units are built as *parents* (a structure with its fields and lemmas, a namespace, a module) and retrieved through their children (LlamaIndex auto-merging). They're never embedded as one long text.
- **Several representations, embedded separately:** for example name words, signature, docstring. Each is one vector of the same row, scored apart and combined. The V2 test concatenated them into one text, which is not the same thing.
- **Respect the 512-token limit:** record how many texts reach it, and which part is cut.
- **Embedded text ≠ returned text:** see context-engineering.

## PhysRAG specifics

- **The V1 text** is kind and name, the name's words, the module, the docstring, and the statement up to 1,500 characters, read lexically.
- **City's records** give the exact name, the elaborated signature, the docstring, the module, the source range, and private and generated flags.
- **What to keep out:** private and generated declarations stay out of the candidates, but stay in the graph.
- **The V2 finding:** generated twins (`to_additive`) have near-identical text. Adding them lowered MRR@10 by 0.013. They are **mathematically distinct declarations** (additive against multiplicative), so never merge or alias them: keep each identity, and make the query's own wording ("sum" against "product") able to choose between them.

## Failure modes

- **Concatenation dilutes the name and docstring words** bge-small matches on: B −0.013, C −0.029.
- **Duplicates and twins** split the votes, and push the answer below a near-copy.
- **Documentation-free declarations** (most theorems) have only a name and a signature to match on.

## Checklist

- [ ] What is the unit, and how many rows does it add, remove or duplicate?
- [ ] Is each representation embedded on its own, with its share of truncation recorded?
- [ ] Do twins keep their own identities, with nothing merged?
- [ ] Is it measured first with a bounded pool test (`experiments/context-engine/representation_c.py`), before any full re-embed (about 6 hours on the maintainer's laptop)?
