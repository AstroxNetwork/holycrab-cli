# Audio creation

All Seed Audio 1.5 modes reserve 30 billable seconds at submission. Show the live `frozenCredit` quote, not a fixed price. Final cost follows actual billable duration (combined output tracks for separation) and can differ from the reservation.
Use for narration, reference-guided audio, video dubbing, video translation and stem separation. Read execution.md first.

Preserve the approved wording, language, pronunciations and explicit voice/performance preferences. If the user asks you to write the script, keep factual claims grounded in their materials. Read long numbers and product names in a spoken form only when it preserves meaning. Estimate pacing against the available time; do not promise exact word-level alignment.

Discover the current audio capability and request schema. Respect modelFieldInRequest, supported formats, sample rates and reference rules. A reference voice is user-selected material, not permission to upload unrelated files or to claim a voice-cloning feature. Use the model's required reference labels. Pure text narration should not fabricate references.

Confirm uploads separately, show the actual generation estimate, create once, query and download. If sound is needed for a video, make it a workflow dependency. Probe the actual duration before composition; if narration exceeds the planned slot, stop for a revised script or an explicit trim rather than silently cutting speech.

For Seed Audio 1.5, use the same audio estimate and creation tools with `model: "seed-audio-1.5"` and one explicit `operation`. A request without a model uses Seed Audio 1.0. The installed model catalog defines the valid parameters.

- **`generate`**. For a narration, song, music or sound-effects brief, write the desired sound and the complete spoken or sung words when applicable. Use text alone, one reference image alone, or a reference video and up to six selected audio references. For example, use `@Audio1` to read a supplied coffee-ad line.
- **`video_dubbing`**. Bind the source video with `sourceVideoAssetId`. The prompt defines the line, timing and sound to add. Up to six audio references can guide voices.
- **`video_translation`**. For a video with Chinese or English original speech, bind the source video and set `dubbingConfig.targetLanguage` to the requested language, for example `zh`. Add source and target glossary terms when supplied. Omit the prompt and all voice adjustments.
- **`stem_separation`**. Bind one `sourceAudioAssetId` and describe the tracks to extract, for example “Separate the narration and background music into two tracks.” Omit voice adjustments. Read the resulting `audioTracks`, then download each requested index to its own file.

Seed Audio 1.5 prompts support up to 10,000 characters. Use `@Image1` and ordered `@Audio1` through `@Audio6` only for selected reference assets. For subtitles, use a supplied SRT/ASS or approved segment text and times. See the [request examples](../api.md#72-seed-audio-15).

Example: “Read this introduction in natural Mandarin.” Preserve the introduction, choose supported speech options, estimate, confirm and generate. “Rewrite this introduction” only returns text.
