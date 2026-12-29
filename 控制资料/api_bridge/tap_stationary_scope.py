"""Capture a non-zero raw velocity sample on a disabled drive with fault 1019.
No connection on import. No writes outside recorder 1. Never overwrite a
completed trace unless a fresh export matches the independently archived one.
"""
import csv
import json
import time
from pathlib import Path
from tap_fault_scope import CHANNELS, SETUP, STAT, check_idle, read, command, put, upload


def idle(link):
    check_idle(link)
    if abs(read(link,"APos"))>10 or read(link,"AVelRef")!=0:
        raise RuntimeError("静止复测条件改变")


def match_archive(old, fresh):
    def load(p):
        h=json.loads((p/"scope_header.json").read_text(encoding="utf8"))
        with (p/"scope.csv").open(encoding="utf-8-sig") as stream:
            r=csv.DictReader(stream)
            if r.fieldnames!=["t_s",*CHANNELS]:
                raise ValueError("归档通道不匹配")
            rows=[tuple(float(x) for x in row.values()) for row in r]
        if len(rows)!=1600 or h["RecLength"]!=1600 or h["channels"]!=list(CHANNELS):
            raise ValueError("归档长度或通道不匹配")
        if any(row[-2:]!=(0.,1019.) for row in rows):
            raise ValueError("保留非静止录波")
        return h, rows
    if old.resolve()==fresh.resolve() or load(old)!=load(fresh):
        raise RuntimeError("录波与归档不一致，禁止覆盖")


def capture(link, folder, archive):
    folder=Path(folder)
    folder.mkdir(exist_ok=False)
    idle(link)
    info=link.api.IdentityContainer
    if (info.ProductType!=5 or info.CurrentLoopSampleRate!=16384 or
            info.MaxDataRecordingPoints<16000 or info.MaxNumOfRecVectors<10):
        raise RuntimeError("录波能力不符")
    if read(link,STAT)!=4:
        raise RuntimeError("需要已归档的静止检查波形")
    backup=folder/"original"
    backup.mkdir()
    upload(link,backup)
    match_archive(Path(archive),backup)
    for k,v in CHANNELS.items():
        if link.api.GetCanDescriptionFromParameter(k)!=v:
            raise RuntimeError(k)
    for k in [f"ARecParamA[{i}]" for i in range(11,21)]+["ARecTrigTyp[2]","ARecTrigTyp[3]"]:
        if read(link,k)!=0:
            raise RuntimeError(k)
    cfg=dict(SETUP)
    cfg.update({"ARecTrigTyp[1]":3,"ARecTrigSrc[1]":CHANNELS["AVel[2]"],
                "ARecTrigVal[1]":0,"ARecTrigPos[1]":50})
    old={k:read(link,k) for k in cfg}
    if old!=json.loads((Path(archive)/"scope_result.json").read_text(encoding="utf8"))["after"]:
        raise RuntimeError("录波参数已变，不覆盖")
    log={"before":old,"temporary":cfg,"states":[]}
    (folder/"plan.json").write_text(json.dumps(log,indent=2),encoding="utf8")
    changed=[]
    requested=False
    try:
        for k,v in cfg.items():
            if old[k]!=v:
                changed.append(k)
                put(link,k,v)
        idle(link)
        if read(link,STAT)!=4:
            raise RuntimeError("状态改变")
        requested=True
        command(link,"ARecStart[1]")
        until=time.monotonic()+25
        while time.monotonic()<until:
            state=read(link,STAT)
            if not log["states"] or log["states"][-1]!=state:
                log["states"].append(state)
            if state==4 and any(x in (1,2,3) for x in log["states"]):
                break
            idle(link)
            time.sleep(.01)
        else:
            raise TimeoutError(log["states"])
        idle(link)
        header=upload(link,folder)
        if header["channels"]!=list(CHANNELS) or header["points"]!=[1600]*10 or header["ControllerSampleRate"]!=16384 or header["RecGap"]!=1:
            raise RuntimeError("录波通道或采样间隔不符")
        return header
    finally:
        errors=[]
        if requested:
            try:
                if read(link,STAT) in (1,2,3):
                    command(link,"ARecStop[1]")
            except Exception as exc:
                errors.append(str(exc))
        for k in reversed(changed):
            try:
                put(link,k,old[k])
            except Exception as exc:
                errors.append(str(exc))
        log["errors"]=errors
        log["after"]={k:read(link,k) for k in old}
        log["restored"]=not errors and old==log["after"]
        (folder/"result.json").write_text(json.dumps(log,indent=2),encoding="utf8")
        if not log["restored"]:
            raise RuntimeError("录波设置未确认恢复")
        idle(link)
