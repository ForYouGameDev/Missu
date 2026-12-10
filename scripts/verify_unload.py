"""Watch the model leave RAM. Usage: python scripts/verify_unload.py [seconds_to_wait_for_load]
Starts Missu's server stack (llama-server), prints the model RAM every 0.5 s, then unloads exactly like 'close' does
and prints the proof (process gone, port closed, RAM freed). Needs the engine + model installed (run the app once)."""
import os, sys, time, threading
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server"))
import missu_server as ms, components as c
S = ms.SETUP
if not S.installed(): sys.exit("Engine/model install nahi hai — pehle Missu app ek baar chalao (ya docs/SETUP.md).")
wait = int(sys.argv[1]) if len(sys.argv) > 1 else 180
def line(tag):
    m = S.mem_report(); l = m["llama"]
    print(f"{tag:10} state={l['state']:9} pid={l['pid'] or '-':>6}  model RAM={l['rss_mb']:5} MB   PC free={m['ram_avail_mb']:6} MB", flush=True)
print("== LOAD =="); S.closing = False; threading.Thread(target=S.start_llama, daemon=True).start()
end = time.time() + wait
while time.time() < end and S.llama_state() != "ready": line("loading"); time.sleep(0.5)
for _ in range(4): line("loaded"); time.sleep(0.5)
print("== UNLOAD (same code path as closing the app) ==")
box = {}
t = threading.Thread(target=lambda: box.update(ms.shutdown_models("close"))); t.start()
while t.is_alive(): line("unloading"); time.sleep(0.25)
for _ in range(4): line("after"); time.sleep(0.5)
r = box
print(f"\nPROOF: model RAM {r.get('rss_before_mb')} MB -> {r.get('rss_after_mb')} MB | process gone: {r.get('process_gone')} | port closed: {r.get('port_closed')} | PC free {r.get('free_before_mb')} -> {r.get('free_after_mb')} MB (+{r.get('freed_mb')}) | {r.get('ms')} ms")
sys.exit(0 if r.get("process_gone") and r.get("port_closed") else 1)
