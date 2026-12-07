"""Connection lifecycle regressions. These tests never access hardware."""
from contextlib import nullcontext
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import agito_bridge as bridge


class ConnectionTests(unittest.TestCase):
    def setUp(self):
        self.controller = Mock()
        self.api = Mock()
        self.api.Initialize.return_value = self.controller
        self.api.Connect.return_value = True
        self.api.Disconnect.return_value = True
        self.axis = SimpleNamespace(A="A")
        self.kind = SimpleNamespace(AGD200=5)
        self.patches = [
            patch.object(bridge, "connection_guard", side_effect=nullcontext),
            patch.object(bridge, "load_api", return_value=(self.api, self.kind, self.axis)),
            patch.object(bridge, "start_comm_server", return_value="matched-server.exe"),
            patch.object(bridge, "comm_server_listening", return_value=True),
            patch.object(bridge, "kill_comm_server"),
            patch.dict(bridge.os.environ, {"AGITO_KEEP_SERVER": "0"}),
        ]
        for patcher in self.patches:
            patcher.start()
        self.addCleanup(self.stop_patches)

    def stop_patches(self):
        for patcher in reversed(self.patches):
            patcher.stop()

    def test_owned_service_disconnects_and_shuts_down_with_controller(self):
        with bridge.session("172.1.1.101") as (_, _, _, ctl, ok):
            self.assertTrue(ok)
            self.assertIs(ctl, self.controller)
        self.api.Disconnect.assert_called_once_with(self.controller)
        self.api.Shutdown.assert_called_once_with(self.controller)

    def test_shared_service_is_not_shut_down(self):
        bridge.start_comm_server.return_value = "already-running"
        with bridge.session("172.1.1.101"):
            pass
        self.api.Disconnect.assert_called_once()
        self.api.Shutdown.assert_not_called()

    def test_connect_failure_makes_one_attempt_without_killing_service(self):
        self.api.Connect.return_value = False
        with bridge.session("172.1.1.101") as record:
            self.assertFalse(record[-1])
        self.api.Connect.assert_called_once_with(self.controller, "172.1.1.101", False, False)
        self.api.Disconnect.assert_not_called()
        self.api.Shutdown.assert_called_once_with(self.controller)
        bridge.kill_comm_server.assert_not_called()

    def test_body_exception_still_releases(self):
        with self.assertRaisesRegex(RuntimeError, "body"):
            with bridge.session("172.1.1.101"):
                raise RuntimeError("body")
        self.api.Disconnect.assert_called_once()
        self.api.Shutdown.assert_called_once_with(self.controller)
        self.assertIsNone(bridge._ACTIVE["api"])

    def test_nested_session_reuses_connection(self):
        with bridge.session("172.1.1.101") as first:
            with bridge.session("172.1.1.101") as second:
                self.assertIs(first[3], second[3])
            self.api.Disconnect.assert_not_called()
        self.api.Initialize.assert_called_once()
        self.api.Connect.assert_called_once()
        self.api.Disconnect.assert_called_once()

    def test_connect_exception_cleans_up_owned_service(self):
        self.api.Connect.side_effect = RuntimeError("transport")
        with self.assertRaisesRegex(RuntimeError, "transport"):
            with bridge.session("172.1.1.101"):
                pass
        self.api.Shutdown.assert_called_once_with(self.controller)

    def test_shutdown_error_is_visible(self):
        self.api.Shutdown.side_effect = RuntimeError("cleanup")
        with self.assertRaisesRegex(RuntimeError, "cleanup"):
            with bridge.session("172.1.1.101"):
                pass
        self.assertIsNone(bridge._ACTIVE["api"])

    def test_same_version_server_precedes_pcsuite_server(self):
        import os
        expected = os.path.join(bridge.DLL_DIR, "AACommServer.exe")
        self.assertEqual(bridge.SERVER_CANDIDATES[1], expected)


class HomingCleanupTests(unittest.TestCase):
    def test_failure_restores_limits_and_speed_without_enabling(self):
        with (
            patch.object(bridge, "action", return_value=(True, "OK")) as action,
            patch.object(bridge, "read_value", side_effect=lambda a, c, key: {
                "value": {"ARevPLim": -112500, "AFwdPLim": 60,
                          "AMaxVel": 200000, "AMotionStat": 0}[key]}),
        ):
            result = bridge.restore_homing_protection(None, None, -112500, 60, 200000)
        self.assertTrue(result["verified"])
        commands = [call.args[2] for call in action.call_args_list]
        self.assertEqual(commands, ["AHomingOn=0", "AStop", "ARevPLim=-112500",
                                    "AFwdPLim=60", "AMaxVel=200000"])

    def test_restore_failure_is_reported_and_remaining_parameters_attempted(self):
        with (
            patch.object(bridge, "action", side_effect=[
                (True, "OK"), (True, "OK"), (False, "ERR"), (True, "OK"), (True, "OK")
            ]) as action,
            patch.object(bridge, "read_value", return_value={"value": None}),
        ):
            result = bridge.restore_homing_protection(None, None, -112500, 60, 200000)
        self.assertFalse(result["verified"])
        self.assertEqual(action.call_count, 5)
        self.assertTrue(result["failures"])



if __name__ == "__main__":
    unittest.main()
