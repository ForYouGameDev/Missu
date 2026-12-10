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
