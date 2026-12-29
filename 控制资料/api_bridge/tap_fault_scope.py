"""AGD200 scope 1 diagnostics. No connection, axis command or fault reset on import.
The disabled checkout observes an existing 1019 level. It cannot replay a past event.
"""
import csv
import json
import time
from pathlib import Path

CHANNELS = dict(zip(
    "APos APosRef APosErr AVel[1] AVel[2] AVelRef ACurrRef AMotorCurr AMotorOn AConFlt".split(),
    [2,24,18,65541,131077,25,26,8,130,31]))
SETUP = {f"ARecParamA[{i}]": value for i,value in enumerate(CHANNELS.values(),1)}
SETUP.update({"ARecLength[1]":1600,"ARecGap[1]":1,"ARecTrigMask[1]":-1,
              "ARecTrigSrc[1]":31,"ARecTrigVal[1]":1019,"ARecTrigTyp[1]":2,
              "ARecTrigPos[1]":75})
STAT = "ARecStat[1]"


def read(link,key):
    return int(link.rd(key).strip())


def check_idle(link, fault=1019):
    for k,v in [("AMotorOn",0),("AMotionStat",0),("AConFlt",fault),
                ("AGenData[100]",7105),("AGenData[102]",0)]:
        if read(link,k)!=v:
            raise RuntimeError(f"停机诊断条件不符 {k}")


def command(link,c):
    if c not in ("ARecStart[1]","ARecStop[1]"):
        key,sep,value=c.partition("=")
        if not sep or key not in SETUP or str(int(value))!=value:
            raise ValueError(c)
    reply=link.wr(c).strip()
    if 'ERR' in reply.upper():
        raise RuntimeError((c,reply))


def put(link,k,v):
    command(link,f"{k}={v}")
    if read(link,k)!=v:
        raise RuntimeError(f"录波参数回读失败 {k}")


def upload(link,folder):
    """Only upload completed scope data. Never arm or start the motor."""
    folder=Path(folder)
    if read(link,STAT)!=4:
        raise RuntimeError("没有完整波形")
    cls=link._AA.GetType("AAComm.Extensions.RecData.AACommDataRecManagerSync")
    manager=link._System.Activator.CreateInstance(cls)
    data,err=manager.UploadRecData(link.api,"")
    if data is None:
        raise RuntimeError(f"录波上传失败 {err}")
    meta={k:int(getattr(data,k)) for k in ("RecGap","RecLength","ControllerSampleRate",
           "IndexOfFirstElement","IndexOfTriggerLocation","IndexOfLastElement")}
    vectors=list(data.VectorsData)
    names=[str(v.Parameter) for v in vectors]
    times=list(data.RecTimeSec)
    values=[list(v.Values) for v in vectors]
    meta.update(channels=names,points=list(map(len,values)),time_count=len(times),message=str(err))
    (folder/'scope_header.json').write_text(json.dumps(meta,indent=2),encoding="utf-8")
    if not times or not values or any(len(v)!=len(times) for v in values):
        raise ValueError(meta)
    with (folder/'scope.csv').open("x",encoding="utf-8-sig",newline="") as stream:
        w=csv.writer(stream)
        w.writerow(["t_s",*names])
        w.writerows(zip(times,*values))
    return meta


def disabled_checkout(link,folder):
    """Exercise the recorder only if empty. Restore all temporary settings."""
    folder=Path(folder)
    return _configure(link, folder, checkout=True)


def arm_empty_scope(link,folder):
    """For an independently cleared, disabled device only. Never clears faults.
    Leaves an empty scope waiting for a new 1019. No servo operation.
    Caller owns the connection. Upload only AFTER the drive has stopped.
    """
    return _configure(link,Path(folder),checkout=False)


def _configure(link,folder,*,checkout):
    fault=1019 if checkout else 0
    armed=False
    check_idle(link,fault)
    if read(link,STAT)!=0:
        raise RuntimeError("录波器有记录或已占用，禁止覆盖")
    info=link.api.IdentityContainer
    if (info.CurrentLoopSampleRate!=16384 or info.MaxDataRecordingPoints<16000
            or info.MaxNumOfRecVectors<10 or info.ProductType!=5):
        raise ValueError("设备或录波容量不符")
    for key,code in CHANNELS.items():
        if link.api.GetCanDescriptionFromParameter(key)!=code:
            raise ValueError(key)
    for key in [f"ARecParamA[{i}]" for i in range(11,21)]+["ARecTrigTyp[2]","ARecTrigTyp[3]"]:
        if read(link,key)!=0:
            raise RuntimeError(f"其他通道或触发条件已配置 {key}")
    old={k:read(link,k) for k in SETUP}
    log={"mode":"disabled_existing_1019_level_test" if checkout else "armed_for_new_fault","before":old,"temporary":SETUP}
    log_path=folder/"scope_setup.json"
    with log_path.open("x",encoding="utf-8") as f:
        json.dump(log,f,indent=2)
    changed=[]
    requested=False
    try:
        for key,value in SETUP.items():
            if old[key]!=value:
                changed.append(key)
                put(link,key,value)
        check_idle(link,fault)
        if read(link,STAT)!=0:
            raise RuntimeError("录波状态变化")
        requested=True
        command(link,"ARecStart[1]")
        states=log["states"]=[]
        until=time.monotonic()+2
        while time.monotonic()<until:
            state=read(link,STAT)
            if not states or state!=states[-1]:
                states.append(state)
            if not checkout and state==2:
                check_idle(link,0)
                armed=True
                return {"status":"waiting_for_new_1019"}
            if state==4:
                if not checkout:
                    raise RuntimeError("录波意外结束，保留缓冲区")
                break
            time.sleep(.005)
        else:
            raise TimeoutError(states)
        check_idle(link,fault)
        return upload(link,folder)
    finally:
        errors=[]
        if requested and not armed:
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
        if armed and (errors or read(link,STAT)!=2):
            errors.append("未确认录波等待状态")
        log["errors"]=errors
        log["after"]={k:read(link,k) for k in old}
        log["restored"]=log["after"]==old and not errors
        (folder/"scope_result.json").write_text(json.dumps(log,indent=2),encoding="utf-8")
        if not log["restored"]:
            raise RuntimeError(("录波设置未确认恢复",errors))
        check_idle(link,fault)
