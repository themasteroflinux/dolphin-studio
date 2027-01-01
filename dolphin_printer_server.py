import asyncio
import io
import os
import threading
import time
from datetime import datetime, timezone

import tkinter as tk
from tkinter import filedialog
from PIL import Image, ImageDraw, ImageFont, ImageTk, ImageEnhance
from bleak import BleakClient, BleakScanner
from flask import Flask, jsonify, request, Response

DEFAULT_ADDRESS = "26:00:04:00:7C:BB"
WRITE_CHAR = "49535343-8841-43f4-a8d4-ecbe34729bb3"
PRINTER_WIDTH = 384
API_HOST = os.environ.get("PRINTER_API_HOST", "0.0.0.0")
API_PORT = int(os.environ.get("PRINTER_API_PORT", "8765"))

web = Flask(__name__)
state_lock = threading.Lock()
printer_state = {
    "printer_name": "HB-7CBB",
    "address": DEFAULT_ADDRESS,
    "printer_online": False,
    "bluetooth_connected": False,
    "printing": False,
    "status": "Ready",
    "progress": 0,
    "current_job": None,
    "last_job": None,
    "last_success": None,
    "last_error": None,
    "updated_at": datetime.now(timezone.utc).isoformat(),
}

def update_state(**changes):
    with state_lock:
        printer_state.update(changes)
        printer_state["updated_at"] = datetime.now(timezone.utc).isoformat()

def get_state():
    with state_lock:
        return dict(printer_state)

def make_text_image(text, font_size=40):
    text = str(text)[:4000] or " "
    font_size = max(12, min(int(font_size), 120))
    try:
        font = ImageFont.truetype("arialbd.ttf", font_size)
    except Exception:
        try:
            font = ImageFont.truetype("arial.ttf", font_size)
        except Exception:
            font = ImageFont.load_default()
    dummy = Image.new("RGB", (PRINTER_WIDTH, 10), "white")
    draw = ImageDraw.Draw(dummy)
    bbox = draw.multiline_textbbox((0, 0), text, font=font, align="center")
    text_w, text_h = bbox[2] - bbox[0], bbox[3] - bbox[1]
    height = max(80, text_h + 40)
    image = Image.new("RGB", (PRINTER_WIDTH, height), "white")
    draw = ImageDraw.Draw(image)
    x = max(0, (PRINTER_WIDTH - text_w) // 2)
    y = max(0, (height - text_h) // 2)
    draw.multiline_text((x, y), text, fill="black", font=font, align="center")
    return image

def make_circle_image(image):
    """Fit artwork inside a 384px circular label with white outside the circle."""
    image = image.convert("RGB")
    side = PRINTER_WIDTH
    scale = min(side / float(image.width), side / float(image.height))
    new_size = (max(1, int(image.width * scale)), max(1, int(image.height * scale)))
    fitted = image.resize(new_size, Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", (side, side), "white")
    x = (side - fitted.width) // 2
    y = (side - fitted.height) // 2
    canvas.paste(fitted, (x, y))
    mask = Image.new("L", (side, side), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, side - 1, side - 1), fill=255)
    result = Image.new("RGB", (side, side), "white")
    result.paste(canvas, (0, 0), mask)
    return result

def make_escpos_payload(image, heat_time=128, contrast=1.0, dither=False):
    image = image.convert("RGB")
    ratio = PRINTER_WIDTH / float(image.width)
    image = image.resize((PRINTER_WIDTH, max(1, int(image.height * ratio))), Image.Resampling.LANCZOS)
    gray = ImageEnhance.Contrast(image.convert("L")).enhance(float(contrast))
    bw = gray.convert("1") if dither else gray.point(lambda p: 0 if p < 128 else 255, mode="1")
    burn_bits = bw.convert("L").point(lambda p: 255 if p < 128 else 0, mode="1")
    raw = burn_bits.tobytes()
    width_bytes = PRINTER_WIDTH // 8
    heat_time = max(60, min(int(heat_time), 220))

    payload = bytearray(b"\x1b\x40")
    payload += b"\x1b\x37\x07" + bytes([heat_time]) + b"\x02"
    for y in range(burn_bits.height):
        row = raw[y * width_bytes:(y + 1) * width_bytes]
        payload += b"\x1d\x76\x30\x00"
        payload += width_bytes.to_bytes(2, "little")
        payload += (1).to_bytes(2, "little")
        payload += row
    payload += b"\n\n\n\n"
    return bytes(payload)

def start_print(payload, job_name="Print job", address=None):
    with state_lock:
        if printer_state["printing"]:
            return False, "Printer is busy"
        addr = (address or printer_state["address"] or DEFAULT_ADDRESS).strip()
        printer_state.update({
            "address": addr,
            "printing": True,
            "printer_online": False,
            "bluetooth_connected": False,
            "status": "Scanning / connecting",
            "progress": 0,
            "current_job": job_name,
            "last_error": None,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        })

    def worker():
        async def run():
            try:
                device = await BleakScanner.find_device_by_address(addr, timeout=8.0)
                target = device if device is not None else addr
                async with BleakClient(target, timeout=20.0) as client:
                    update_state(printer_online=True, bluetooth_connected=True, status="Connected; sending print data")
                    total = len(payload)
                    chunk_size = 20
                    for offset in range(0, total, chunk_size):
                        await client.write_gatt_char(WRITE_CHAR, payload[offset:offset + chunk_size], response=True)
                        pct = min(99, int(((offset + chunk_size) / total) * 100))
                        update_state(progress=pct, status=f"Printing ({pct}%)")
                    update_state(
                        printing=False, printer_online=True, bluetooth_connected=False,
                        status="Printed successfully", progress=100,
                        current_job=None, last_job=job_name,
                        last_success=datetime.now(timezone.utc).isoformat()
                    )
            except Exception as exc:
                update_state(
                    printing=False, printer_online=False, bluetooth_connected=False,
                    status="Print failed", current_job=None, progress=0,
                    last_error=str(exc)
                )
        asyncio.run(run())

    threading.Thread(target=worker, daemon=True).start()
    return True, "Print job accepted"

def start_feed(address=None):
    return start_print(b"\x1b\x40\n\n\n\n", "Feed paper", address)

DASHBOARD = """<!doctype html>
<html><head><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Dolphin Printer Status</title>
<style>
body{font:16px system-ui;background:#101827;color:#e8eef8;margin:0;padding:24px}
main{max-width:760px;margin:auto}.card{background:#1b293d;border:1px solid #30425c;border-radius:14px;padding:18px;margin:14px 0}
h1{margin-bottom:4px}.muted{color:#aab9cc}.status{font-size:22px;font-weight:700}
.dot{display:inline-block;width:10px;height:10px;border-radius:50%;background:#e0a33b;margin-right:8px}
.dot.on{background:#32c875}.bar{height:12px;background:#33445b;border-radius:20px;overflow:hidden}
#bar{height:100%;width:0;background:#3289e8;transition:width .2s}
button{background:#1877d2;color:white;border:0;padding:12px 16px;border-radius:9px;font-weight:700;cursor:pointer}
button:disabled{opacity:.5}pre{white-space:pre-wrap;overflow-wrap:anywhere;color:#ffb7b7}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}.value{font-size:18px;font-weight:650}
@media(max-width:520px){.grid{grid-template-columns:1fr}}
</style></head><body><main>
<h1>Dolphin Printer</h1><div class="muted">HB-7CBB live status</div>
<div class="card"><div><span id="dot" class="dot"></span><span id="status" class="status">Loading…</span></div>
<p class="muted" id="job">No active job</p><div class="bar"><div id="bar"></div></div><p id="pct">0%</p></div>
<div class="card grid">
<div>Printer <div class="value" id="online">—</div></div>
<div>Bluetooth <div class="value" id="bt">—</div></div>
<div>Last successful print <div class="value" id="last">Never</div></div>
<div>Last job <div class="value" id="lastjob">None</div></div>
</div>
<div class="card"><button id="feed" onclick="feed()">Feed blank paper</button>
<p class="muted">API base: <code>/api</code></p><pre id="error"></pre></div>
</main><script>
async function refresh(){try{let r=await fetch('/api/status');let s=await r.json();
document.getElementById('status').textContent=s.status;
document.getElementById('job').textContent=s.current_job?'Current job: '+s.current_job:'No active job';
document.getElementById('bar').style.width=s.progress+'%';
document.getElementById('pct').textContent=s.progress+'%';
document.getElementById('online').textContent=s.printer_online?'Online':'Offline / not connected';
document.getElementById('bt').textContent=s.bluetooth_connected?'Connected':'Disconnected';
document.getElementById('last').textContent=s.last_success||'Never';
document.getElementById('lastjob').textContent=s.last_job||'None';
document.getElementById('error').textContent=s.last_error||'';
document.getElementById('dot').className='dot '+(s.printer_online?'on':'');
document.getElementById('feed').disabled=s.printing;
}catch(e){document.getElementById('status').textContent='Web server unavailable'}}
async function feed(){let r=await fetch('/api/feed',{method:'POST'});let j=await r.json();alert(j.message||j.error);refresh()}
refresh();setInterval(refresh,1000);
</script></body></html>"""

@web.get("/")
def dashboard():
    return Response(DASHBOARD, mimetype="text/html")

@web.get("/api/status")
def api_status():
    return jsonify(get_state())

@web.get("/api/printer")
def api_printer():
    s = get_state()
    return jsonify({"name": s["printer_name"], "address": s["address"],
                    "online": s["printer_online"], "bluetooth_connected": s["bluetooth_connected"]})

@web.post("/api/feed")
def api_feed():
    body = request.get_json(silent=True) or {}
    ok, message = start_feed(body.get("address"))
    return (jsonify({"accepted": ok, "message": message}), 202 if ok else 409)

@web.post("/api/print/text")
def api_print_text():
    body = request.get_json(silent=True) or {}
    if "text" not in body:
        return jsonify({"error": "JSON field 'text' is required"}), 400
    image = make_text_image(body["text"], body.get("font_size", 40))
    if str(body.get("shape", "rectangle")).lower() == "circle":
        image = make_circle_image(image)
    payload = make_escpos_payload(image, body.get("heat_time", 128),
                                  body.get("contrast", 1.0), body.get("dither", False))
    ok, message = start_print(payload, body.get("job_name", "API text print"), body.get("address"))
    return (jsonify({"accepted": ok, "message": message}), 202 if ok else 409)

@web.post("/api/print/image")
def api_print_image():
    if "file" not in request.files:
        return jsonify({"error": "Upload an image using multipart field 'file'"}), 400
    try:
        image = Image.open(request.files["file"].stream).convert("RGB")
        if request.form.get("shape", "rectangle").lower() == "circle":
            image = make_circle_image(image)
        payload = make_escpos_payload(image, request.form.get("heat_time", 128),
                                      request.form.get("contrast", 1.0),
                                      request.form.get("dither", "true").lower() == "true")
    except Exception as exc:
        return jsonify({"error": f"Could not process image: {exc}"}), 400
    ok, message = start_print(payload, request.form.get("job_name", "API image print"),
                              request.form.get("address"))
    return (jsonify({"accepted": ok, "message": message}), 202 if ok else 409)

class HelloBlinkStudio:
    def __init__(self, root):
        self.root = root
        self.root.title("Dolphin Studio")
        self.root.geometry("760x540")
        self.source_image = None
        self.processed_bw = None
        self.tk_preview = None
        self.is_printing = False
        self.shape_var = tk.StringVar(value="rectangle")
        self._build_ui()
        self.update_preview()
        self.root.after(500, self.refresh_gui_status)

    def _build_ui(self):
        top = tk.Frame(self.root, padx=12, pady=8, bg="#f0f0f0"); top.pack(fill=tk.X)
        tk.Label(top, text="Printer MAC:", bg="#f0f0f0").pack(side=tk.LEFT)
        self.addr_var = tk.StringVar(value=DEFAULT_ADDRESS)
        tk.Entry(top, textvariable=self.addr_var, width=20).pack(side=tk.LEFT, padx=(4,14))
        tk.Button(top, text="Feed Blank Paper", command=self.feed_paper).pack(side=tk.LEFT,padx=4)
        self.status_label = tk.Label(top,text="Ready (Turn HB-7CBB ON)",bg="#f0f0f0",fg="#005a9e")
        self.status_label.pack(side=tk.RIGHT)
        main=tk.Frame(self.root,padx=12,pady=10); main.pack(fill=tk.BOTH,expand=True)
        left=tk.Frame(main,width=330); left.pack(side=tk.LEFT,fill=tk.Y,padx=(0,12)); left.pack_propagate(False)
        mode=tk.LabelFrame(left,text="1. Sticker Content",padx=8,pady=6); mode.pack(fill=tk.X,pady=(0,8))
        tk.Label(mode,text="Print Name:").pack(anchor="w")
        self.print_name_var=tk.StringVar(value="My Sticker")
        tk.Entry(mode,textvariable=self.print_name_var).pack(fill=tk.X,pady=(0,6))
        tk.Label(mode,text="Sticker Shape:").pack(anchor="w")
        shape_row=tk.Frame(mode); shape_row.pack(fill=tk.X)
        tk.Radiobutton(shape_row,text="Rectangle",variable=self.shape_var,value="rectangle",command=self.update_preview).pack(side=tk.LEFT)
        tk.Radiobutton(shape_row,text="Circle",variable=self.shape_var,value="circle",command=self.update_preview).pack(side=tk.LEFT,padx=10)
        self.mode_var=tk.StringVar(value="text")
        tk.Radiobutton(mode,text="Custom Text",variable=self.mode_var,value="text",command=self.update_preview).pack(anchor="w")
        self.text_box=tk.Text(mode,height=4,width=34,font=("Segoe UI",11)); self.text_box.insert("1.0","Hello Jedi Bob!")
        self.text_box.pack(pady=4); self.text_box.bind("<KeyRelease>",lambda e:self._on_text_edit())
        fr=tk.Frame(mode); fr.pack(fill=tk.X,pady=2); tk.Label(fr,text="Font Size:").pack(side=tk.LEFT)
        self.font_size=tk.IntVar(value=40)
        tk.Spinbox(fr,from_=16,to=96,width=5,textvariable=self.font_size,command=self.update_preview).pack(side=tk.LEFT,padx=6)
        tk.Radiobutton(mode,text="Image / Photo File",variable=self.mode_var,value="image",command=self.update_preview).pack(anchor="w",pady=(6,0))
        tk.Button(mode,text="Choose Image (PNG, JPG, BMP)...",command=self.load_image).pack(fill=tk.X,pady=4)
        tune=tk.LabelFrame(left,text="2. Thermal Quality & Darkness",padx=8,pady=6); tune.pack(fill=tk.X,pady=(0,8))
        self.dither_var=tk.BooleanVar(value=False)
        tk.Checkbutton(tune,text="Photo Dithering",variable=self.dither_var,command=self.update_preview).pack(anchor="w")
        tk.Label(tune,text="Contrast / Threshold:").pack(anchor="w",pady=(4,0))
        self.contrast_var=tk.DoubleVar(value=1.0)
        tk.Scale(tune,from_=0.5,to=2.0,resolution=0.1,orient=tk.HORIZONTAL,variable=self.contrast_var,command=lambda v:self.update_preview()).pack(fill=tk.X)
        tk.Label(tune,text="Printhead Darkness (Heat Time):").pack(anchor="w",pady=(4,0))
        self.heat_var=tk.IntVar(value=128)
        tk.Scale(tune,from_=60,to=220,resolution=10,orient=tk.HORIZONTAL,variable=self.heat_var).pack(fill=tk.X)
        self.print_btn=tk.Button(left,text="PRINT STICKER",bg="#0078d4",fg="white",font=("Segoe UI",11,"bold"),height=2,command=self.print_sticker)
        self.print_btn.pack(fill=tk.X,pady=(6,0))
        right=tk.LabelFrame(main,text="Live 384px Thermal Preview",padx=8,pady=8); right.pack(side=tk.RIGHT,fill=tk.BOTH,expand=True)
        self.canvas=tk.Canvas(right,bg="#e5e5e5",highlightthickness=0)
        sb=tk.Scrollbar(right,orient=tk.VERTICAL,command=self.canvas.yview); self.canvas.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT,fill=tk.Y); self.canvas.pack(side=tk.LEFT,fill=tk.BOTH,expand=True)

    def _on_text_edit(self):
        self.mode_var.set("text"); self.update_preview()

    def load_image(self):
        path=filedialog.askopenfilename(
            filetypes=[
                ("Image Files", ("*.png", "*.jpg", "*.jpeg", "*.bmp", "*.gif", "*.webp")),
                ("All Files", "*")
            ]
        )
        if path:
            self.source_image=Image.open(path).convert("RGB"); self.mode_var.set("image"); self.dither_var.set(True); self.update_preview()

    def render_source_image(self):
        if self.mode_var.get()=="image" and self.source_image is not None:
            img=self.source_image.copy(); ratio=PRINTER_WIDTH/float(img.width)
            return img.resize((PRINTER_WIDTH,max(1,int(img.height*ratio))),Image.Resampling.LANCZOS)
        return make_text_image(self.text_box.get("1.0",tk.END).rstrip("\n") or " ",self.font_size.get())

    def update_preview(self):
        source=self.render_source_image()
        if self.shape_var.get()=="circle":
            source=make_circle_image(source)
        base=source.convert("L")
        base=ImageEnhance.Contrast(base).enhance(self.contrast_var.get())
        self.processed_bw=base.convert("1") if self.dither_var.get() else base.point(lambda p:0 if p<128 else 255,mode="1")
        self.tk_preview=ImageTk.PhotoImage(self.processed_bw)
        self.canvas.delete("all"); self.canvas.create_image(10,10,anchor="nw",image=self.tk_preview)
        self.canvas.configure(scrollregion=(0,0,PRINTER_WIDTH+20,self.processed_bw.height+20))

    def refresh_gui_status(self):
        s=get_state()
        self.is_printing=s["printing"]
        self.print_btn.config(state=tk.DISABLED if self.is_printing else tk.NORMAL)
        color="#b86b00" if self.is_printing else ("#a80000" if s["last_error"] else "#107c10")
        msg=s["status"]
        if s["printing"]: msg += f" {s['progress']}%"
        self.status_label.config(text=msg[:65],fg=color)
        self.root.after(500,self.refresh_gui_status)

    def feed_paper(self):
        ok,msg=start_feed(self.addr_var.get().strip())
        if not ok: self.status_label.config(text=msg,fg="#a80000")

    def print_sticker(self):
        if get_state()["printing"]: return
        self.update_preview()
        payload=make_escpos_payload(self.processed_bw,self.heat_var.get(),1.0,False)
        print_name=self.print_name_var.get().strip() or "Desktop sticker"
        ok,msg=start_print(payload,print_name,self.addr_var.get().strip())
        if not ok: self.status_label.config(text=msg,fg="#a80000")

def run_web_server():
    web.run(host=API_HOST,port=API_PORT,debug=False,use_reloader=False,threaded=True)

def main():
    threading.Thread(target=run_web_server,daemon=True).start()
    print(f"Dolphin Printer API: http://localhost:{API_PORT}")
    print(f"Dashboard: http://localhost:{API_PORT}/")
    root=tk.Tk()
    HelloBlinkStudio(root)
    root.mainloop()

if __name__=="__main__":
    main()
