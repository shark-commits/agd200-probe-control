import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import tap_fault_scope as scope


class Fake:
    def __init__(self):
        identity=SimpleNamespace(CurrentLoopSampleRate=16384,MaxDataRecordingPoints=16500,
                                 MaxNumOfRecVectors=20,ProductType=5)
        self.api=SimpleNamespace(IdentityContainer=identity,GetCanDescriptionFromParameter=scope.CHANNELS.get)
        self.values={"AConFlt":1019,"AGenData[100]":7105,"ARecGap[1]":1,"ARecLength[1]":500}
        self.commands=[]

    def rd(self,k):
        return str(self.values.get(k,0))

    def wr(self,cmd):
        if not cmd.startswith("ARec"):
            raise AssertionError(cmd)
        self.commands.append(cmd)
        if cmd=="ARecStart[1]":
            self.values[scope.STAT]=4 if self.values["AConFlt"] else 2
        else:
            key,value=cmd.split("=")
            self.values[key]=int(value)
        return "OK"


class TestScope(unittest.TestCase):
    def setUp(self):
        self.l=Fake()
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder=Path(temp.name)

    def test_reject_motion_commands(self):
        for cmd in ("AMotorOn=1","AMaxVel=300000","ABegin","AClearErr","ARecLength[1]=1\nABegin"):
            with self.assertRaises(ValueError):
                scope.command(self.l,cmd)
        self.assertFalse(self.l.commands)

    def test_upload_exception_still_restores(self):
        with patch.object(scope,"upload",side_effect=RuntimeError("upload failure")):
            with self.assertRaisesRegex(RuntimeError,"upload failure"):
                scope.disabled_checkout(self.l,self.folder)
        self.assertTrue(json.loads((self.folder/"scope_result.json").read_text())["restored"])

    def test_no_overwrite(self):
        for status in range(1,7):
            self.l.values[scope.STAT]=status
            with self.assertRaises(RuntimeError):
                scope.disabled_checkout(self.l,self.folder)
        self.assertFalse(self.l.commands)

    def test_never_arm_on_existing_fault(self):
        with self.assertRaises(RuntimeError):
            scope.arm_empty_scope(self.l,self.folder)
        self.assertFalse(self.l.commands)

    def test_wait_without_moving(self):
        self.l.values["AConFlt"]=0
        self.assertEqual(scope.arm_empty_scope(self.l,self.folder)["status"],"waiting_for_new_1019")
        self.assertEqual(self.l.values[scope.STAT],2)
        self.assertEqual(self.l.values["ARecLength[1]"],500)

    def test_reject_enabled(self):
        self.l.values["AMotorOn"]=1
        with self.assertRaises(RuntimeError):
            scope.disabled_checkout(self.l,self.folder)
        self.assertFalse(self.l.commands)
