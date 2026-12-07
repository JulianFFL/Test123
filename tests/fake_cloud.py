"""Nachgebaute Anycubic-Cloud fuer Tests (nur die Endpunkte, die der KI-Slicer nutzt)."""
import hashlib, json, threading
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse
import uvicorn

APP_ID = "f9b3528877c94d5c9c5af32245db46ef"; SEC = "0cf75926606049a3937f56b0373b99fb"
app = FastAPI()
S = {"files": {}, "polls": 0, "orders": [], "uploads": {}, "user_token": "USER123", "web_token": "WEBTOKEN42"}

def check(req: Request, with_token=True):
    h = req.headers
    exp = hashlib.md5(f"{APP_ID}{h['xx-timestamp']}{h['xx-version']}{SEC}{h['xx-nonce']}{APP_ID}".encode()).hexdigest()
    assert h["xx-signature"] == exp, "bad signature"
    if with_token:
        assert h.get("xx-token") in (S["user_token"], S["web_token"]), "bad token"

def ok(data): return {"code": 1, "msg": "ok", "data": data}

@app.post("/api/v3/public/loginWithAccessToken")
async def login(req: Request):
    check(req, False); b = await req.json(); assert b["device_type"] == "pcf"
    return ok({"token": S["user_token"]})

@app.get("/api/user/profile/userInfo")
async def user(req: Request):
    check(req); return ok({"nickname": "Testnutzer", "email": "t@example.com"})

@app.get("/api/work/printer/getPrinters")
async def printers(req: Request):
    check(req)
    return ok([{"id": 111, "name": "Mein S1", "model": "Anycubic Kobra S1", "device_status": 1, "is_printing": 1, "ready_status": 0},
               {"id": 222, "name": "Kobra 3 V2", "model": "Anycubic Kobra 3 V2", "device_status": 1, "is_printing": 2, "ready_status": 0}])

@app.get("/api/v2/printer/info")
async def pinfo(req: Request, id: str):
    check(req)
    if id == "111":
        return ok({"multi_color_box": [{"id": 0, "slots": [{"index": 0, "type": "PLA", "color": [255, 0, 0], "status": 5},
                                                         {"index": 1, "type": "PETG", "color": [0, 0, 0], "status": 5}]}]})
    return ok({"multi_color_box": None})

@app.post("/api/v2/cloud_storage/lockStorageSpace")
async def lock(req: Request):
    check(req); b = await req.json(); assert b["size"] > 0 and b["name"].endswith(".gcode")
    return ok({"id": 900, "preSignUrl": str(req.base_url) + "s3/900"})

@app.put("/s3/{lid}")
async def s3(lid: int, req: Request):
    S["uploads"][lid] = await req.body(); return PlainTextResponse("")

@app.post("/api/v2/profile/newUploadFile")
async def claim(req: Request):
    check(req); b = await req.json(); assert b["user_lock_space_id"] == 900 and 900 in S["uploads"]
    S["files"][5000] = {"id": 5000, "gcode_id": None}; return ok({"id": 5000})

@app.post("/api/v2/cloud_storage/unlockStorageSpace")
async def unlock(req: Request):
    check(req); b = await req.json(); assert b["is_delete_cos"] == 0; return ok({})

@app.post("/api/work/index/files")
async def files(req: Request):
    check(req); S["polls"] += 1
    if S["polls"] >= 2: S["files"][5000]["gcode_id"] = 7000
    return ok(list(S["files"].values()))

@app.get("/api/work/gcode/infoFdm")
async def info(req: Request, id: str):
    check(req); assert id == "7000"
    return ok({"file_id": 5001, "name": "x.gcode", "estimate": 1234, "slice_param": json.dumps({"paint_infos": [{"paint_index": 0, "material_type": "PLA", "filament_used": 3.2}]})})

@app.post("/api/work/operation/sendOrder")
async def order(req: Request):
    check(req); b = await req.json(); S["orders"].append(b)
    assert b["order_id"] == 1 and b["data"]["file_id"] == 5001
    return ok({"msgid": "msg-1"})

@app.get("/api/work/project/getProjects")
async def projects(req: Request):
    check(req); return ok([{"printer_id": 111, "gcode_name": "x", "progress": 42, "remain_time": 75, "print_status": 1}])

def run(port=8799):
    t = threading.Thread(target=lambda: uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning"), daemon=True)
    t.start(); import time; time.sleep(1.5); return t
