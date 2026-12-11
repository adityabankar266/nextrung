"""Install-as-app checks: manifest, icons, service worker, offline page and the install hint.

Run: PLAYWRIGHT_BROWSERS_PATH=/opt/pw-browsers python3 tests/pwa_check.py
"""
import functools, glob, http.server, json, os, re, socketserver, struct, sys, threading
from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MOCK = open(os.path.join(ROOT, "tests", "mock-supabase.js")).read()
PORT = int(os.environ.get("PORT", "8766"))
IPHONE_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
             "(KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1")
results = []


def check(name, cond, detail=""):
    results.append(cond)
    print(("  ok   " if cond else "  FAIL ") + name + ("" if cond else f"  {detail}"))


def png_size(path):
    with open(path, "rb") as f:
        head = f.read(24)
    return struct.unpack(">II", head[16:24])


def serve():
    class Handler(http.server.SimpleHTTPRequestHandler):
        extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map, ".webmanifest": "application/manifest+json"}
        def log_message(self, *a):
            pass
    handler = functools.partial(Handler, directory=ROOT)
    socketserver.TCPServer.allow_reuse_address = True
    httpd = socketserver.TCPServer(("127.0.0.1", PORT), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def context(browser, ua=None, role="learner"):
    kw = {"viewport": {"width": 390, "height": 844}}
    if ua:
        kw["user_agent"] = ua
    ctx = browser.new_context(**kw)
    ctx.add_init_script(f"localStorage.setItem('mockRole', '{role}');")
    ctx.route("**/supabase.js", lambda r: r.fulfill(status=200, content_type="text/javascript", body=MOCK))
    ctx.route("https://fonts.googleapis.com/**", lambda r: r.abort())
    ctx.route("https://fonts.gstatic.com/**", lambda r: r.abort())
    return ctx


def main():
    print("files")
    m = json.load(open(os.path.join(ROOT, "manifest.webmanifest")))
    for key in ("name", "short_name", "start_url", "scope", "display", "icons", "theme_color", "background_color"):
        check(f"manifest has {key}", key in m)
    check("manifest opens standalone", m.get("display") == "standalone")
    for icon in m["icons"]:
        path = os.path.join(ROOT, icon["src"])
        w = int(icon["sizes"].split("x")[0])
        check(f"icon {icon['src']} exists at {icon['sizes']}", os.path.exists(path) and png_size(path) == (w, w))
    check("has a maskable icon", any(i.get("purpose") == "maskable" for i in m["icons"]))
    check("has a 512px icon", any(i["sizes"] == "512x512" for i in m["icons"]))

    sw = open(os.path.join(ROOT, "sw.js")).read()
    shell = re.findall(r"'([^']+)'", sw.split("const SHELL = [")[1].split("];")[0])
    missing = [f for f in shell if f != "./" and not os.path.exists(os.path.join(ROOT, f))]
    check("every file the service worker caches exists", not missing, missing)
    pages = sorted(os.path.basename(p) for p in glob.glob(os.path.join(ROOT, "*.html")))
    check("every page is cached for offline use", all(p in shell for p in pages), [p for p in pages if p not in shell])
    for p in pages:
        if p == "offline.html":
            continue
        s = open(os.path.join(ROOT, p)).read()
        check(f"{p} links the manifest and iPhone app tags",
              'rel="manifest"' in s and 'apple-mobile-web-app-capable' in s and 'apple-touch-icon' in s)

    httpd = serve()
    base = f"http://127.0.0.1:{PORT}"
    errors = []
    with sync_playwright() as pw:
        b = pw.chromium.launch()

        print("service worker and offline")
        ctx = context(b)
        p = ctx.new_page()
        p.on("pageerror", lambda e: errors.append(str(e)))
        p.goto(base + "/index.html")
        ready = p.evaluate("navigator.serviceWorker.ready.then(r => !!r.active)")
        check("service worker installs and activates", ready)
        p.reload(); p.wait_for_load_state("load")
        check("service worker controls the page", p.evaluate("!!navigator.serviceWorker.controller"))
        cached = p.evaluate("caches.keys().then(k => Promise.all(k.map(n => caches.open(n).then(c => c.keys())))).then(a => a.flat().map(r => r.url))")
        check("app files are cached", any(u.endswith("/dashboard.html") for u in cached) and any(u.endswith("/css/app.css") for u in cached))
        check("no Supabase or CDN requests are cached", not any("supabase" in u or "jsdelivr" in u for u in cached))
        ctx.set_offline(True)
        p.goto(base + "/guides.html")
        check("a cached page still opens offline", "Find a guide" in p.title())
        p.goto(base + "/never-visited.html")
        check("an unknown page shows the offline screen", p.locator("text=You're offline").is_visible())
        ctx.set_offline(False)
        check("no install hint on a non-iPhone browser without an install prompt", p.locator(".install-hint").count() == 0)
        ctx.close()

        print("Android / Chrome install button")
        ctx = context(b)
        p = ctx.new_page()
        p.on("pageerror", lambda e: errors.append(str(e)))
        p.goto(base + "/index.html"); p.wait_for_load_state("load")
        p.evaluate("""() => { const e = new Event('beforeinstallprompt', {cancelable: true});
          e.prompt = () => { window.__prompted = true; }; e.userChoice = Promise.resolve({outcome: 'accepted'});
          window.dispatchEvent(e); }""")
        check("Install button shows when the browser offers it", p.locator(".install-hint [data-install]").is_visible())
        p.click(".install-hint [data-install]"); p.wait_for_timeout(200)
        check("Install button opens the browser's install prompt", p.evaluate("window.__prompted === true"))
        check("hint closes after installing", p.locator(".install-hint").count() == 0)
        ctx.close()

        print("iPhone install hint")
        ctx = context(b, IPHONE_UA)
        p = ctx.new_page()
        p.on("pageerror", lambda e: errors.append(str(e)))
        p.goto(base + "/index.html")
        p.wait_for_selector(".install-hint", timeout=5000)
        check("hint shows on the home page", p.locator(".install-hint >> text=Add to Home Screen").is_visible())
        box = p.locator(".install-hint").bounding_box()
        check("hint fits on the screen", box and box["x"] >= 0 and box["x"] + box["width"] <= 390)
        p.click(".install-close")
        check("hint closes", p.locator(".install-hint").count() == 0)
        p.reload(); p.wait_for_timeout(2000)
        check("hint stays closed after reload", p.locator(".install-hint").count() == 0)
        ctx.close()

        ctx = context(b, IPHONE_UA)
        ctx.add_init_script("localStorage.setItem('mockSignedOut', '1');")
        p = ctx.new_page()
        p.goto(base + "/login.html"); p.wait_for_timeout(2000)
        check("no hint on the sign-in page", p.locator(".install-hint").count() == 0)
        p.goto(base + "/guides.html"); p.wait_for_timeout(2000)
        check("no hint while browsing guides", p.locator(".install-hint").count() == 0)
        ctx.close()

        ctx = context(b, IPHONE_UA)
        p = ctx.new_page()
        p.goto(base + "/dashboard.html")
        p.wait_for_selector(".install-hint", timeout=5000)
        check("hint shows on the dashboard", p.locator(".install-hint").is_visible())
        p.screenshot(path=os.environ.get("SHOTS", "/tmp") + "/pwa-hint-dashboard.png")
        ctx.close()

        ctx = context(b, IPHONE_UA)
        ctx.add_init_script("Object.defineProperty(navigator, 'standalone', {get: () => true});")
        p = ctx.new_page()
        p.goto(base + "/index.html"); p.wait_for_timeout(2000)
        check("no hint once opened from the home screen", p.locator(".install-hint").count() == 0)
        ctx.close()

        b.close()
    httpd.shutdown()

    check("no script errors", not errors, errors)
    print(f"\n{sum(results)} passed, {len(results) - sum(results)} failed")
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
