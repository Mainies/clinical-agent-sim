from pathlib import Path
import tempfile
import unittest

from clinical_sim.api_smoke import Client, field_matches


class ApiChecksTests(unittest.TestCase):
    def test_xhtml_reserialization_allowed_but_content_change_rejected(self):
        expected = {"status": "generated", "div": '<div xmlns="http://www.w3.org/1999/xhtml"><p>Patient&#x27;s result</p></div>'}
        actual = {"status": "generated", "div": '<div xmlns="http://www.w3.org/1999/xhtml"><p>Patient\'s result</p></div>'}
        self.assertTrue(field_matches("text", expected, actual))
        actual["div"] = actual["div"].replace("result", "different result")
        self.assertFalse(field_matches("text", expected, actual))
        self.assertFalse(field_matches("valueString", "not detected", "detected"))

    def test_nonlocal_server_and_cross_origin_links_rejected_before_io(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                Client("https://example.com/fhir", Path(tmp) / "remote")
            client = Client("http://127.0.0.1:8088/fhir", Path(tmp) / "local")
            for path in ("http://example.com/fhir/Patient", "http://127.0.0.1:8088/private"):
                with self.assertRaises(ValueError):
                    client.request("GET", path)


if __name__ == "__main__":
    unittest.main()
