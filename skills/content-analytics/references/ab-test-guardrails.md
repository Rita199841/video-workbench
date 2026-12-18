# Short-Video A/B Test & Experiment Guardrails

Domain-agnostic experiment design and post-analysis anti-misattribution rules for both `script-storyboard` batch variations and `content-analytics` reviews.

## 1. One-Variable Matrix Rule
- Change **only one primary variable per test batch** (e.g., vary only the opening 3-second hook angle while keeping demonstration, pacing, proof, and CTA fixed).
- Multi-variable "random rewrites" produce unattributable results: if one clip wins, neither the operator nor the Master Agent knows why.

## 2. Five-Part Honest Demonstration Spine
When designing controllable script variants:
1. **Task Hook**: concrete user situation (primary test variable by default).
2. **Setup**: real prerequisites/accessories (fixed by default).
3. **Action**: reproducible usage steps (test separately only if needed).
4. **Observable Result**: genuine outcome plus realistic boundaries (fixed by default).
5. **Action Cue**: accurate pointer to the matching offering without fake scarcity.

### Integrity Redlines
- Never claim "instant result" when editing compressed a multi-minute wait; state time compression honestly.
- Never substitute AI-generated visuals for real product efficacy demonstrations.

## 3. Anti-Misattribution Guardrails (Review Gate)
Before declaring a winning script or template, block these 3 common traps:
1. **Entertainment vs. Purchase Intent**: a funny/shock hook that spikes views but gets near-zero product clicks is **not** a winning commerce script.
2. **Duration Confounding**: shrinking a 60s video to 15s naturally lifts completion rate; never compare completion rates across mismatched video lengths without noting duration bias.
3. **Non-Content Confounders & Small Samples**: if price, stock, offer bundle, posting window, or linked item changed concurrently—or if sample size is tiny with no controlled split—downgrade the finding to `ASSUMPTION` (observational hypothesis), never a permanent winning template.
