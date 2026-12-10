/* Missu voice client: female anime-inspired TTS (Piper via /api/tts, browser fallback) + offline STT (whisper.cpp via /api/stt, browser fallback). */
window.MissuVoice = (() => {
  const LS = (k, d) => localStorage.getItem('missu_' + k) || d;
  const P = {
    get tts() { return LS('tts', 'auto') }, get stt() { return LS('stt', 'auto') }, get preset() { return LS('preset', 'anime') },
    get rate() { return parseFloat(LS('rate', '1')) || 1 }, get lang() { return LS('lang', 'hi-IN') },
    get roman() { return LS('devanagari', '1') === '1' },
    set(k, v) { localStorage.setItem('missu_' + k, v) }
  };
  let info = null, audio = null, ctl = null, token = 0;
  const DEV = /[\u0900-\u097F]/g, LAT = /[A-Za-z]/g;
  async function refresh() { try { info = await (await fetch('/api/voice')).json() } catch (e) { info = null } return info }
  const piperOn = () => !!(info && info.tts_ready) && P.tts !== 'browser';
  const whisperOn = () => !!(info && info.stt_ready) && P.stt !== 'browser';
  const sentences = t => (t.replace(/\s+/g, ' ').trim().match(/[^.!?।…\n]+[.!?।…]*/g) || []).map(s => s.trim()).filter(s => /[\p{L}\p{N}]/u.test(s));
  const langOf = s => { const d = (s.match(DEV) || []).length, l = (s.match(LAT) || []).length; return d >= l ? 'hi' : 'en' };
  // ---- text to speech
  function browserVoice(lang) {
    const vs = speechSynthesis.getVoices(), want = /kalpana|heera|swara|neerja|zira|aria|female|samantha|veena/i;
    return vs.find(v => v.lang.startsWith(lang) && want.test(v.name)) || vs.find(v => v.lang.startsWith(lang)) || null;
  }
  function browserSpeak(text, h) {
    if (!('speechSynthesis' in window)) { h.onend && h.onend(); return }
    const u = new SpeechSynthesisUtterance(text); u.lang = P.lang; const v = browserVoice(P.lang.slice(0, 2)); if (v) u.voice = v;
    u.rate = Math.min(1.4, P.rate * 1.05); u.pitch = 1.35;        // brighter, younger (anime-ish) tone
    u.onstart = () => h.onstart && h.onstart(); u.onend = () => h.onend && h.onend(); speechSynthesis.cancel(); speechSynthesis.speak(u);
  }
  function stop() {
    token++; if (ctl) { try { ctl.abort() } catch (e) { } ctl = null }
    if (audio) { try { audio.pause() } catch (e) { } audio = null }
    if ('speechSynthesis' in window) speechSynthesis.cancel();
  }
  async function fetchWav(text, lang, signal) {
    const r = await fetch('/api/tts', { method: 'POST', headers: { 'Content-Type': 'application/json' }, signal, body: JSON.stringify({ text, lang, preset: P.preset, rate: P.rate }) });
    if (!r.ok) throw new Error('tts ' + r.status); return URL.createObjectURL(await r.blob());
  }
  async function speak(text, h = {}) {
    stop(); const my = token;
    if (!text) { h.onend && h.onend(); return }
    if (!piperOn()) return browserSpeak(text, h);
    const parts = sentences(text).slice(0, 12); if (!parts.length) { h.onend && h.onend(); return }
    ctl = new AbortController(); const sig = ctl.signal;
    let next = fetchWav(parts[0], langOf(parts[0]), sig), started = false;
    try {
      for (let i = 0; i < parts.length; i++) {
        const url = await next; if (my !== token) { URL.revokeObjectURL(url); return }
        if (i + 1 < parts.length) next = fetchWav(parts[i + 1], langOf(parts[i + 1]), sig);           // synthesise the next sentence while this one plays
        audio = new Audio(url);
        await new Promise((res, rej) => { audio.onplaying = () => { if (!started) { started = true; h.onstart && h.onstart() } }; audio.onended = res; audio.onerror = rej; audio.play().catch(rej) });
        URL.revokeObjectURL(url); if (my !== token) return;
      }
      h.onend && h.onend();
    } catch (e) {
      if (my !== token) return;                                   // interrupted (barge-in) — not an error
      if (!started) browserSpeak(text, h); else h.onend && h.onend();
    }
  }
  // ---- speech to text
  function wav16k(f32, sr) {
    const out = new DataView(new ArrayBuffer(44 + f32.length * 2)), w = (o, s) => [...s].forEach((c, i) => out.setUint8(o + i, c.charCodeAt(0)));
    w(0, 'RIFF'); out.setUint32(4, 36 + f32.length * 2, true); w(8, 'WAVEfmt '); out.setUint32(16, 16, true); out.setUint16(20, 1, true); out.setUint16(22, 1, true);
    out.setUint32(24, sr, true); out.setUint32(28, sr * 2, true); out.setUint16(32, 2, true); out.setUint16(34, 16, true); w(36, 'data'); out.setUint32(40, f32.length * 2, true);
    for (let i = 0; i < f32.length; i++) { const s = Math.max(-1, Math.min(1, f32[i])); out.setInt16(44 + i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true) }
    return new Blob([out], { type: 'audio/wav' });
  }
  async function toWav(blob) {
    const ac = new AudioContext(), buf = await ac.decodeAudioData(await blob.arrayBuffer()); ac.close();
    const off = new OfflineAudioContext(1, Math.max(1, Math.ceil(buf.duration * 16000)), 16000), src = off.createBufferSource(); src.buffer = buf; src.connect(off.destination); src.start();
    return wav16k((await off.startRendering()).getChannelData(0), 16000);
  }
  /* Push-to-talk with auto-stop on silence. Returns {stop(), done: Promise<Blob|null>}. Mic is open ONLY while this runs. */
  function record({ maxMs = 20000, silenceMs = 1300, noSpeechMs = 9000, onLevel } = {}) {
    let stopFn = () => { }; let finished = false;
    const done = (async () => {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
      const ac = new AudioContext(), an = ac.createAnalyser(); an.fftSize = 1024; ac.createMediaStreamSource(stream).connect(an);
      const rec = new MediaRecorder(stream), chunks = []; rec.ondataavailable = e => e.data.size && chunks.push(e.data);
      const t0 = Date.now(); let speech = false, lastVoice = Date.now(); const data = new Uint8Array(an.fftSize);
      return await new Promise(res => {
        const finish = () => { if (finished) return; finished = true; clearInterval(iv); rec.state !== 'inactive' && rec.stop() };
        stopFn = finish;
        rec.onstop = () => { stream.getTracks().forEach(t => t.stop()); ac.close(); res(speech ? new Blob(chunks, { type: rec.mimeType }) : null) };
        const iv = setInterval(() => {
          an.getByteTimeDomainData(data); let s = 0; for (const v of data) { const x = (v - 128) / 128; s += x * x } const rms = Math.sqrt(s / data.length);
          onLevel && onLevel(rms); const now = Date.now();
          if (rms > 0.03) { speech = true; lastVoice = now }
          if ((speech && now - lastVoice > silenceMs) || now - t0 > maxMs || (!speech && now - t0 > noSpeechMs)) finish();
        }, 80);
        rec.start();
      });
    })();
    return { stop: () => stopFn(), done };
  }
  async function transcribe(blob) {
    const wav = await toWav(blob), r = await fetch('/api/stt?lang=' + P.lang.slice(0, 2), { method: 'POST', headers: { 'Content-Type': 'audio/wav' }, body: wav });
    const j = await r.json(); if (!r.ok) { const e = new Error(j.error || 'stt'); e.fallback = true; throw e } return j.text || '';
  }
  return { P, refresh, info: () => info, piperOn, whisperOn, speak, stop, record, transcribe, sentences, langOf };
})();
