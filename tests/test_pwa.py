import json
import subprocess
import textwrap
from pathlib import Path

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent


def read(path: str) -> str:
    return (ROOT / path).read_text()


def test_pwa_views_and_headers(client):
    manifest = client.get("/manifest.webmanifest")
    assert manifest.status_code == 200
    assert manifest["Content-Type"].startswith("application/manifest+json")
    assert "no-cache" in manifest["Cache-Control"]
    data = json.loads(manifest.content)
    assert data["id"] == "/katalog/"
    assert data["start_url"] == "/katalog/"
    assert data["display"] == "standalone"
    assert data["lang"] == "id"
    sizes = {icon["sizes"] for icon in data["icons"]}
    assert {"192x192", "512x512"} <= sizes

    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert sw["Content-Type"].startswith("application/javascript")
    assert sw["Service-Worker-Allowed"] == "/"
    assert "no-cache" in sw["Cache-Control"]
    body = sw.content.decode()
    assert "CACHE_NAME" in body
    assert "/offline/" in body

    offline = client.get("/offline/")
    assert offline.status_code == 200
    assert b'data-testid="offline-page"' in offline.content
    assert b'lang="id"' in offline.content
    assert b"Lewati ke konten" in offline.content


@pytest.mark.django_db
def test_base_template_has_pwa_references_and_offline_banner(client):
    response = client.get("/katalog/")
    assert response.status_code == 200
    html = response.content.decode()
    assert 'rel="manifest"' in html
    assert "/manifest.webmanifest" in html
    assert 'name="theme-color"' in html
    assert 'data-testid="offline-banner"' in html
    assert 'role="status"' in html
    assert 'aria-live="polite"' in html
    assert "/static/js/app.js" in html

    app_js = read("static/js/app.js")
    assert "serviceWorker" in app_js
    assert "/sw.js" in app_js
    assert "offline-banner" in app_js


def test_manifest_icons_exist_with_correct_dimensions():
    manifest = json.loads(read("static/manifest.webmanifest"))
    by_size = {icon["sizes"]: icon["src"] for icon in manifest["icons"]}
    for size, src in by_size.items():
        path = ROOT / src.lstrip("/")
        assert path.exists()
        expected = tuple(int(part) for part in size.split("x"))
        with Image.open(path) as image:
            assert image.size == expected
            assert image.format == "PNG"


def test_service_worker_source_avoids_private_routes_and_dynamic_precache():
    sw = read("static/js/sw.js")
    assert 'request.method !== "GET"' in sw
    for private in [
        "/staf/",
        "/admin/",
        "/api/",
        "/akun/",
        "/masuk/",
        "/keluar/",
        "/ebook/",
        "/private-media/",
    ]:
        assert private in sw
    assert "cache.addAll" not in sw
    assert "credentials: \"omit\"" in sw
    assert "libsys-public-" in sw
    precache_match = __import__("re").search(r"PRECACHE_URLS\s*=\s*\[(.*?)\]", sw, __import__("re").DOTALL)
    assert precache_match is not None
    precache = precache_match.group(1)
    assert '"/offline/"' in precache
    assert '"/katalog/"' not in precache
    for private in ["/staf/", "/admin/", "/api/", "/akun/", "/masuk/", "/keluar/", "/ebook/", "/private-media/"]:
        assert f'"{private}' not in precache


@pytest.mark.django_db
def test_authenticated_opac_not_cached_publicly(client):
    from datetime import date

    from django.contrib.auth.models import User

    from patrons.models import Patron

    user = User.objects.create_user("m-pwa", password="x", email="pwa@example.id")
    Patron.objects.create(
        user=user,
        member_no="M-PWA",
        full_name="PWA User",
        email="pwa@example.id",
        category="general",
        membership_expires_at=date(2030, 12, 31),
    )
    client.force_login(user)
    response = client.get("/katalog/")
    assert response.status_code == 200
    assert "no-store" in response["Cache-Control"]
    assert "private" in response["Cache-Control"]


NODE_HARNESS = textwrap.dedent(
    r"""
    const fs = require("fs");
    const vm = require("vm");

    const source = fs.readFileSync("static/js/sw.js", "utf8");
    const listeners = {};
    const puts = [];
    const store = new Map();
    let currentFetch = null;

    class FakeResponse {
      constructor(body, opts = {}) {
        this.body = body;
        this.status = opts.status === undefined ? 200 : opts.status;
        this.ok = this.status >= 200 && this.status < 300;
        this.type = opts.type || "basic";
        this.redirected = !!opts.redirected;
        this.url = opts.url || "https://libsys.test/";
        this.headers = opts.headers || {};
        this.headers.get = (name) => {
          const found = Object.keys(this.headers).find((k) => k.toLowerCase() === String(name).toLowerCase());
          return found ? this.headers[found] : null;
        };
      }
      clone() {
        return new FakeResponse(this.body, {
          status: this.status,
          type: this.type,
          redirected: this.redirected,
          url: this.url,
          headers: Object.assign({}, this.headers),
        });
      }
    }

    const caches = {
      open: async (name) => ({
        put: async (key, response) => {
          const keyText = typeof key === "string" ? key : key.url;
          puts.push({ cache: name, key: keyText, status: response.status });
          store.set(keyText, response);
        },
        addAll: async () => {
          throw new Error("cache.addAll should not be used");
        },
      }),
      match: async (key) => {
        const keyText = typeof key === "string" ? key : key.url;
        return store.get(keyText);
      },
      keys: async () => ["libsys-public-v1", "other-app-cache"],
      delete: async (name) => {
        puts.push({ deleted: name });
        return true;
      },
    };

    const self = {
      location: { origin: "https://libsys.test" },
      addEventListener: (type, fn) => {
        listeners[type] = listeners[type] || [];
        listeners[type].push(fn);
      },
      skipWaiting: async () => {},
      clients: { claim: async () => {} },
    };

    const context = {
      self,
      caches,
      URL,
      Promise,
      Response: FakeResponse,
      decodeURIComponent,
      console,
      fetch: (...args) => currentFetch(...args),
    };
    vm.createContext(context);
    vm.runInNewContext(source, context);

    async function dispatch(path, opts = {}) {
      const url = path.startsWith("http") ? path : "https://libsys.test" + path;
      const request = { method: opts.method || "GET", url, mode: opts.mode || "navigate" };
      let responded = null;
      const waits = [];
      const event = {
        request,
        respondWith: (p) => {
          responded = p;
        },
        waitUntil: (p) => {
          waits.push(p);
        },
      };
      let fetchCalls = 0;
      currentFetch = async () => {
        fetchCalls += 1;
        if (opts.error) throw opts.error;
        const r = typeof opts.response === "function" ? opts.response() : opts.response;
        if (!r) return new FakeResponse("ok");
        return r;
      };
      for (const fn of listeners.fetch || []) fn(event);
      let result = null;
      if (responded) result = await responded;
      await Promise.all(waits.map((p) => Promise.resolve(p).catch(() => {})));
      return {
        responded: !!responded,
        status: result ? result.status : null,
        body: result ? result.body : null,
        fetchCalls,
        waits: waits.length,
      };
    }

    (async () => {
      const results = {};
      const privatePaths = ["/akun", "/akun/", "/%61kun/", "/admin", "/staf", "/katalog/1/reservasi/"];
      for (const path of privatePaths) {
        puts.length = 0;
        results["private:" + path] = await dispatch(path, { response: new FakeResponse("PRIVATE") });
      }

      puts.length = 0;
      const okCatalog = await dispatch("/katalog/", {
        response: new FakeResponse("KATALOG", { url: "https://libsys.test/katalog/" }),
      });
      results.catalogOk = { ...okCatalog, puts: puts.map((p) => p.key) };

      puts.length = 0;
      results.catalogError = await dispatch("/katalog/", {
        response: new FakeResponse("ERR", { status: 500, url: "https://libsys.test/katalog/" }),
      });
      results.catalogError.puts = puts.map((p) => p.key);

      puts.length = 0;
      results.catalogRedirect = await dispatch("/katalog/", {
        response: new FakeResponse("LOGIN", {
          status: 200,
          redirected: true,
          url: "https://libsys.test/masuk/?next=/katalog/",
        }),
      });
      results.catalogRedirect.puts = puts.map((p) => p.key);

      puts.length = 0;
      results.catalogPrivate = await dispatch("/katalog/", {
        response: new FakeResponse("SESSION", {
          url: "https://libsys.test/katalog/",
          headers: { "Cache-Control": "private, no-store" },
        }),
      });
      results.catalogPrivate.puts = puts.map((p) => p.key);

      puts.length = 0;
      results.catalogQuery = await dispatch("/katalog/?q=rahasia", {
        response: new FakeResponse("HASIL", { url: "https://libsys.test/katalog/?q=rahasia" }),
      });
      results.catalogQuery.puts = puts.map((p) => p.key);

      puts.length = 0;
      results.post = await dispatch("/katalog/", {
        method: "POST",
        response: new FakeResponse("OK", { url: "https://libsys.test/katalog/" }),
      });

      puts.length = 0;
      results.crossOrigin = await dispatch("https://evil.test/katalog/", {
        response: new FakeResponse("EVIL", { url: "https://evil.test/katalog/" }),
      });

      store.clear();
      store.set("/offline/", new FakeResponse("OFFLINE PAGE", { url: "https://libsys.test/offline/" }));
      results.offlineFallback = await dispatch("/katalog/", { error: new Error("down") });

      store.clear();
      results.offlineMissing = await dispatch("/katalog/", { error: new Error("down") });

      store.clear();
      const cachedStatic = new FakeResponse("CACHED CSS", { url: "https://libsys.test/static/css/app.css" });
      store.set("https://libsys.test/static/css/app.css", cachedStatic);
      results.staticStale = await dispatch("/static/css/app.css", {
        mode: "no-cors",
        response: new FakeResponse("NEW CSS", { url: "https://libsys.test/static/css/app.css" }),
      });

      console.log(JSON.stringify(results));
    })();
    """
)


def run_sw_scenarios():
    result = subprocess.run(
        ["node", "-e", NODE_HARNESS],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_service_worker_behavior_blocks_private_redirect_and_errors():
    results = run_sw_scenarios()
    for path in ["/akun", "/akun/", "/%61kun/", "/admin", "/staf", "/katalog/1/reservasi/"]:
        data = results[f"private:{path}"]
        assert data["responded"] is False, path
        assert data["fetchCalls"] == 0, path

    assert results["catalogOk"]["responded"] is True
    assert results["catalogOk"]["status"] == 200
    assert any(key.endswith("/katalog/") for key in results["catalogOk"]["puts"])
    assert results["catalogOk"]["waits"] > 0

    for key in ["catalogError", "catalogRedirect", "catalogPrivate", "catalogQuery", "post", "crossOrigin"]:
        assert results[key].get("puts", []) == [], key
    for key in ["post", "crossOrigin"]:
        assert results[key]["responded"] is False, key

    assert results["offlineFallback"]["status"] == 200
    assert "OFFLINE PAGE" in results["offlineFallback"]["body"]
    assert results["offlineMissing"]["status"] == 503
    assert "offline" in results["offlineMissing"]["body"].lower()

    assert results["staticStale"]["status"] == 200
    assert results["staticStale"]["body"] == "CACHED CSS"
    assert results["staticStale"]["fetchCalls"] == 1
