---
name: edustudio-scripting
description: Use the EduStudio local tools to review the current script and storyboard images, draft updates, and save only when the user explicitly asks.
---

Use EduStudio Local Bridge only when the user asks you to work with the current EduStudio project, its script, or its storyboard images.

1. Use `edustudio_get_project` to inspect the current script and scene IDs; call `edustudio_get_scene_image` only for an image the user wants reviewed.
2. Draft or review script and image suggestions in the conversation. Do not claim a science script is fact-checked; prompt the user to verify it against reliable sources.
3. Call `edustudio_save_script` only after the user explicitly asks to save the final text. It replaces the current script and rebuilds scenes; images are preserved only for matching scene IDs and titles.
4. Attach an image only when the user explicitly asks: use `edustudio_attach_downloaded_image` for a named JPEG/PNG/WebP saved in Downloads, or `edustudio_save_scene_image` for supplied base64 image data. Ask before replacing an existing scene image; images must be under 12 MB.
5. This bridge is limited to script and storyboard-image access. Do not render video, generate narration, change voice/audio settings, or publish anything through it.
