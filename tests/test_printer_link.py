import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

import app as filament
from conftest import add_spool, flashes

NOW = time.time()
PNG = b"\x89PNG\r\n\x1a\n"
HISTORY = [  # новые сверху, как отдаёт Moonraker
    {"job_id": "000B", "status": "completed", "filename": "cube.gcode", "end_time": NOW + 60, "print_duration": 1800,
     "filament_used": 1000, "metadata": {"filament_weight_total": 12.5}},
    {"job_id": "000A", "status": "completed", "filename": "old.gcode", "end_time": NOW - 3600, "print_duration": 600,
     "filament_used": 500, "metadata": {"filament_weight_total": 5}},
]


class Moonraker(BaseHTTPRequestHandler):
    STATE = "printing"
    posts = []

    def do_POST(self):  # запуск / пауза / загрузка — запоминаем, что пришло
        n = int(self.headers.get("Content-Length") or 0)
        Moonraker.posts.append((self.path, self.rfile.read(n)))
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"result": "ok"}')

    def do_GET(self):
        if self.path.startswith("/printer/objects/query"):
            Moonraker.last_query = self.path
            body = {"result": {"status": {"print_stats": {"state": Moonraker.STATE, "filename": "cube.gcode", "print_duration": 600},
                                          "display_status": {"progress": 0.42},
                                          "extruder": {"temperature": 219.6, "target": 220},
                                          "heater_bed": {"temperature": 60.1, "target": 60}}}}
        elif self.path.startswith("/printer/objects/list"):
            body = {"result": {"objects": ["print_stats", "gcode_macro BOX_LOAD", "box", "heater_bed",
                                           "filament_switch_sensor filament_sensor"]}}
            Moonraker.objects_seen = True
        elif self.path.startswith("/server/files/list"):
            body = {"result": [{"path": "old.gcode", "modified": NOW - 99, "size": 1048576},
                               {"path": "Тест кубик.gcode", "modified": NOW, "size": 2097152},
                               {"path": "notes.txt", "modified": NOW, "size": 10}]}
        elif self.path.startswith("/server/files/metadata"):
            thumbs = [{"width": 32, "height": 32, "relative_path": ".thumbs/cube-32x32.png"},
                      {"width": 300, "height": 300, "relative_path": ".thumbs/cube-300x300.png"}]
            body = {"result": {"thumbnails": thumbs if "old" not in self.path else []}}
        elif self.path.startswith("/server/files/gcodes/.thumbs/"):
            Moonraker.thumb_path = self.path
            data = PNG + self.path.encode()
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.end_headers()
            self.wfile.write(data)
            return
        elif self.path.startswith("/printer/info"):
            body = {"result": {"state": "ready", "hostname": "K2"}}
        elif self.path.startswith("/server/history/list"):
            body = {"result": {"count": len(HISTORY), "jobs": HISTORY}}
        else:
            self.send_response(404)
            self.end_headers()
            return
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


@pytest.fixture
def printer():
    srv = HTTPServer(("127.0.0.1", 0), Moonraker)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_port
    srv.shutdown()


def test_printer_link(admin, db, printer):
    sid = add_spool(admin, number="3")
    admin.post("/spool/%d/on-printer" % sid, data={"csrf": "t"})
    r = admin.post("/printer/link", data={"csrf": "t", "action": "save", "host": "127.0.0.1", "port": str(printer)})
    assert ("ok", "Сохранено.") in flashes(admin, r)
    cfg = filament.load_config()
    cfg["printer_since"] = NOW  # старая печать 000A закончилась до подключения
    filament.save_config(cfg)

    html = admin.get("/printer/link").get_data(as_text=True)
    assert "печатает" in html and "42%" in html and "220°" in html

    r = admin.post("/printer/link", data={"csrf": "t", "action": "poll"})
    assert ("ok", "Новых печатей: 1 (списано сразу 1, во «Входящих» 0).") in flashes(admin, r)
    assert db.execute("SELECT weight_left FROM spools WHERE id = ?", (sid,)).fetchone()[0] == 987.5
    assert [r[0] for r in db.execute("SELECT ext_id FROM inbox")] == ["000B"]
    r = admin.post("/printer/link", data={"csrf": "t", "action": "poll"})  # повтор — без двойного списания
    assert ("ok", "Новых печатей: 0 (списано сразу 0, во «Входящих» 0).") in flashes(admin, r)


def test_printer_link_offline_and_validation(admin):
    r = admin.post("/printer/link", data={"csrf": "t", "action": "save", "host": "bad host;rm", "port": "7125"})
    assert flashes(admin, r)[0][0] == "error"
    admin.post("/printer/link", data={"csrf": "t", "action": "save", "host": "127.0.0.1", "port": "1"})
    assert "нет связи" in admin.get("/printer/link").get_data(as_text=True)


def test_printer_dump(admin, anon, printer):
    """Снимок данных для разработчика: объекты, похожие на CFS, их состояние, без кода доступа."""
    assert anon.get("/printer/dump").status_code == 302  # только админ
    admin.post("/printer/link", data={"csrf": "t", "action": "save", "host": "127.0.0.1", "port": str(printer)})
    assert "Снять данные принтера" in admin.get("/printer/link").get_data(as_text=True)
    r = admin.get("/printer/dump")
    assert r.status_code == 200 and "attachment; filename=printer-" in r.headers["Content-Disposition"]
    d = r.get_json()
    assert d["kind"] == "klipper" and d["printer_info"]["hostname"] == "K2" and "box" in d["objects"]
    assert "status" in d and d["history"][0]["job_id"] == "000B"
    assert "box" in Moonraker.last_query and "gcode_macro" not in Moonraker.last_query  # макросы не запрашиваем
    # принтер выключен — снимок с текстом ошибки, а не 500
    cfg = filament.load_config()
    cfg["printer_port"] = 1
    filament.save_config(cfg)
    d = admin.get("/printer/dump").get_json()
    assert "objects_error" in d and "status" not in d


def test_printer_dump_bambu_has_no_access_code(admin, monkeypatch):
    import sys
    cfg = filament.load_config()
    cfg.update(printer_kind="bambu", printer_host="127.0.0.1", bambu_serial="01P00A000000000", bambu_code="SECRET42")
    filament.save_config(cfg)
    monkeypatch.setattr(sys.modules["views.printer"], "bambu_report",
                        lambda c: {"gcode_state": "IDLE", "ams": {"ams": [{"id": "0", "tray": []}]}})
    r = admin.get("/printer/dump")
    assert r.get_json()["report"]["gcode_state"] == "IDLE" and "SECRET42" not in r.get_data(as_text=True)


def test_printer_start_upload_cancel(admin, anon, printer):
    """K2/Moonraker: список файлов, запуск (только когда свободен), загрузка с запуском, пауза и отмена."""
    import io
    import urllib.parse
    Moonraker.posts.clear()
    admin.post("/printer/link", data={"csrf": "t", "action": "save", "host": "127.0.0.1", "port": str(printer)})
    Moonraker.STATE = "standby"
    try:
        html = admin.get("/printer/link").get_data(as_text=True)
        assert "Тест кубик.gcode" in html and "old.gcode" in html and "notes.txt" not in html
        assert html.index("Тест кубик.gcode") < html.index("old.gcode")  # новые сверху
        r = admin.post("/printer/link", data={"csrf": "t", "action": "start", "file": "Тест кубик.gcode"})
        assert ("ok", "Печать «Тест кубик.gcode» запущена.") in flashes(admin, r)
        assert Moonraker.posts[-1][0] == "/printer/print/start?filename=" + urllib.parse.quote("Тест кубик.gcode")
        for bad in ("../etc/passwd.gcode", "/abs.gcode", "x.txt"):  # чужие пути и не G-code — не запускаем
            r = admin.post("/printer/link", data={"csrf": "t", "action": "start", "file": bad})
            assert flashes(admin, r)[0][0] == "error"
        r = admin.post("/printer/link", data={"csrf": "t", "action": "upload", "start": "1",
                                              "gcode": (io.BytesIO(b"G28\nG1 X10\n"), "part.gcode")},
                       content_type="multipart/form-data")
        assert ("ok", "Файл «part.gcode» загружен, печать запущена.") in flashes(admin, r)
        path, body = Moonraker.posts[-1]
        assert path == "/server/files/upload" and b'filename="part.gcode"' in body and b"G28\nG1 X10" in body
        assert b'name="print"\r\n\r\ntrue' in body and b'name="root"\r\n\r\ngcodes' in body
        Moonraker.STATE = "printing"  # занят — новую печать не запускаем, отмена работает
        n = len(Moonraker.posts)
        r = admin.post("/printer/link", data={"csrf": "t", "action": "start", "file": "old.gcode"})
        assert "уже печатает" in flashes(admin, r)[0][1] and len(Moonraker.posts) == n
        assert "Отменить печать" in admin.get("/printer/link").get_data(as_text=True)
        admin.post("/printer/link", data={"csrf": "t", "action": "cancel"})
        assert Moonraker.posts[-1][0] == "/printer/print/cancel"
        assert anon.post("/printer/link", data={"action": "cancel"}).status_code in (302, 400)  # без входа — нет
    finally:
        Moonraker.STATE = "printing"


def test_printer_thumbnails(admin, anon, printer):
    """Предпросмотр файла: Moonraker отдаёт миниатюры, берём 300x300 через свой адрес; нет — 404, картинка скрывается."""
    admin.post("/printer/link", data={"csrf": "t", "action": "save", "host": "127.0.0.1", "port": str(printer)})
    Moonraker.STATE = "standby"
    try:
        html = admin.get("/printer/link").get_data(as_text=True)
        assert "/printer/thumb?file=" in html and "data-drop-broken" in html
        r = admin.get("/printer/thumb", query_string={"file": "Тест кубик.gcode", "m": "1"})
        assert r.status_code == 200 and r.mimetype == "image/png" and r.data.startswith(PNG)
        assert Moonraker.thumb_path.endswith("cube-300x300.png")  # крупная, а не 32x32
        assert admin.get("/printer/thumb", query_string={"file": "old.gcode", "m": "1"}).status_code == 404
        assert admin.get("/printer/thumb", query_string={"file": "../x.gcode"}).status_code == 404
        assert anon.get("/printer/thumb", query_string={"file": "Тест кубик.gcode"}).status_code == 302
    finally:
        Moonraker.STATE = "printing"


def test_security_and_edge_cases(admin, anon, monkeypatch):
    """Регрессии аудита: SSRF-хосты принтера, кавычки в имени G-code, мусор в minutes/slicer/labelpng."""
    import sys
    import labelpng
    import slicer
    vp = sys.modules["views.printer"]
    monkeypatch.setattr(filament.app, "testing", False)
    assert not vp._valid_printer_host("127.0.0.1")
    assert not vp._valid_printer_host("localhost")
    assert not vp._valid_printer_host("169.254.169.254")
    assert vp._valid_printer_host("192.168.1.50")
    assert not vp.PRINT_FILE.fullmatch('bad"name.gcode')
    assert not vp.PRINT_FILE.fullmatch("bad\r\nname.gcode")
    assert vp.PRINT_FILE.fullmatch("part_1.gcode.3mf")
    # нечисловой minutes в API не даёт 500
    filament.update_config(printer_token="tok")
    r = anon.post("/api/printer/job", json={"job_id": "j1", "weights": [10], "minutes": "abc"},
                  headers={"Authorization": "Bearer tok"})
    assert r.status_code == 400
    # битый XML в slicer.parse_slice_info не роняет разбор
    res = slicer.parse_slice_info('<plate><metadata key="weight" value="NaN"/><metadata key="prediction" value="bad"/>'
                                  '<filament used_g="oops" type="PLA"/></plate>')
    assert res["grams"] is None and res["minutes"] is None
    # маленькая этикетка с длинным URL не падает с ValueError
    png = labelpng.render("https://example.com/" + "a" * 120, [("PLA", 0.3)], width_mm=20, height_mm=10)
    assert png.startswith(PNG)


def test_moonraker_upload_streams_in_chunks(printer):
    """moonraker_upload стримит файл чанками с точным Content-Length, без чтения целиком в память."""
    import io
    import sys

    vp = sys.modules["views.printer"]
    payload = b"G1 X1 Y2 Z3\n" * 2000  # ~24 КБ -> несколько чанков по 4 КБ

    class TrackingStream(io.BytesIO):
        def __init__(self, data):
            super().__init__(data)
            self.read_sizes = []

        def read(self, size=-1):
            assert size is not None and size > 0, "ожидается потоковое чтение чанками"
            self.read_sizes.append(size)
            return super().read(size)

    Moonraker.posts.clear()
    stream = TrackingStream(payload)
    cfg = {"printer_host": "127.0.0.1", "printer_port": printer}
    res = vp.moonraker_upload(
        "/server/files/upload",
        stream,
        "benchy.gcode",
        fields=(("root", "gcodes"), ("print", "true")),
        cfg=cfg,
        chunk_size=4096,
    )
    assert res == "ok"
    assert len(stream.read_sizes) >= 6 and all(s == 4096 for s in stream.read_sizes)
    path, raw = Moonraker.posts[-1]
    assert path == "/server/files/upload"
    assert b'filename="benchy.gcode"' in raw and payload in raw
