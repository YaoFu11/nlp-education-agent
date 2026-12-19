import json
import os
import re
import sqlite3
import threading
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .contracts import InvalidOutput
from .util import ROOT, digest, read_json, stable_json


class BudgetReached(RuntimeError):
    pass


class ServiceError(RuntimeError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def describe_http_error(error, key_env):
    details = {}
    try:
        payload = json.loads(error.read(4096))
        if isinstance(payload, dict):
            details = payload.get("error", payload)
        if not isinstance(details, dict):
            details = {}
    except (OSError, TypeError, ValueError):
        pass
    fields = (details.get("code") or details.get("type"), details.get("message"))
    secret = os.getenv(key_env)
    sanitized = []
    for value in fields:
        if isinstance(value, str):
            if secret:
                value = value.replace(secret, "[redacted]")
            sanitized.append(re.sub(r"sk-[a-zA-Z0-9_-]{8,}", "[redacted]", " ".join(value.split()))[:280])
    return ": ".join(sanitized)


def provider_config(name):
    providers = read_json(ROOT / "config" / "providers.json")
    if name not in providers:
        raise ValueError("Unknown provider: " + name)
    config = dict(providers[name])
    prefix = "DASHSCOPE" if name.startswith("dashscope") else "DEEPSEEK"
    config["base_url"] = os.getenv(prefix + "_BASE_URL", config["base_url"]).rstrip("/")
    parsed = urlsplit(config["base_url"])
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("An HTTPS API endpoint without credentials or query parameters is required")
    return config


class Ledger:
    def __init__(self, path, budget=None, scope=""):
        self.lock = threading.Lock()
        self.db = sqlite3.connect(Path(path), check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("CREATE TABLE IF NOT EXISTS requests (id INTEGER PRIMARY KEY, call_key TEXT, role TEXT, model TEXT, endpoint TEXT, status TEXT, currency TEXT, reserved REAL, charged REAL, prompt_tokens INTEGER, output_tokens INTEGER, request_json TEXT, response_json TEXT, message TEXT, timestamp REAL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS cache (call_key TEXT PRIMARY KEY, response_json TEXT)")
        self.db.commit()
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if "scope" not in {row[1] for row in self.db.execute("PRAGMA table_info(requests)")}:
                self.db.execute("ALTER TABLE requests ADD COLUMN scope TEXT NOT NULL DEFAULT ''")
        self.budget = budget
        self.scope = scope

    def lookup(self, key):
        with self.lock:
            row = self.db.execute("SELECT response_json FROM cache WHERE call_key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def start(self, key, role, config, request, reserved):
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            totals = dict(self.db.execute("SELECT currency, SUM(COALESCE(charged, reserved)) FROM requests GROUP BY currency"))
            if totals.keys() - {config["currency"]}:
                raise ServiceError("This ledger contains requests in a different currency")
            spend = totals.get(config["currency"], 0)
            if self.budget is None or spend + reserved > self.budget:
                raise BudgetReached(f"Budget limit reached before {role}: used or reserved {spend:.4f} {config['currency']}; next reserve {reserved:.4f}")
            result = self.db.execute(
                "INSERT INTO requests(call_key,role,model,endpoint,status,currency,reserved,request_json,timestamp,scope) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (key, role, config["model"], config["base_url"], "started", config["currency"], reserved, stable_json(request), time.time(), self.scope))
            return result.lastrowid

    def finish(self, rid, key, status, charge, usage, response, note=""):
        usage = usage or {}
        serialized = None if response is None else stable_json(response)
        with self.lock, self.db:
            self.db.execute(
                "UPDATE requests SET status=?, charged=?, prompt_tokens=?, output_tokens=?, response_json=?, message=? WHERE id=?",
                (status, charge, usage.get("prompt_tokens"), usage.get("completion_tokens"), serialized, note, rid))
            if status == "valid":
                self.db.execute("INSERT OR REPLACE INTO cache VALUES(?,?)", (key, serialized))

    def stats(self, cumulative=True):
        with self.lock:
            rows = self.db.execute(
                "SELECT role, model, status, currency, COUNT(*), SUM(COALESCE(charged, reserved)), SUM(prompt_tokens), SUM(output_tokens) FROM requests WHERE ? OR scope = ? GROUP BY role, model, status, currency",
                (cumulative, self.scope)).fetchall()
        return [{"role": row[0], "model": row[1], "status": row[2], "currency": row[3], "count": row[4],
                 "estimated_spend": round(row[5] or 0, 8), "input_tokens": row[6], "output_tokens": row[7]} for row in rows]

    def close(self):
        with self.lock:
            self.db.close()


class LiveClient:
    def __init__(self, ledger, generator, judge=None):
        self.ledger = ledger
        self.generator = generator
        self.judge = judge or generator
        if self.generator["currency"] != self.judge["currency"]:
            raise ValueError("Generator and judge must use the same budget currency")
        missing = {conf["key_env"] for conf in (self.generator, self.judge) if not os.getenv(conf["key_env"])}
        if missing:
            raise ServiceError("Missing API key environment variable(s): " + ", ".join(sorted(missing)))

    def models(self):
        return {"generator": self.generator["model"], "judge": self.judge["model"], "currency": self.generator["currency"]}

    def call(self, role, content, max_output, validator):
        config = self.judge if role in ("judge", "pair", "pair_targeted", "scene_review", "exercise_review") else self.generator
        system = (ROOT / "prompts" / (role + ".txt")).read_text(encoding="utf-8")
        request = dict(config["options"], model=config["model"], messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": stable_json(content)}
        ], response_format={"type": "json_object"}, max_tokens=max_output)
        key = digest([config["base_url"], role, request])
        cached = self.ledger.lookup(key)
        if cached is not None:
            return validator(cached)
        estimated_input = sum(len(msg["content"].encode("utf-8")) for msg in request["messages"]) + 512
        if estimated_input + max_output > config["max_request_tokens"]:
            raise InvalidOutput("Request is over the conservative context limit")
        reserved = self.price(config, estimated_input, max_output)
        last = None
        for attempt in range(3):
            rid = self.ledger.start(key, role, config, request, reserved)
            usage, charge, content_received = {}, None, None
            try:
                result = self.fetch(config, request)
                usage = result.get("usage") or {}
                if all(type(usage.get(k)) is int and usage[k] >= 0 for k in ("prompt_tokens", "completion_tokens")):
                    charge = self.price(config, usage["prompt_tokens"], usage["completion_tokens"])
                else:
                    usage = {}
                choice = result["choices"][0]
                content_received = choice["message"]["content"]
                if choice.get("finish_reason") not in (None, "stop") or not isinstance(content_received, str) or not content_received.strip():
                    raise InvalidOutput("Model response empty or truncated")
                obj = json.loads(content_received)
                if not isinstance(obj, dict):
                    raise InvalidOutput("Response was not a JSON object")
                validated = validator(obj)
                self.ledger.finish(rid, key, "valid", charge, usage, obj)
                return validated
            except HTTPError as exc:
                diagnostic = describe_http_error(exc, config["key_env"])
                self.ledger.finish(rid, key, "http_" + str(exc.code), 0.0 if exc.code in (400, 401, 402, 403, 404, 429) else None, {}, None, diagnostic)
                if exc.code not in (408, 429, 500, 502, 503, 504):
                    message = diagnostic or "Check credentials, billing, model and endpoint."
                    raise ServiceError(f"{config['model']} returned HTTP {exc.code} in {role}: {message}") from None
                retry_after = exc.headers.get("Retry-After", "")
                last = ServiceError(f"{config['model']} returned HTTP {exc.code} in {role}")
                if attempt < 2:
                    time.sleep(min(30, max(1, float(retry_after))) if retry_after.isdigit() else 2 ** attempt)
            except (URLError, TimeoutError, OSError) as exc:
                self.ledger.finish(rid, key, "network_error", None, {}, None, type(exc).__name__)
                last = ServiceError(f"Network failure calling {config['model']} for {role}")
                if attempt < 2:
                    time.sleep(2 ** attempt)
            except (ValueError, TypeError, KeyError, IndexError) as exc:
                self.ledger.finish(rid, key, "invalid", charge, usage, content_received, type(exc).__name__ + ": " + str(exc)[:300])
                last = InvalidOutput(f"{role}: invalid output after retry: {exc}")
        raise last

    @staticmethod
    def price(config, inputs, outputs):
        return (inputs * config["input_per_million"] + outputs * config["output_per_million"]) / 1_000_000

    @staticmethod
    def fetch(config, body):
        address = config["base_url"] + "/chat/completions"
        key = os.environ[config["key_env"]]
        request = Request(address, data=stable_json(body).encode("utf-8"),
                          headers={"Content-Type": "application/json", "Authorization": "Bearer " + key}, method="POST")
        with build_opener(NoRedirect()).open(request, timeout=90) as response:
            raw = response.read(2_000_001)
        if len(raw) > 2_000_000:
            raise InvalidOutput("Response exceeded the byte limit")
        return json.loads(raw)
