# Windows app + installer (GitHub Actions)
1. Is folder ko GitHub repo me push karo (`git init`, `git add .`, `git commit`, `git push`).
2. GitHub -> Actions -> "Build Missu for Windows" -> Run workflow. (Ya tag push: `git tag v0.1.0 && git push --tags` -> Release me MissuSetup.exe).
3. Artifact `MissuSetup` download karo -> install.
Installer: Missu + Missu Mini shortcuts, optional "start with Windows" (mini popup), WebView2 auto-download agar missing.
First run: app install ke baad khulti hai, model install karne ka option (Q5_K_M / Q4_K_M) puchti hai; "Install karo" dabane par hi llama.cpp engine + Qwen2.5-0.5B (~450 MB) download hota hai (progress, resume). Data: %LOCALAPPDATA%\MissuAI (uninstall par bhi bachta hai).
Modes (top-right buttons): full screen / window / mini side popup (always-on-top, bottom-right). `Missu.exe --mini` direct mini me kholta hai.
Fallback: WebView2 na ho to default browser me khulta hai.
Not verified yet (built without Windows here): PyInstaller/Inno build, pywebview window moves on your DPI, llama.cpp release asset name (win-cpu-x64), AVX on J3710. First Actions run me errors aaye to log bhejo.
RAM: Missu start = model load (background, UI par "Missu jag rahi hai…"). Missu close = model unload (llama-server band; Windows Job Object se crash/force-close par bhi band). App band = AI RAM 0. Optional: config.json `idle_unload_seconds` (>0) chalte hue bhi idle par unload karega; band hone par pehle message par auto-load.
Engine download: ab latest 12 releases scan hote hain (win-cpu-x64 / noavx / avx), tar.gz bhi chalta hai, pinned fallback tag b10621. Fail par screen par available asset names dikhte hain.
Auto-tune: har launch par free RAM dekh kar context/batch/threads set hote hain (config auto_tune=false se band). Kam RAM me context 512 tak girta hai.
Hardware page (Settings -> Hardware / RAM / GPU): RAM, CPU (AVX2), GPU, Windows version detect; profile Auto/Low 4GB/Balanced 8GB/High 16GB (limit; free RAM hamesha check hota hai); model 0.5B Q5/Q4 ya 1.5B Q4; GPU Off/Auto/On (Vulkan engine ~50 MB, sirf zarurat par download; fail ho to CPU par fallback). Intel HD par GPU Off rakho.

## v0.2 — unload, models, voice
- Close = model unload FIRST: app shows "Missu so rahi hai…" with the model RAM falling, kills llama-server (+ speech engine), checks process gone + port closed + RAM freed, THEN closes. `Hardware` page shows the same live + proof of the last unload. Also: Ctrl+C in start_missu.bat does the same; idle unload (5/10/30 min) optional.
- Verify yourself: `python scripts\verify_unload.py` prints model RAM every 0.5 s while loading and unloading. CI runs `tests/test_unload.py` (continue-on-error until confirmed on Windows).
- Models (Hardware page, with RAM fit badges for YOUR PC): Qwen2.5 0.5B Q4/Q5, Qwen3.5 0.8B / 2B / 4B, Qwen2.5 1.5B / 3B, Qwen3.5 9B (IQ3_XXS for 8 GB = experimental; Q4_K_M needs 16 GB). RAM profiles Tiny 2 GB … Max 32 GB + manual RAM cap.
- Voice (voice.html): Piper female voices (Hindi Priyamvada, English Amy) with "anime" preset (pitch lift + lively prosody), whisper.cpp offline STT (Tiny/Base/Small, q5 = smaller). Piper RAM = 0 at rest; whisper unloads after idle.
- NOT verified here (no Windows/models in my sandbox): Piper/whisper release asset names, whisper-server on Pentium J3710 (no AVX), Qwen3.5 GGUF with the pinned llama.cpp, WebView2 mic permission, quality of Hindi STT. Failures fall back to browser voice/STT.
