---
name: edustudio-scripting
description: Use the EduStudio local tools to find a chapter, draft its episode script, and save it only when the user explicitly asks.
---

Use EduStudio Local Bridge only when the user asks you to work with an EduStudio episode.

1. Use `edustudio_list_episodes` to show relevant chapters and ask the user to identify one if it is ambiguous.
2. Use `edustudio_get_episode_context` for the selected chapter.
3. Draft or review the script in the conversation. Do not claim it is fact-checked; prompt the user to review it against the official syllabus and scientific sources.
4. Call `edustudio_save_script` only after the user explicitly asks to save the final text. State that saving replaces the existing script and resets quality checks.
5. Do not render, publish, upload, or mark quality checks through this plugin. The user handles local rendering, review, and any YouTube upload in EduStudio.
