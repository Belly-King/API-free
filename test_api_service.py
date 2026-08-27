import json
import tempfile
import unittest
from unittest.mock import patch

from api_service import APINodeRouter, NodeRepository


class FakeResponse:
    def __init__(self, body: bytes, status: int = 200, content_type: str = "application/json"):
        self._body = body
        self._status = status
        self.headers = {"Content-Type": content_type}

    def read(self):
        return self._body

    def getcode(self):
        return self._status

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class NodeRepositoryTests(unittest.TestCase):
    def test_selects_highest_weight_enabled_node(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = NodeRepository(f"{tmp}/nodes.db")
            repo.add_node({"name": "n1", "base_url": "https://node1.example.com", "weight": 1})
            repo.add_node({"name": "n2", "base_url": "https://node2.example.com", "weight": 3})
            repo.add_node({"name": "n3", "base_url": "https://node3.example.com", "weight": 5, "enabled": False})

            selected = repo.select_node()
            self.assertEqual(selected.name, "n2")

    def test_rejects_invalid_base_url(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = NodeRepository(f"{tmp}/nodes.db")
            with self.assertRaises(ValueError):
                repo.add_node({"name": "n1", "base_url": "file:///tmp"})


class APINodeRouterTests(unittest.TestCase):
    def test_forwards_request_with_node_api_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = NodeRepository(f"{tmp}/nodes.db")
            repo.add_node(
                {
                    "name": "gateway",
                    "base_url": "https://api.gateway.test",
                    "api_key": "secret-token",
                    "weight": 2,
                }
            )
            router = APINodeRouter(repo)

            with patch("api_service.urlopen", return_value=FakeResponse(json.dumps({"ok": True}).encode("utf-8"))) as mock_urlopen:
                status, headers, body, metadata = router.forward(
                    {
                        "tool_path": "/v1/run",
                        "method": "POST",
                        "body": {"model": "demo"},
                    }
                )

            sent_request = mock_urlopen.call_args.args[0]
            self.assertEqual(status, 200)
            self.assertEqual(headers["Content-Type"], "application/json")
            self.assertEqual(body["ok"], True)
            self.assertEqual(metadata["node"]["name"], "gateway")
            self.assertEqual(sent_request.get_full_url(), "https://api.gateway.test/v1/run")
            self.assertTrue(sent_request.get_header("Authorization").startswith("Bearer "))


if __name__ == "__main__":
    unittest.main()
