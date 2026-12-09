"""Trang giám sát tài nguyên: GET / (HTML) và GET /api/stats (JSON)."""
import os
import time

import json
import shutil
from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter()
STATS_FILE = os.environ.get("STATS_FILE", "/stats/containers.json")

try:
    import pynvml
    pynvml.nvmlInit()
    _gpu = [pynvml.nvmlDeviceGetHandleByIndex(i) for i in range(pynvml.nvmlDeviceGetCount())]
except Exception:  # không có GPU / driver
    _gpu = []


def _gpus():
    out = []
    for h in _gpu:
        m = pynvml.nvmlDeviceGetMemoryInfo(h)
        u = pynvml.nvmlDeviceGetUtilizationRates(h)
        name = pynvml.nvmlDeviceGetName(h)
        out.append({
            "name": name.decode() if isinstance(name, bytes) else name,
            "util": u.gpu, "mem_used_mb": m.used // 2**20, "mem_total_mb": m.total // 2**20,
            "temp_c": pynvml.nvmlDeviceGetTemperature(h, pynvml.NVML_TEMPERATURE_GPU),
        })
    return out


@router.get("/api/stats")
async def stats():
    d = shutil.disk_usage("/")
    try:
        c = json.load(open(STATS_FILE))
    except Exception:
        c = {"ncpu": os.cpu_count(), "mem_total_mb": 0, "containers": []}
    used_cores = sum(x["cpu_cores"] for x in c["containers"])
    used_mem = sum(x["mem_mb"] for x in c["containers"])
    tot = c["mem_total_mb"] or 1
    return {
        "ts": time.time(),
        "cpu": {"percent": used_cores / c["ncpu"] * 100, "cores": c["ncpu"], "used_cores": round(used_cores, 2)},
        "ram": {"percent": used_mem / tot * 100, "used_mb": used_mem, "total_mb": tot},
        "disk": {"percent": d.used / d.total * 100, "used_gb": d.used // 2**30, "total_gb": d.total // 2**30},
        "gpus": _gpus(),
        "containers": c["containers"],
    }


PAGE = """<!doctype html><html lang="vi"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>ai-sv · Tài nguyên</title>
<style>
:root{--bg:#0f1115;--card:#181b22;--fg:#e6e8ee;--mut:#8b92a5;--ok:#4ade80;--warn:#fbbf24;--bad:#f87171;--ac:#60a5fa}
@media(prefers-color-scheme:light){:root{--bg:#f5f6f8;--card:#fff;--fg:#1a1d24;--mut:#667085;--ac:#2563eb}}
*{box-sizing:border-box}body{margin:0;padding:16px;background:var(--bg);color:var(--fg);font:15px system-ui,sans-serif}
h1{font-size:18px;margin:0 0 4px}.sub{color:var(--mut);margin-bottom:16px}
.grid{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(260px,1fr))}
.card{background:var(--card);border-radius:10px;padding:14px}
.row{display:flex;justify-content:space-between;padding:6px 0;border-top:1px solid #8884;font-size:14px}.lbl{color:var(--mut);font-size:13px}.val{font-size:28px;font-weight:600;margin:2px 0}.det{color:var(--mut);font-size:13px}
canvas{width:100%;height:56px;margin-top:8px}
</style>
<h1>Tài nguyên máy chủ</h1><div class="sub" id="sub">Đang tải…</div><div class="grid" id="g"></div><div class="card" id="ct" style="margin-top:12px"></div>
<script>
const H={};const MAX=60;
function card(id,lbl){let c=document.getElementById(id);if(!c){c=document.createElement('div');c.className='card';c.id=id;
c.innerHTML=`<div class=lbl>${lbl}</div><div class=val></div><div class=det></div><canvas></canvas>`;g.appendChild(c)}return c}
function draw(c,id,v){const a=H[id]=(H[id]||[]).concat(v).slice(-MAX);const cv=c.querySelector('canvas'),w=cv.width=cv.clientWidth*2,h=cv.height=112,x=cv.getContext('2d');
x.strokeStyle=getComputedStyle(document.documentElement).getPropertyValue('--ac');x.lineWidth=3;x.beginPath();
a.forEach((p,i)=>{const X=i/(MAX-1)*w,Y=h-p/100*h;i?x.lineTo(X,Y):x.moveTo(X,Y)});x.stroke()}
function set(id,lbl,pct,det){const c=card(id,lbl);const v=c.querySelector('.val');v.textContent=pct.toFixed(0)+'%';
v.style.color=pct>90?'var(--bad)':pct>70?'var(--warn)':'var(--ok)';c.querySelector('.det').textContent=det;draw(c,id,pct)}
async function tick(){try{const s=await (await fetch('/api/stats')).json();
set('cpu','CPU',s.cpu.percent,`${s.cpu.used_cores} / ${s.cpu.cores} nhân (tổng các container)`);
set('ram','RAM (container)',s.ram.percent,`${(s.ram.used_mb/1024).toFixed(1)} / ${(s.ram.total_mb/1024).toFixed(1)} GB`);
s.gpus.forEach((q,i)=>{set('gu'+i,'GPU · '+q.name,q.util,`${q.temp_c}°C`);set('gm'+i,'VRAM',q.mem_used_mb/q.mem_total_mb*100,`${q.mem_used_mb} / ${q.mem_total_mb} MB`)});
set('disk','Ổ đĩa',s.disk.percent,`${s.disk.used_gb} / ${s.disk.total_gb} GB`);
ct.innerHTML='<div class=lbl>Theo container</div>'+s.containers.map(x=>`<div class=row><span>${x.name}</span><span>${x.cpu_cores.toFixed(2)} nhân · ${(x.mem_mb/1024).toFixed(2)} GB</span></div>`).join('');
sub.textContent='Cập nhật '+new Date().toLocaleTimeString()}catch(e){sub.textContent='Mất kết nối…'}}
tick();setInterval(tick,2000)
</script></html>"""


@router.get("/", response_class=HTMLResponse, include_in_schema=False)
async def index():
    return PAGE
