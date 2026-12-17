# Track B Pre-Evaluation: Trend & Demand Validation Gate

Domain-agnostic pre-flight checklist applied by the Master Agent before committing paid video-analysis, storyboard, or rendering budget to a Track B candidate (whether ingested from `viral_pool` or `manual_url`).

## 1. Four Validation Dimensions
1. **Breadth vs. One-Off Spike**: Separate a single outlier video (or repetitive re-upload compilations) from sustained multi-creator adoption across a defined observation window.
2. **Curiosity Traffic vs. Buying Intent**: High views driven by shock, humor, or debate without product-click or order evidence should be tagged **`HOOK_INSPIRATION_ONLY`** (borrow pacing/framing structure only), not **`GO_SCALE`** for heavy replication spend.
3. **No Linear Extrapolation**: Never multiply a 1–3 day peak by 10–30x to project monthly demand. Account for trend decay speed vs. production/fulfillment lead time.
4. **Small-Batch Proof First**: Run a minimal, low-cost test batch to confirm real click/retention lift before scaling variations.

## 2. Standardized Evidence Card Fields
Every pre-evaluation output should distinguish `FACT`, `ESTIMATE`, `ASSUMPTION`, and `UNKNOWN`:
- `source_id` / `source_type` (`viral_pool` | `manual_url`)
- `observation_window` (explicit dates + market/locale)
- `creator_breadth` (independent creators observed, excluding reposts)
- `commerce_signal` (`verified` | `weak` | `none` | `unknown`)
- `recommendation`:
  - `GO_PILOT`: clear repeatable signal; proceed to small-batch Track B replication.
  - `HOOK_INSPIRATION_ONLY`: strong attention mechanics, weak/unverified buying intent; borrow hook structure only.
  - `HOLD_NEED_DATA`: key facts missing; list exact missing inputs without blocking other candidates.
  - `SKIP`: stale trend, pure novelty clickbait, or mismatched target offering.
