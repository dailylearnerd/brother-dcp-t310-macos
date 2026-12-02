"""Check localhost request restrictions and the PDF preparation route."""

import io
import json
import re
import runpy
import tempfile
from pathlib import Path
from unittest.mock import patch

from pypdf import PdfReader
from reportlab.pdfgen.canvas import Canvas


def sample_pdf():
    output = io.BytesIO()
    writer = Canvas(output)
    writer.drawString(50, 650, "Page one")
    writer.showPage()
    writer.drawString(50, 650, "Page two")
    writer.save()
    output.seek(0)
    return output


def main():
    app_file = Path(__file__).resolve().parents[1] / "console/app.py"
    make_app = runpy.run_path(str(app_file))["create_app"]
    port = 18243
    address = f"http://127.0.0.1:{port}"
    local = {"base_url": address}
    with tempfile.TemporaryDirectory() as directory:
        client = make_app(port, binary="test-status", spool=Path(directory) / "held").test_client()
        start_page = client.get("/", **local)
        assert start_page.status_code == 200
        token = re.search(r'name="console-token" content="([^"]+)"', start_page.text)[1]
        headers = {"X-Console-Token": token}
        assert client.get("/api/state", **local).status_code == 403
        assert client.get("/", base_url=f"http://example.org:{port}").status_code == 400
        assert client.get("/", base_url="http://127.0.0.1:8080").status_code == 403
        assert client.post("/api/queue", headers=dict(headers, Origin="http://example.org"),
                           **local).status_code == 403

        available = [
            {"name": "device", "model": "Brother DCP-T310 (BRJPC)"},
            {"name": "other", "model": "Other model"},
        ]
        choices = {
            "PageSize": {"choices": ["A4", "Letter", "Legal"], "selected": "A4"},
            "cupsPrintQuality": {"choices": ["Normal", "High"], "selected": "Normal"},
        }
        commands = {
            ("test-status", "--queues"): available,
            ("test-status", "--options", "device"): choices,
            ("test-status", "--jobs", "device"): [],
            ("test-status", "device", "--json"): {"state": "idle", "queued": 0},
        }
        with patch.dict(make_app.__globals__, run=lambda *args: json.dumps(commands[args])):
            state = client.get("/api/state?queue=other", headers=headers, **local).get_json()
            assert state["selected"] == "device" and len(state["queues"]) == 1
            assert state["options"]["PageSize"]["choices"] == ["A4", "Letter"]
            assert state["options"]["cupsPrintQuality"]["choices"] == ["Normal", "High"]
            assert client.post("/api/queue", json={"queue": "other", "action": "pause"},
                               headers=headers, **local).status_code == 400

        with client.post("/api/document", headers=headers, data={
            "pdf": (sample_pdf(), "test.pdf"), "action": "download", "layout": "n-up", "label": "SALINAN",
        }, **local) as response:
            assert response.status_code == 200 and response.mimetype == "application/pdf"
            assert "attachment" in response.headers["Content-Disposition"]
            pages = PdfReader(io.BytesIO(response.data)).pages
            assert len(pages) == 1
            content = pages[0].extract_text()
            assert "Page one" in content and "Page two" in content and "SALINAN" in content

    print("PASS: local request protection, DCP-T310 queue selection, active PPD choices, and PDF download")


if __name__ == "__main__":
    main()
