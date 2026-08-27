#!/usr/bin/env python3
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen


@dataclass
class Node:
    id: int
    name: str
    base_url: str
    api_key: Optional[str]
    enabled: bool
    weight: int
    created_at: str


class NodeRepository:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._initialize()

    def _initialize(self) -> None:
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS nodes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE,
                    base_url TEXT NOT NULL,
                    api_key TEXT,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    weight INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def add_node(self, payload: Dict[str, Any]) -> Node:
        name = str(payload.get("name", "")).strip()
        base_url = str(payload.get("base_url", "")).strip()
        api_key = payload.get("api_key")
        enabled = bool(payload.get("enabled", True))
        weight = int(payload.get("weight", 1))

        if not name:
            raise ValueError("name is required")
        if not self._is_valid_base_url(base_url):
            raise ValueError("base_url must be a valid http/https url")
        if weight < 1:
            raise ValueError("weight must be >= 1")

        created_at = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO nodes (name, base_url, api_key, enabled, weight, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (name, base_url.rstrip("/"), api_key, int(enabled), weight, created_at),
            )
            node_id = int(cur.lastrowid)
        return self.get_node(node_id)

    def list_nodes(self) -> List[Node]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, name, base_url, api_key, enabled, weight, created_at FROM nodes ORDER BY id"
            ).fetchall()
        return [self._row_to_node(row) for row in rows]

    def get_node(self, node_id: int) -> Node:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, name, base_url, api_key, enabled, weight, created_at FROM nodes WHERE id = ?",
                (node_id,),
            ).fetchone()
        if row is None:
            raise LookupError("node not found")
        return self._row_to_node(row)

    def update_node(self, node_id: int, payload: Dict[str, Any]) -> Node:
        node = self.get_node(node_id)

        base_url = payload.get("base_url", node.base_url)
        if base_url is None:
            base_url = node.base_url
        base_url = str(base_url).strip()
        if not self._is_valid_base_url(base_url):
            raise ValueError("base_url must be a valid http/https url")

        api_key = payload["api_key"] if "api_key" in payload else node.api_key
        enabled = bool(payload.get("enabled", node.enabled))
        weight = int(payload.get("weight", node.weight))
        if weight < 1:
            raise ValueError("weight must be >= 1")

        with self._connect() as conn:
            conn.execute(
                """
                UPDATE nodes
                SET base_url = ?, api_key = ?, enabled = ?, weight = ?
                WHERE id = ?
                """,
                (base_url.rstrip("/"), api_key, int(enabled), weight, node_id),
            )

        return self.get_node(node_id)

    def select_node(self, node_id: Optional[int] = None) -> Node:
        if node_id is not None:
            node = self.get_node(node_id)
            if not node.enabled:
                raise LookupError("requested node is disabled")
            return node

        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT id, name, base_url, api_key, enabled, weight, created_at
                FROM nodes
                WHERE enabled = 1
                ORDER BY weight DESC, id ASC
                LIMIT 1
                """
            ).fetchone()

        if row is None:
            raise LookupError("no enabled node available")

        return self._row_to_node(row)

    @staticmethod
    def _row_to_node(row: sqlite3.Row) -> Node:
        return Node(
            id=int(row["id"]),
            name=str(row["name"]),
            base_url=str(row["base_url"]),
            api_key=row["api_key"],
            enabled=bool(row["enabled"]),
            weight=int(row["weight"]),
            created_at=str(row["created_at"]),
        )

    @staticmethod
    def _is_valid_base_url(url: str) -> bool:
        parsed = urlparse(url)
        return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


class APINodeRouter:
    def __init__(self, repository: NodeRepository):
        self.repository = repository

    def forward(self, payload: Dict[str, Any]) -> Tuple[int, Dict[str, str], Any, Dict[str, Any]]:
        path = str(payload.get("tool_path", "")).strip()
        if not path:
            raise ValueError("tool_path is required")

        method = str(payload.get("method", "POST")).upper()
        if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
            raise ValueError("unsupported method")

        body = payload.get("body")
        headers = dict(payload.get("headers") or {})
        requested_node_id = payload.get("node_id")
        node_id = int(requested_node_id) if requested_node_id is not None else None

        node = self.repository.select_node(node_id=node_id)
        target_url = f"{node.base_url.rstrip('/')}/{path.lstrip('/')}"

        outgoing_headers = {
            k: v
            for k, v in headers.items()
            if str(k).lower() not in {"host", "content-length"}
        }

        if node.api_key and "authorization" not in {str(k).lower() for k in outgoing_headers}:
            outgoing_headers["Authorization"] = "Bearer " + str(node.api_key)

        data: Optional[bytes]
        if body is None:
            data = None
        else:
            data = json.dumps(body).encode("utf-8")
            outgoing_headers.setdefault("Content-Type", "application/json")

        request = Request(target_url, method=method, headers=outgoing_headers, data=data)

        try:
            with urlopen(request, timeout=30) as response:
                raw_body = response.read()
                status = int(response.getcode())
                response_headers = {
                    "Content-Type": response.headers.get("Content-Type", "application/octet-stream")
                }
        except HTTPError as err:
            raw_body = err.read()
            status = int(err.code)
            response_headers = {
                "Content-Type": err.headers.get("Content-Type", "application/octet-stream")
            }
        except URLError as err:
            raise ConnectionError(f"failed to contact node '{node.name}': {err.reason}") from err

        parsed_body: Any
        try:
            parsed_body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
        except json.JSONDecodeError:
            parsed_body = {"raw": raw_body.decode("utf-8", errors="replace")}

        metadata = {
            "node": {
                "id": node.id,
                "name": node.name,
                "base_url": node.base_url,
            },
            "target_url": target_url,
        }
        return status, response_headers, parsed_body, metadata


class APIRequestHandler(BaseHTTPRequestHandler):
    repository: NodeRepository
    router: APINodeRouter

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/health":
            self._write_json(200, {"status": "ok"})
            return

        if self.path == "/nodes":
            nodes = [self._serialize_node(node) for node in self.repository.list_nodes()]
            self._write_json(200, {"nodes": nodes})
            return

        self._write_json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if self.path == "/nodes":
            payload = self._read_json_body()
            if payload is None:
                return
            self._run_safely(lambda: self._write_json(201, self._serialize_node(self.repository.add_node(payload))))
            return

        if self.path == "/route":
            payload = self._read_json_body()
            if payload is None:
                return
            self._run_safely(self._route_request, payload)
            return

        self._write_json(404, {"error": "not found"})

    def do_PATCH(self) -> None:  # noqa: N802
        if not self.path.startswith("/nodes/"):
            self._write_json(404, {"error": "not found"})
            return

        try:
            node_id = int(self.path.split("/")[-1])
        except ValueError:
            self._write_json(400, {"error": "invalid node id"})
            return

        payload = self._read_json_body()
        if payload is None:
            return

        self._run_safely(lambda: self._write_json(200, self._serialize_node(self.repository.update_node(node_id, payload))))

    def _route_request(self, payload: Dict[str, Any]) -> None:
        status, headers, body, metadata = self.router.forward(payload)
        self._write_json(status, {"metadata": metadata, "data": body}, extra_headers=headers)

    def _run_safely(self, func, *args) -> None:
        try:
            func(*args)
        except ValueError as err:
            self._write_json(400, {"error": str(err)})
        except LookupError as err:
            self._write_json(404, {"error": str(err)})
        except ConnectionError as err:
            self._write_json(502, {"error": str(err)})

    def _read_json_body(self) -> Optional[Dict[str, Any]]:
        content_length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(content_length) if content_length > 0 else b""
        if not raw:
            return {}
        try:
            payload = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError:
            self._write_json(400, {"error": "invalid json body"})
            return None
        if not isinstance(payload, dict):
            self._write_json(400, {"error": "json body must be an object"})
            return None
        return payload

    def _write_json(self, status: int, payload: Dict[str, Any], extra_headers: Optional[Dict[str, str]] = None) -> None:
        encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        if extra_headers:
            for key, value in extra_headers.items():
                if key.lower() not in {"content-length", "transfer-encoding"}:
                    self.send_header(key, value)
        self.end_headers()
        self.wfile.write(encoded)

    @staticmethod
    def _serialize_node(node: Node) -> Dict[str, Any]:
        return {
            "id": node.id,
            "name": node.name,
            "base_url": node.base_url,
            "has_api_key": bool(node.api_key),
            "enabled": node.enabled,
            "weight": node.weight,
            "created_at": node.created_at,
        }


def create_server(host: str = "127.0.0.1", port: int = 8080, db_path: str = "./data/nodes.db") -> ThreadingHTTPServer:
    repository = NodeRepository(db_path)
    APIRequestHandler.repository = repository
    APIRequestHandler.router = APINodeRouter(repository)
    return ThreadingHTTPServer((host, port), APIRequestHandler)


def main() -> None:
    server = create_server()
    print("API node router listening on http://127.0.0.1:8080")
    server.serve_forever()


if __name__ == "__main__":
    main()
