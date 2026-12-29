"""在本目录执行 python 离线复核.py 。只使用 CSV、JSON 以及 Matplotlib，不导入设备程序。"""
from pathlib import Path
import hashlib,json,csv,sys,re,statistics as st
dest=Path(__file__).resolve().parent
root=dest.parents[2]
data=root/'AGD200采集数据'
def read(p):return json.loads(p.read_text(encoding='utf-8-sig'))
def rows(p):
 with p.open(encoding='utf-8-sig') as f:return list(csv.DictReader(f))
def tag(p):return re.search(r'20261229_(\d{6})',str(p))[1]
paths=sorted([p for p in data.rglob('*.json') if '20261229_' in str(p.relative_to(data)) and tag(p)>='185500'],key=tag)
def path(t):return next(x for x in paths if tag(x)==str(t))
def events(t):
 p=path(t)
 return rows(p.parent/'events.csv' if p.parent!=data else p.with_suffix('.csv'))
def trace(t):
 p=path(t);return rows(p.parent/'trace.csv' if p.parent!=data else p.with_name(p.stem+'_trace.csv'))
def stats(x):return (len(x),min(x), round(st.mean(x),3),max(x),round(st.stdev(x),3) if len(x)>1 else None)
runs=[190811,191106,191137,191406,191520,192540,193656,194153,194356,194532,194717,195822,200027,200145]

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt


def write(name,items):
    with (dest/name).open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(items[0]))
        w.writeheader()
        w.writerows(items)

def span(xs):
    return max(xs)-min(xs) if xs else ''
def mean(xs):
    return round(st.mean(xs),4) if xs else ''
def clock(t):
    s=str(t)
    return ':'.join([s[:2],s[2:4],s[4:]])

points, groups, lifts=[],[],[]
for t in sorted(runs+[193607]):
    p=path(t)
    doc=read(p)
    assert not doc.get('synthetic')
    c=doc['config']
    a=events(t) if t!=193607 else []
    ok=[r for r in a if r['status']=='ok']
    if 'stats' in doc:
        assert len(ok)==doc['stats']['ok'] and len(a)==doc['stats']['attempted']
    if 'valid' in doc: assert (len(ok),len(a))==(doc['valid'],doc['attempted'])
    if t==193607: assert not (p.parent/'events.csv').exists()
    # 后七批每次单独运行一次，point 会重复为 1。按原始行序重建点号，组内用 seq 关联轨迹。
    q=p.parent/'trace.csv' if p.parent!=data else p.with_name(p.stem+'_trace.csv')
    frames=rows(q) if q.exists() else []
    seen=set()
    for j,r in enumerate(a,1):
        assert r['source']=='AGD200实机'
        seq=r['seq']
        if seq:
            assert seq not in seen
            seen.add(seq)
        trace_mv=[int(f['drop_mv']) for f in frames if seq and f['seq']==seq]
        dz=int(r['return_pos'])-int(r['start_pos']) if r['return_pos'] else ''
        za=json.loads(r['arm_window'] or '[]')
        stop=[x[1] for x in json.loads(r['stop_samples'] or '[]')]
        if stop and r['stop_range']: assert span(stop)==int(r['stop_range'])
        if r['status']=='ok': assert r['stop_confirmed']=='True' and dz!=''
        if r['fault_seq']: assert r['fault_seq']==seq
        sha=json.loads(r['local_source_sha256'] or '{}')
        points.append(dict(批次=clock(t),组内点号=j,原point=r['point'],seq=seq,状态=r['status'],
            起点=r['start_pos'],事件零点mV=r['zero_mv'],首次越阈位置=r['first_z_est'],首次压降mV=r['first_drop_mv'],
            确认位置=r['confirm_z_est'],峰值mV=r['peak_drop_mv'],主机轨迹压降最大mV=max(trace_mv,default=''),
            回位偏差counts=dz,停机确认=r['stop_confirmed'],停机窗极差=span(stop),ARM窗极差=span(za),
            点内用时s=r['point_elapsed_s'],故障=r['fault'],子码=r['fault_detail'],故障状态=r['fault_state'],
            锁存压降mV=r['fault_drop_mv'],原因=r['detail'],退出检查=r['cleanup'],
            本地UPL指纹=sha.get('probe_tap_7105.pup2',''),本地主机指纹=sha.get('probe_tap_7105.py',''),
            原始文件=str((p.parent/'events.csv' if p.parent!=data else p.with_suffix('.csv')).relative_to(root))))
    z=[int(r['first_z_est']) for r in ok]
    peaks=[int(r['peak_drop_mv']) for r in ok]
    dt=[float(r['point_elapsed_s']) for r in ok]
    d=[int(r['confirm_z_est'])-int(r['first_z_est']) for r in ok]
    err=[abs(int(r['return_pos'])-int(r['start_pos'])) for r in ok]
    groups.append(dict(批次=clock(t),速度=c['speed'],阈值mV=c.get('threshold',c.get('threshold_mv')),
        找面位置=doc.get('stats',{}).get('find_first_z',''),起点=a[0]['start_pos'] if a else c['start'],
        计划=c['count'],事件行=len(a),有效=len(ok),首次位置均值=mean(z),首次位置极差=span(z),
        首次位置样本标准差=round(st.stdev(z),4) if len(z)>1 else '',
        事件零点极差mV=span([int(r['zero_mv']) for r in ok]),
        有效峰值均值mV=mean(peaks),有效峰值最大mV=max(peaks,default=''),确认前平均追加位移=mean(d),
        有效回位偏差绝对值最大=max(err,default=''),平均点内用时s=mean(dt),
        锁存故障压降mV=next((r['fault_drop_mv'] for r in a if r['fault_drop_mv']),''),说明=doc.get('error') or '完成',
        来源=str(p.relative_to(root))))
assert len(points)==53 and sum(r['状态']=='ok' for r in points)==42
write('逐点复核.csv',points)
write('批次对照.csv',groups)

plt.rcParams.update({'font.sans-serif':['Microsoft YaHei','SimHei','DejaVu Sans'],'axes.unicode_minus':False,
                     'text.color':'#16354b','axes.labelcolor':'#475c6e','xtick.color':'#475c6e','ytick.color':'#475c6e',
                     'axes.spines.top':False,'axes.spines.right':False,'axes.edgecolor':'#c3cdd5','font.size':10})
fig,axes=plt.subplots(2,2,figsize=(13.5,8))
fig.subplots_adjust(left=.075,right=.975,top=.84,bottom=.16,hspace=.56,wspace=.19)
fig.text(.055,.94,'Tap 7105    /    起步反馈与连续触测',fontsize=19,weight='bold')
fig.text(.055,.895,'2026.12.29     主机逐项采样  ·  位置单位 counts  ·  下方为三批连续触测，找面过程单独统计',fontsize=11)
for ax in axes.flat:
    ax.grid(axis='y',color='#e2ebef')
    ax.set_axisbelow(True)
for i,t in enumerate([190355,190425,190602]):
    a=rows(path(t).parent/'lift.csv')
    x=[float(r['t_s']) for r in a]
    y=[int(r['pos']) for r in a]
    ref=[int(r['ref']) for r in a]
    k=max(range(len(a)),key=lambda j:abs(y[j]-ref[j]))
    lifts.append(dict(时间=clock(t),行数=len(a),最大绝对位置差=abs(y[k]-ref[k]),出现时刻s=x[k],反馈=y[k],参考=ref[k],
        运动状态=a[k]['motion'],故障码=a[k]['fault'],本段记录到的驱动故障=','.join(sorted({r['fault'] for r in a})),
        结果=read(path(t))['action'],来源=str((path(t).parent/'lift.csv').relative_to(root))))
    if not i: continue
    ax=axes[0,i-1]
    ax.plot(x,y,color='#0b7989',label='反馈位置',lw=2)
    ax.plot(x,ref,ls='--',color='#6f8096',label='参考位置',lw=1.8)
    if t==190425:
        ax.axvline(.6005,ls=':',color='#9c643b')
        ax.text(.63,-585,'运动状态已为 0',color='#9c643b')
    ax.scatter(x[k],y[k],color='#bf4936',zorder=3)
    ax.annotate(f'反馈 {y[k]}   参考 {ref[k]}',(x[k],y[k]),xytext=(12,5),textcoords='offset points',color='#ac3827')
    ax.set(xlim=(0,2.5),ylim=(-1100,70),xlabel='相对记录起点 / s')
    ax.set_title(['','19:04:25   停止后保持使能','19:06:02   成功抬升的前 2.5 秒'][i],loc='left',weight='bold',pad=10)
    ax.legend(frameon=False,loc='lower left')
write('起步复核.csv',lifts)
ax,bx=axes[1]
for t,label,color in [(194153,'400 / 80','#5776aa'),(194717,'200 / 80','#cd6b33'),(195822,'200 / 50','#087862')]:
    a=[r for r in events(t) if r['status']=='ok']
    z=[int(r['first_z_est']) for r in a]
    for pane,vals in [(ax,[v-st.mean(z) for v in z]),(bx,[int(r['peak_drop_mv']) for r in a])]:
        pane.plot(range(1,len(vals)+1),vals,'o-',ms=5,color=color,lw=1.8,label=label)
for pane in (ax,bx):
    pane.set(xlim=(.7,10.3),xticks=range(1,11),xlabel='组内点号')
ax.set_title('首次越阈位置相对各组有效点均值的偏差',loc='left',weight='bold',pad=10)
ax.axhline(0,color='#a6b6c0',lw=.8)
ax.legend(frameon=False,loc='lower right',ncol=3)
bx.set_title('有效点峰值与第 7 点故障锁存值 / mV',loc='left',weight='bold',pad=10)
bx.axhline(300,ls='--',lw=1,color='#bf4936')
bx.scatter(7,323,marker='X',s=85,color='#bf4936')
bx.text(1,310,'保护阈值 300',color='#bf4936')
bx.text(7.27,315,'323  回撤越界',color='#bf4936')
bx.set_ylim(50,360)
fig.text(.075,.065,'图例为速度（counts/s）/ 触发阈值（mV）。200 / 80 仅显示 19:47 批次，故障点单列。50 mV 曲线取 19:58 完整批次，两次中止复测另见批次表。',fontsize=10)
fig.savefig(dest/'晚间复核.png',dpi=155)
plt.close(fig)
for row in groups[-7:]:print(row['批次'],row['有效'],row['首次位置样本标准差'],row['平均点内用时s'])
