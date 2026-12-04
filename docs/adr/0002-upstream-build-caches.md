# ADR 0002: Prebuilt upstream build caches

- **Status:** Accepted
- **Date:** 2026-12-03
- **Deciders:** PhysRAG maintainers
- **Drafted by:** Claude (agent), for maintainer review
- **Specification:** §8.2, §8.4, §9.1, §10.6, §14

## Context

Extracting declarations needs compiled Lean modules (`.olean` files) for every module and dependency in an environment. PhysRAG can build them from source in its sandbox, or download the ones upstream projects publish, chiefly Mathlib's cache. [SPECIFICATION §9.1](../../SPECIFICATION.md#91-required-controls) requires this decision by ADR before Stage 2, and treats prebuilt outputs as executable inputs.

### What upstream provides

Facts as of 3 December 2026, from the sources linked:

- **Mathlib's cache** ([Cache/README.md](https://github.com/leanprover-community/mathlib4/blob/master/Cache/README.md), [Cache/SECURITY.md](https://github.com/leanprover-community/mathlib4/blob/master/Cache/SECURITY.md)):
  - **What it serves.** `lake exe cache get` downloads one `.ltar` archive per module from `cache.mathlib.org`. Each holds `.olean`, `.ilean`, `.trace`, `.c` and `.hash` files.
  - **How it is keyed.** The key is a hash of the module's inputs: its path and content, its imports' hashes, the lakefile, `lean-toolchain`, `lake-manifest.json` and the Lean compiler's commit. In SECURITY.md's words, the key "identifies inputs, not bytes".
  - **No integrity check.** SECURITY.md says the cache does not verify downloaded bytes, and lists validating artifact byte-identity as out of scope. No signature or provenance attestation is described.
  - **Who can write.** Uploads come from Mathlib CI jobs, with short-lived credentials per job. Pull request builds write to a separate container from `master`.
  - **It runs repository code.** `lake exe cache` is a Lean program built from the Mathlib repository.
- **Lake's own cache.** Lean 4.30.0 ([release notes](https://lean-lang.org/doc/reference/4.33.1/releases/v4.30.0/)) added a Lake artifact cache:
  - `lake build` can download artifacts from a remote cache service on demand (lean4#12634);
  - `lake cache get` downloads artifacts by default (lean4#12927).

  The notes mention no signing or attestation.
- **Loading is not safe.** The Lean reference ([Validating a Lean proof](https://lean-lang.org/doc/reference/4.35.0-rc1/ValidatingProofs/)) warns that importing libraries made by a malicious attacker, without protection, can compromise the system. It also says `lean4checker` reads `.olean` files without validating their format.

### What PhysRAG must meet

- **Mathlib `master` targets.** §8.4 applies to it: polling every 5 minutes, ordinary incremental publication within 60 minutes at p95, and a backlog alert after 2 hours. On 3 December 2026 the maintainers kept these targets rather than making `master` discovery-only.
- **Larger changes.** Toolchain bumps and changes with more than 200 impacted modules have a 24-hour budget (§8.4).
- **Reference host.** 8 vCPU and 32 GB RAM (§10.6, proposed).
- **More than one Mathlib to build.** The resolver's live run on 3 December 2026 (pull request 3) found three Mathlib commits, each needing its own build:

  | Who needs it | Mathlib commit | Lean version |
  | --- | --- | --- |
  | Physlib's lock | `fc4f59e577fe` | v4.36.0 |
  | Tau Ceti's selected audited snapshot | `31ce06eaadf4` | v4.37.0-rc1 |
  | `master` | `7569ed00f9c1` | v4.37.0-rc2 |

**Not known yet:** how long a cold Mathlib build takes on the reference host, and how often a `master` change touches more than 200 modules. Nothing in this record assumes values for them. Stage 2 measures both (see Consequences).

### What a cache would and would not change

Building from source also runs upstream code. Mathlib's tactics and other meta-code execute during elaboration, which is why every build runs in the sandbox. So a cache does not add code execution as a new kind of risk. It adds two different ones:

1. **Unverifiable provenance.** A record would say "from Mathlib commit X", but its content would come from bytes that PhysRAG cannot tie to commit X. Upstream does not verify the bytes either. A compromised CI job, storage bucket or download path could plant declarations that look like reviewed Mathlib. The only check is rebuilding, which removes the reason to use the cache.
2. **Crafted binary files.** A malicious `.olean` can attack the loader directly, bypassing elaboration. The sandbox contains this, but it is a second route.

## Decision

**PhysRAG does not use prebuilt upstream build outputs in v1.** The maintainer accepted this decision on 4 December 2026, in pull request 4.

- **Build from source.** Every module of every environment is built from source in the isolated worker (§9.1), from the exact commits the resolver pinned.
- **Reuse only PhysRAG's own outputs.** These are stored in the artifact store and keyed by verified inputs (§8.2): toolchain, package closure, module path and source hash, the output hashes of its imports, and the builder image digest. Each is checksummed when written and verified before reuse.
- **No downloads during a build.** Workers have no network (§9.1). The worker also sets whatever Lake setting turns off on-demand downloads from a remote cache, so an attempt fails loudly. Stage 2 identifies that setting and tests that a build never reaches the network.
- **Never run cache scripts.** `lake exe cache` and `lake cache get` are never run, in a worker or anywhere else.

**When to revisit:** if Stage 2 measurements show the §8.4 targets cannot be met by building from source on the reference host. The maintainers then choose between:
- larger build hardware, with §10.6 updated;
- relaxed targets for Mathlib `master`;
- a new ADR that allows upstream caches under the conditions in option B below.

## Options considered

**A. Build from source; reuse only PhysRAG's own outputs (chosen).**
- Every record's provenance rests on PhysRAG's own builder.
- It costs build time and hardware, both of which Stage 2 measures.

**B. Use Mathlib's cache, or Lake's remote cache, under controls.** §9.1 permits this if:
- the cache is fetched in the controlled fetch step by PhysRAG's own client, not `lake exe cache`;
- each archive is matched to its input hash, toolchain and commit;
- archives are loaded only in the sandbox;
- what was trusted is recorded in the snapshot manifest;
- sampled revisions are rebuilt from source every week and compared.

It would make cold starts and toolchain bumps much faster. Not chosen, because:
- **No provenance to check.** Upstream offers nothing to verify beyond the input hash. The cache's own security notes put byte-identity out of scope.
- **Only after the fact.** Weekly sampled rebuilds detect a bad artifact after it has been served.
- **Build outputs may differ.** Byte-for-byte comparison may need reproducible builds that Lean does not guarantee. Stage 2 would have to show a workable comparison first.

**C. Hybrid: caches for the discovery view only, source builds for compatible environments.**
- Not chosen. Discovery records still carry signatures and types that agents read as fact, so the provenance problem moves rather than goes away.
- It also means two build paths to secure and test.

## Consequences

- **Stage 2 must measure, on the reference host or a documented equivalent**, before sizing production hardware:
  - cold build time for each of the three Mathlib commits above;
  - incremental build times over a sample of historical Mathlib `master` commits;
  - how often a `master` commit touches more than 200 modules.
- **The build cache is part of the deployment.** PhysRAG's own output cache needs a storage budget and garbage-collection rule, alongside the snapshot retention in §8.3.
- **The Lake setting is a requirement.** The setting that stops Lake's on-demand remote fetch must be found, enforced and covered by an isolation test in Stage 2.
- **Manifests show who built.** Snapshot manifests (§8.3) record that each environment was built from source by PhysRAG, with the builder image digest, so a consumer can tell which provenance applies.
- **Revisiting needs a new ADR.** If upstream later publishes signed or attested artifacts, a new ADR can revisit option B with that evidence.
