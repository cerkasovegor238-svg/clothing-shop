# -*- coding: utf-8 -*-
"""
Сервер для Telegram Mini App "Наличие вещей".

Запуск:  python server.py          (порт 8001)
Переменные окружения:
    PORT      — порт сервера (по умолчанию 8001)
    ADMIN_KEY — ключ администратора (по умолчанию "admin123")
"""
import json
import os
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
from urllib.request import Request, urlopen

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.path.join(BASE_DIR, "data.json")
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")
ADMIN_KEY = os.environ.get("ADMIN_KEY", "admin123")
PORT = int(os.environ.get("PORT", 8001))
MAX_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 МБ
CONTENT_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
                 ".webp": "image/webp", ".gif": "image/gif"}


def seller_username():
    """Username продавца: из переменной окружения или config.json."""
    env = os.environ.get("SELLER_USERNAME", "")
    if env:
        return env.strip().lstrip("@")
    cfg_file = os.path.join(BASE_DIR, "config.json")
    if os.path.exists(cfg_file):
        try:
            with open(cfg_file, "r", encoding="utf-8") as f:
                return str(json.load(f).get("seller_username", "")).strip().lstrip("@")
        except Exception:
            pass
    return ""


def load_items():
    if not os.path.exists(DATA_FILE):
        return []
    with open(DATA_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def save_items(items):
    tmp = DATA_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)
    os.replace(tmp, DATA_FILE)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # тише в логах
        pass

    def _send_json(self, code, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self):
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            return None

    def _check_admin(self, query):
        key = query.get("key", [""])[0]
        header_key = self.headers.get("X-Admin-Key", "")
        return secrets.compare_digest(key or header_key, ADMIN_KEY)

    # ---------- маршруты ----------
    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)

        if path == "/api/items":
            self._send_json(200, {"items": load_items()})
        elif path == "/api/config":
            self._send_json(200, {"seller_username": seller_username(), "is_admin": False})
        elif path == "/api/bot-status":
            # диагностика: задан ли BOT_TOKEN в окружении Render
            self._send_json(200, {"bot_token_set": bool(BOT_TOKEN), "app_url": APP_URL})
        elif path.startswith("/uploads/"):
            fname = os.path.basename(path[len("/uploads/"):])  # только имя файла, без путевых дыр
            fpath = os.path.join(UPLOAD_DIR, fname)
            if not os.path.isfile(fpath) or ".." in fname:
                return self._send_json(404, {"error": "not found"})
            ext = os.path.splitext(fname)[1].lower()
            with open(fpath, "rb") as f:
                content = f.read()
            self.send_response(200)
            self.send_header("Content-Type", CONTENT_TYPES.get(ext, "application/octet-stream"))
            self.send_header("Cache-Control", "public, max-age=86400")
            self.end_headers()
            self.wfile.write(content)
        elif path in ("/", "/index.html"):
            try:
                with open(os.path.join(BASE_DIR, "index.html"), "rb") as f:
                    content = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(content)
            except FileNotFoundError:
                self._send_json(404, {"error": "index.html not found"})
        else:
            self._send_json(404, {"error": "not found"})

    def do_POST(self):
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)

        # ---- загрузка фото (админ) ----
        if parsed.path == "/api/upload":
            if not self._check_admin(query):
                return self._send_json(403, {"error": "нет прав администратора"})
            length = int(self.headers.get("Content-Length", 0))
            if length <= 0 or length > MAX_UPLOAD_BYTES:
                return self._send_json(413, {"error": "файл слишком большой (макс 5 МБ)"})
            ctype = (self.headers.get("Content-Type") or "").lower()
            ext = ".jpg"
            for e, ct in CONTENT_TYPES.items():
                if ctype == ct:
                    ext = e
                    break
            data = self.rfile.read(length)
            os.makedirs(UPLOAD_DIR, exist_ok=True)
            fname = secrets.token_hex(10) + ext
            with open(os.path.join(UPLOAD_DIR, fname), "wb") as f:
                f.write(data)
            return self._send_json(201, {"url": "/uploads/" + fname})

        if parsed.path == "/api/items" and self._check_admin(query):
            body = self._read_body()
            if body is None:
                return self._send_json(400, {"error": "неверный JSON"})
            name = (body.get("name") or "").strip()
            if not name:
                return self._send_json(400, {"error": "нужно указать название вещи"})

            item = {
                "id": secrets.token_hex(8),
                "created_at": int(time.time()),
                "name": name[:200],
                "category": (body.get("category") or "").strip()[:50],
                "price": body.get("price"),
                "sizes": [str(s).strip() for s in (body.get("sizes") or []) if str(s).strip()],
                "color": (body.get("color") or "").strip()[:50],
                "status": body.get("status", "in_stock"),  # in_stock | sold_out | reserved
                "photo_url": (body.get("photo_url") or "").strip()[:500],
                "description": (body.get("description") or "").strip()[:1000],
            }
            items = load_items()
            items.insert(0, item)  # новые сверху
            save_items(items)
            return self._send_json(201, {"item": item})

        return self._send_json(403, {"error": "нет прав администратора"})

    def do_PATCH(self):
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        parts = [p for p in parsed.path.split("/") if p]  # /api/items/<id>

        if len(parts) == 3 and parts[:2] == ["api", "items"] and self._check_admin(query):
            body = self._read_body()
            if body is None:
                return self._send_json(400, {"error": "неверный JSON"})

            items = load_items()
            for item in items:
                if item["id"] == parts[2]:
                    for field in ("name", "category", "color", "status", "photo_url", "description"):
                        if field in body and isinstance(body[field], str):
                            item[field] = body[field].strip()[:1000] if field != "name" else body[field].strip()[:200]
                    if "price" in body:
                        item["price"] = body["price"]
                    if "sizes" in body and isinstance(body["sizes"], list):
                        item["sizes"] = [str(s).strip() for s in body["sizes"] if str(s).strip()]
                    save_items(items)
                    return self._send_json(200, {"item": item})
            return self._send_json(404, {"error": "вещь не найдена"})

        return self._send_json(403, {"error": "нет прав администратора"})

    def do_DELETE(self):
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        parts = [p for p in parsed.path.split("/") if p]

        if len(parts) == 3 and parts[:2] == ["api", "items"] and self._check_admin(query):
            items = load_items()
            new_items = [i for i in items if i["id"] != parts[2]]
            if len(new_items) == len(items):
                return self._send_json(404, {"error": "вещь не найдена"})
            save_items(new_items)
            return self._send_json(200, {"deleted": True})

        return self._send_json(403, {"error": "нет прав администратора"})


# --- Telegram deep-link: бот сам отвечает кнопкой открытия Mini App ---
BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
APP_URL = os.environ.get("APP_URL", "https://clothing-shop-eit4.onrender.com")


def _tg_call(method, payload):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    req = Request(url, data=json.dumps(payload).encode("utf-8"),
                  headers={"Content-Type": "application/json; charset=utf-8"})
    with urlopen(req, timeout=35) as resp:
        return json.loads(resp.read().decode("utf-8"))


def bot_poll_loop():
    """Ленивый polling: любой /start -> автоответ с web_app-кнопкой."""
    offset = 0
    while True:
        try:
            data = _tg_call("getUpdates", {"timeout": 25, "offset": offset})
            for upd in data.get("result", []):
                offset = max(offset, upd["update_id"] + 1)
                msg = upd.get("message") or {}
                text = (msg.get("text") or "")
                if text.startswith("/start") and "chat" in msg:
                    keyboard = {"inline_keyboard": [[{
                        "text": "🛍 Открыть магазин",
                        "web_app": {"url": APP_URL},
                    }]]}
                    _tg_call("sendMessage", {
                        "chat_id": msg["chat"]["id"],
                        "text": "Добро пожаловать! Открывай актуальный каталог 👇",
                        "reply_markup": json.dumps(keyboard, ensure_ascii=False),
                    })
        except Exception as e:
            print(f"[bot] ошибка polling: {e}")
            time.sleep(5)


if __name__ == "__main__":
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"Сервер запущен на http://localhost:{PORT}")
    print("Админ-режим: открой index.html?admin=" + ADMIN_KEY)
    if BOT_TOKEN:
        threading.Thread(target=bot_poll_loop, daemon=True).start()
        print("Telegram deep-link бот активен")
    else:
        print("BOT_TOKEN не задан — deep-link бот выключен")
    server.serve_forever()