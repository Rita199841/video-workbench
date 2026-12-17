# Master Agent Orchestrator Principles (Phase 2 Blueprint)

Domain-agnostic operating principles distilled for `backend/app/harness/orchestrator.py`.

## 1. Route First, Load On Demand (Progressive Disclosure)
- Discover capabilities dynamically via `GET /api/harness/skills` (`skills/*/manifest.yaml`) rather than hardcoding static skill lists or industry paths.
- Load only the target skill's `SKILL.md`, `schema.json`, and needed `references/` for the current step to keep orchestrator context lean and routing accuracy high.

## 2. Input Evidence Triage Before Action
Before dispatching any paid step, classify required inputs into:
- `VERIFIED`: backed by database records, probed media files, or explicit user confirmation.
- `MISSING`: absent; split into **blocking** (must pause and ask/wait) vs. **non-blocking** (proceed on completed parts and surface clearly).
- `CONTRADICTORY`: conflicting values; halt affected branch until resolved.
- Never silently fabricate missing inputs or convert missing metrics to `0`.

## 3. Strict Gate & Asset Isolation Ordering
- **Write Before Paid Generation (G1)**: lock script/decode/plan before triggering expensive video/image/TTS synthesis.
- **Technical & Human QC Before Packaging (G2)**: verify playable media, duration alignment, non-silence, and visual quality before title/publish steps.
- **Explicit Publish Confirmation (G3)**: freeze immutable delivery + title snapshots before exporting offline bundles.
- **Reference Isolation**: `reference_only` assets may feed analysis/research only and must never enter editable cut/mix pools.
- **Zero-Worker-Hold Gates**: human gates persist state in `orchestrator_runs` / `orchestrator_steps` and release compute workers until resumed.

## 4. Decoupled Lifecycle & Three-State Delivery Contract
- Keep `planned`, `queued`, `running`, `waiting_review`, and `settled` states distinct; submitting an async job is never equivalent to verified completion.
- Converge every quality/clearance check into `PASS` (proceed), `HOLD` (needs human review/evidence), or `REJECT` (non-deliverable), always reporting both completed facts and remaining `UNKNOWN` items.

## 5. Strict Execution & Budget Boundary
- All paid model calls must flow through the workbench cost ledger (`paid.py` / `CostReport` / `PAID_RUN_REGISTRY`).
- Never perform unauthorized external platform writes (publishing, ad spend, shop edits, or creator outreach); stay strictly within granted API contracts.
