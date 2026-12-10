"""Missu Windows app: embedded server + native window (WebView2 via pywebview). Modes: full screen / window / mini side popup."""
import ctypes, os, shutil, socket, sys, threading, time, webbrowser

FROZEN = getattr(sys, "frozen", False)
BASE = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HOME = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "MissuAI")
os.makedirs(HOME, exist_ok=True)
os.environ["MISSU_HOME"], os.environ["MISSU_WEB"] = HOME, os.path.join(BASE, "web")
if not FROZEN: sys.path.insert(0, os.path.join(BASE, "server"))
if not os.path.exists(os.path.join(HOME, "config.json")): shutil.copy(os.path.join(BASE, "config.json"), HOME)
import missu_server as ms

URL = f"http://127.0.0.1:{ms.CFG['port']}/"
MINI = (360, 580)

def port_open():
    with socket.socket() as s:
        s.settimeout(.4); return s.connect_ex(("127.0.0.1", ms.CFG["port"])) == 0

def screen():
    u = ctypes.windll.user32 if os.name == "nt" else None
    return (u.GetSystemMetrics(0), u.GetSystemMetrics(1)) if u else (1366, 768)

class Api:
    def __init__(self): self.w, self.mode = None, "window"
    def get_mode(self): return self.mode
    def set_mode(self, mode):
        w, (sw, sh) = self.w, screen()
        try:
            if self.mode == "full" and mode != "full": w.toggle_fullscreen()
            if mode == "full":
                w.on_top = False
                if self.mode != "full": w.toggle_fullscreen()
            elif mode == "window":
                w.on_top = False; w.resize(1100, 720); w.move((sw - 1100) // 2, max((sh - 720) // 2 - 20, 0))
            elif mode == "mini":
                w.on_top = True; w.resize(*MINI); w.move(sw - MINI[0] - 14, sh - MINI[1] - 60)
            self.mode = mode
        except Exception as e:
            print("mode error", e)
        return self.mode

CLOSE = {"started": False, "done": False}

def main():
    mini = "--mini" in sys.argv
    if not port_open():
        srv = ms.make_server(); threading.Thread(target=srv.serve_forever, daemon=True).start()
    import atexit; atexit.register(ms.shutdown_models, "atexit")     # last-resort safety net (Job Object also kills children on crash)
    threading.Thread(target=ms.SETUP.start_llama, daemon=True).start()   # Missu start = model load (no-op until installed)
    try:
        import webview
        api = Api()
        w = webview.create_window("Missu", URL, js_api=api, width=MINI[0] if mini else 1100, height=MINI[1] if mini else 720,
                                  min_size=(320, 480), on_top=mini, background_color="#dfeafa")
        api.w, api.mode = w, "mini" if mini else "window"
        if mini:
            sw, sh = screen(); w.initial_x, w.initial_y = sw - MINI[0] - 14, sh - MINI[1] - 60

        def on_closing():
            """Close = (1) show 'unloading' screen, (2) unload voice + LLM and verify RAM is free, (3) THEN close the window."""
            if CLOSE["done"]: return True
            if CLOSE["started"]: return False                     # already unloading: ignore repeated clicks
            CLOSE["started"] = True
            def run():
                rep = {}
                try:
                    try: w.evaluate_js("window.missuClosing && window.missuClosing()")
                    except Exception: pass
                    rep = ms.shutdown_models("close")
                    if rep.get("was_running"): time.sleep(1.8)       # let the user SEE the memory drop
                except Exception as e:
                    print("close error", e)
                finally:
                    CLOSE["done"] = True
                    try: w.destroy()
                    except Exception: pass
            threading.Thread(target=run, daemon=True).start()
            return False                                          # cancel this close; run() closes the window when unload is verified
        w.events.closing += on_closing
        webview.start()
    except Exception as e:     # no WebView2 -> fall back to default browser
        print("webview unavailable:", e); webbrowser.open(URL)
        try:
            while True: time.sleep(3600)
        except KeyboardInterrupt: pass
    ms.shutdown_models("exit")      # Missu close = model unload (RAM free) — no-op if already done

if __name__ == "__main__":
    main()
