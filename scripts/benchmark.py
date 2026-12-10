"""Measure first-token latency and tokens/sec against a running llama-server. Usage: python scripts/benchmark.py [runs]"""
import json, sys, time, urllib.request
URL = "http://127.0.0.1:8081/v1/chat/completions"
PROMPTS = ["Namaste Missu, apna introduction do.", "Explain RAM vs SSD in two sentences.", "Mujhe ek chhoti si kahani sunao."]
runs = int(sys.argv[1]) if len(sys.argv) > 1 else 3
for p in PROMPTS[:runs]:
    body = json.dumps({"messages": [{"role": "user", "content": p}], "stream": True, "max_tokens": 120}).encode()
    t0 = time.time(); first = None; n = 0
    with urllib.request.urlopen(urllib.request.Request(URL, body, {"Content-Type": "application/json"})) as r:
        for line in r:
            if line.startswith(b"data:") and b"[DONE]" not in line and b'"content"' in line:
                if first is None: first = time.time() - t0
                n += 1
    tot = time.time() - t0
    print(f"{p[:30]:30} first_token={first:.2f}s  tokens={n}  tok/s={n/max(tot-(first or 0),1e-6):.1f}")
print("Also record peak RAM in Task Manager (llama-server.exe) and compare Q5_K_M vs Q4_K_M.")
