# Commercial Audio Clearance Checklist (Domain-Agnostic)

Distilled governance rules for short-video e-commerce and cross-platform audio reuse.

## 1. Layer-by-Layer Provenance
Always separate and record rights independently for:
- **Voiceover (`voiceover`)**: human recording (with creator release), licensed commercial TTS API (`licensed_commercial_tts`), or non-commercial draft preview (`preview_only_non_commercial`).
- **Music Bed (`music_bed`)**: procedurally synthesized original bed (`procedural_original`), platform Commercial Music Library (`cml_platform_only`), or paid third-party commercial license (`licensed_third_party`).
- **SFX (`sfx`)**: original/royalty-free commercial library only.

## 2. Hard Non-Clearance Rules
- "Trending sound", "downloadable", "speed/pitch modified", "low volume", or "account switch" **never** constitutes commercial authorization.
- Free/unofficial preview TTS (`edge-tts`) is strictly `preview_only_non_commercial` and must be swapped to commercial TTS or human voice before publishing.
- Missing proof = `unknown_hold` (blocked until verified).

## 3. Cross-Platform Reuse Rule
- A platform-specific CML track (`cml_platform_only`) does **not** carry over to other platforms or paid ads automatically.
- Always archive the music-free `voice_master.wav` alongside `mixed_master.wav` so cross-platform exports can re-mix cleanly with a `procedural_original` or separately licensed track.
