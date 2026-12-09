import json
import subprocess
import unittest
from unittest.mock import patch

import upl_build
from profile_reads import TimedReader


class ListenerTests(unittest.TestCase):
    def response(self, payload):
        return subprocess.CompletedProcess([], 0, json.dumps(payload), "")

    def test_expected_service_single_and_list(self):
        path = upl_build.os.path.join(upl_build.PCSUITE, "AACommServer.exe")
        for payload in ({"pid": 123, "path": path}, [{"pid": 123, "path": path}]):
            with self.subTest(payload=payload), patch("subprocess.run", return_value=self.response(payload)):
                self.assertEqual(upl_build.verify_server_listener()[0]["pid"], 123)

    def test_wrong_or_unknown_service_rejected(self):
        for payload in ({"pid": 1, "path": r"C:\other\AACommServer.exe"},
                        {"pid": 1, "path": None}, []):
            with self.subTest(payload=payload), patch("subprocess.run", return_value=self.response(payload)):
                with self.assertRaises(RuntimeError):
                    upl_build.verify_server_listener()

    def test_failure_to_inspect_is_reported(self):
        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("powershell", 10)):
            with self.assertRaisesRegex(RuntimeError, "无法核实"):
                upl_build.verify_server_listener()


class TimedReaderTests(unittest.TestCase):
    def test_records_error_and_propagates(self):
        class BadLink:
            def rd(self, key):
                raise TimeoutError("timed out")
        data = []
        reader = TimedReader(BadLink(), data, 0)
        with self.assertRaises(TimeoutError):
            reader.rd("APos")
        self.assertEqual((data[0][1], data[0][4]), ("APos", "exception"))


if __name__ == "__main__":
    unittest.main()
