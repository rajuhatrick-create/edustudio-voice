# EduStudio Scene Studio

EduStudio Scene Studio is a local website for turning a narration script and scene pictures into a video. Narration and rendering run on your computer, with **0 paid AI credits**. Use a built-in Kokoro voice, create a new voice from a text description with Qwen3-TTS, or upload an authorized voice sample for local XTTS-v2 voice cloning.

## Start

1. Install Python 3 and FFmpeg on this computer. FFmpeg is used for rendering, transitions, and voice pacing.
2. Double-click this folder's `start-edustudio.bat`. It creates an isolated Python environment and installs the speech runtimes once; the original EduStudio installation is unaffected.
3. Open [http://127.0.0.1:8768](http://127.0.0.1:8768). The first use of a voice model may download its files; a background voice worker keeps the selected model warm across website restarts in the same Windows session.

## Updates

Use **Check for updates** in the project controls to check the public EduStudio-Voice `main` branch and install an available fast-forward update. The updater installs the repository's pinned Python requirements and asks you to restart EduStudio; project data, generated media, uploaded voices, and downloaded models are kept. It refuses to update if the checkout has local/uncommitted changes or has diverged from GitHub rather than overwriting them.

To automate checks, run `schedule-edustudio-updates.bat` once after starting EduStudio at least once. Windows Task Scheduler will check and install safe updates daily at 9:00 AM while you are signed in (or when the computer next becomes available). Results are appended to `update-check.log`; restart EduStudio after an update to load the new code.

## Make a video

1. Choose a `.txt` or `.md` narration script and press **Import script**. Scripts with `SCENE 01 — Title (00:00 – 01:00)` headings and `PRESENTER:` lines are split into editable scenes and voice lines.
2. Upload one storyboard collage. EduStudio detects divider lines, previews an even row and column grid, and cuts its panels into separate scene images in reading order. Adjust rows and columns when needed. On script re-import, an existing picture is retained only when both the scene ID and title still match, preventing a changed scene from inheriting the wrong image.
3. Edit each scene's narration and visual direction. Use **Additional narration (optional)** to add scene-specific explanation without replacing the imported voice line; both narration fields are spoken with the same voice. You can add up to four extra source pictures to any scene.
4. Open **Voice & audio** to choose a built-in voice, create one from a written description, or upload a clean 5–30 second recording. For a prompt voice, select **Create a new voice from a prompt**, describe its tone and accent, and press **Create voice from prompt**; preview it, then save it to make it the default narrator for future renders and imported scripts. The local Qwen3-TTS models download on first use and require several GB of storage; an NVIDIA GPU is recommended, while CPU generation may be slow. Avoid prompting it to imitate a real person without consent, and review the [Qwen3-TTS model terms](https://github.com/QwenLM/Qwen3-TTS) before distributing generated audio. Uploaded XTTS voices still require permission confirmation and acceptance of their non-commercial model terms. The app also supports a 135–140 words-per-minute pace, optional background music, automatic ducking, and one-second pauses around formulas. No sound effects are added.
5. Press **Render episode**. Each scene gets a slow camera move. Between scenes, choose a 1.5-second smooth pixel blend or the original slide transition; either creates 36 locally rendered in-between frames from the neighboring storyboard images. Narration chunks are softly faded at their edges and joined as one lossless track before final encoding to avoid clicks and compressed-audio seams. The final MP4 is 720p and appears in the page and under `media/studio/lesson-video.mp4`.

No scene pictures? The app can render a locally drawn title and direction card, but uploaded scene pictures make more useful visuals. Scene duration follows the narration length; a 15-minute episode generally needs about 2,050 words at 137 WPM, plus formula pauses. Pixel blending creates smooth transitions but does not synthesize new artwork or object-level character motion.

Use **New project** to clear the saved script, scene images, generated audio/video, and uploaded background music. Your saved narrator (including an uploaded voice sample) and downloaded speech models are kept.

## ChatGPT Desktop: script and storyboard images

The local plugin is in `plugins/edustudio-chatgpt`. Import that folder as a local plugin in ChatGPT Desktop and enable **EduStudio Local Bridge**. The plugin starts `server.py` with Python and lets ChatGPT read the current script and scene details, save an explicitly approved script, inspect a saved scene image, or attach a supplied JPEG/PNG/WebP image to a scene. To attach a ChatGPT-generated image, save it in your Windows `Downloads` folder and ask the bridge to attach it by filename. Images must be under 12 MB; replacing an existing image requires approval. This connection is limited to script and storyboard images—it cannot render videos or access narration and audio settings.

The bridge reads and writes this copy's `data/project.json` and `media/studio/images` on this computer. The `mcp.json` uses a local stdio process; this is a local plugin workflow, not ChatGPT's **Add custom MCP server** form, which requires a remote HTTPS endpoint or secure tunnel. Python must be available as `python` to the desktop plugin process.

XTTS-v2 uses the Coqui Public Model License, which restricts the model and its generated audio to non-commercial use. Review the [model card and license](https://huggingface.co/coqui/XTTS-v2) before enabling voice cloning. Uploaded voice samples stay in `media/studio/voices/custom-speaker.wav`; use **Remove uploaded voice & use built-in** to delete the saved sample.

## Privacy and costs

The app listens only on `127.0.0.1`. Scripts, collages, uploaded music, prompt-generated voice samples, and videos stay on this computer. Internet is needed to install dependencies and download speech-model files; narration text is never sent to a speech service. AI/API credits used: **0**. Qwen3-TTS runs locally on CPU or CUDA and uses additional disk space; its voice-design and voice-cloning checkpoints may load at different times.

The voice worker stays running after closing or restarting the website so it can reuse the loaded model. A Windows restart, manually stopping the worker, or changing the Python environment ends that in-memory cache; the next voice use will load it again from the local model files.
