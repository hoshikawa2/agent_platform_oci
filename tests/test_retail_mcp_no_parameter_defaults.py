"""Regression for missing business inputs in the demo Retail MCP."""
import unittest
from pathlib import Path

import yaml
from fastapi.testclient import TestClient

# The installed official mcp package has the same top-level name as the
# repository directory. Load the demo modules by file path under a test-only package.
import importlib
import sys
import types

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "_retail_demo_no_defaults"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "mcp/servers/retail_mcp_server")]
sys.modules[PACKAGE] = package
legacy = importlib.import_module(PACKAGE + ".main")
native = importlib.import_module(PACKAGE + ".main_fastmcp")

TOOLS = (
    "consultar_pedido", "consultar_entrega", "validar_cancelamento_pedido",
    "cancelar_pedido", "solicitar_troca", "solicitar_devolucao",
)
NATIVE_TOOLS = tuple(t for t in TOOLS if t != "validar_cancelamento_pedido")
REASON_TOOLS = {"solicitar_troca", "solicitar_devolucao"}

class RetailParameterDefaultsTest(unittest.TestCase):
    def test_legacy_missing_order_id(self):
        client = TestClient(legacy.app)
        for tool in TOOLS:
            for args in ({}, {"order_id": None}, {"order_id": ""}, {"order_id": "  "}, {"customer_id": "CLIENTE-987"}):
                with self.subTest(tool=tool, args=args):
                    response = client.post("/mcp/tools/call", json={"tool_name": tool, "arguments": {**args, "reason": "teste"}})
                    self.assertEqual(response.status_code, 200)
                    data = response.json()
                    self.assertFalse(data["ok"])
                    self.assertIn("order_id", data["metadata"]["missing_parameters"])
                    self.assertNotIn("result", data)
    def test_legacy_explicit_order_id(self):
        client = TestClient(legacy.app)
        for tool in TOOLS:
            for order_id in ("PED-8347", "PED-3003", "PED-1001"):
                with self.subTest(tool=tool, order_id=order_id):
                    result = client.post("/mcp/tools/call", json={"tool_name": tool, "arguments": {"order_id": order_id, "reason": "defeito"}}).json()
                    self.assertTrue(result["ok"])
                    self.assertEqual(result["result"]["order_id"], order_id)
        result = client.post("/mcp/tools/call", json={"tool_name": "consultar_pedido", "arguments": {"order_id": "PED-8347"}}).json()
        self.assertIsNone(result["result"]["customer_id"])
    def test_legacy_missing_reason(self):
        client = TestClient(legacy.app)
        for tool in REASON_TOOLS:
            for reason in (None, "", "  "):
                result = client.post("/mcp/tools/call", json={"tool_name": tool, "arguments": {"order_id": "PED-8347", "reason": reason}}).json()
                self.assertFalse(result["ok"])
                self.assertEqual(result["metadata"]["missing_parameters"], ["reason"])
    def test_native_missing_order_id(self):
        for tool in NATIVE_TOOLS:
            for value in (None, "", "  "):
                with self.subTest(tool=tool, value=value):
                    args = {"order_id": value}
                    if tool in REASON_TOOLS: args["reason"] = "defeito"
                    with self.assertRaisesRegex(ValueError, "order_id"):
                        getattr(native, tool)(**args)
    def test_native_explicit_order_id(self):
        for tool in NATIVE_TOOLS:
            for order_id in ("PED-8347", "PED-3003", "PED-1001"):
                with self.subTest(tool=tool, order_id=order_id):
                    args = {"order_id": order_id}
                    if tool in REASON_TOOLS: args["reason"] = "defeito"
                    self.assertEqual(getattr(native, tool)(**args)["order_id"], order_id)
        self.assertIsNone(native.consultar_pedido(order_id="PED-8347")["customer_id"])
    def test_native_missing_reason(self):
        for tool in REASON_TOOLS:
            for value in (None, "", "  "):
                with self.assertRaisesRegex(ValueError, "reason"):
                    getattr(native, tool)(order_id="PED-8347", reason=value)
    def test_template_no_reason_default(self):
        path = Path(__file__).resolve().parents[1] / "templates/agent_template_backend/config/mcp_parameter_mapping.yaml"
        tools = yaml.safe_load(path.read_text(encoding="utf-8"))["mcp_parameter_mapping"]["tools"]
        for tool in REASON_TOOLS:
            self.assertNotIn("reason", tools[tool].get("defaults", {}))

if __name__ == "__main__":
    unittest.main()
