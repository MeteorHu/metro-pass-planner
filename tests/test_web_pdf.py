"""网页一键导出 PDF 的字节结构校验。

用 Node 加载 web/pdf.js 的纯函数 buildPdf() 生成 PDF，再逐字节核对
对象偏移、xref、stream 长度与 A4 页面；本机有 sips 时额外验证 PDF 能被
系统图像栈真实渲染。排版与下载由浏览器端到端验证，不在这里重复。
"""
import base64
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNNER = ROOT / "tests" / "web_pdf_runner.js"

# 8x8 浅蓝真 JPEG（由 PNG 经 sips 转换而来），保证 PDF 里的 DCTDecode 数据可解码
TINY_JPEG = (
    "/9j/4AAQSkZJRgABAQAASABIAAD/4QBMRXhpZgAATU0AKgAAAAgAAYdpAAQAAAABAAAAGgAAAAAAA6ABAAMAAAABAAEAAKACAAQAAAABAAAACKADAAQAAAABAAAACAAAAAD/7QA4UGhvdG9zaG9wIDMuMAA4QklNBAQAAAAAAAA4QklNBCUAAAAAABDUHYzZjwCyBOmACZjs+EJ+/8AAEQgACAAIAwEiAAIRAQMRAf/EAB8AAAEFAQEBAQEBAAAAAAAAAAABAgMEBQYHCAkKC//EALUQAAIBAwMCBAMFBQQEAAABfQECAwAEEQUSITFBBhNRYQcicRQygZGhCCNCscEVUtHwJDNicoIJChYXGBkaJSYnKCkqNDU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6g4SFhoeIiYqSk5SVlpeYmZqio6Slpqeoqaqys7S1tre4ubrCw8TFxsfIycrS09TV1tfY2drh4uPk5ebn6Onq8fLz9PX29/j5+v/EAB8BAAMBAQEBAQEBAQEAAAAAAAABAgMEBQYHCAkKC//EALURAAIBAgQEAwQHBQQEAAECdwABAgMRBAUhMQYSQVEHYXETIjKBCBRCkaGxwQkjM1LwFWJy0QoWJDThJfEXGBkaJicoKSo1Njc4OTpDREVGR0hJSlNUVVZXWFlaY2RlZmdoaWpzdHV2d3h5eoKDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uLj5OXm5+jp6vLz9PX29/j5+v/bAEMAAgICAgICAwICAwUDAwMFBgUFBQUGCAYGBgYGCAoICAgICAgKCgoKCgoKCgwMDAwMDA4ODg4ODw8PDw8PDw8PD//bAEMBAgICBAQEBwQEBxALCQsQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEP/dAAQAAf/aAAwDAQACEQMRAD8A/dSiiivQOM//2Q=="
)


@unittest.skipUnless(shutil.which("node"), "需要 node")
class TestWebPdf(unittest.TestCase):
    def build(self, pages, render=False):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "plan.pdf"
            proc = subprocess.run(
                ["node", str(RUNNER), str(out), str(pages), TINY_JPEG],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = out.read_bytes()
            summary = json.loads(proc.stdout)
            rendered = None
            if render and shutil.which("sips"):
                png = Path(tmp) / "render.png"
                cmd = subprocess.run(
                    ["sips", "-s", "format", "png", str(out), "--out", str(png)],
                    capture_output=True, text=True, timeout=30,
                )
                rendered = cmd.returncode == 0 and png.exists() and png.stat().st_size > 0
            return data, summary, rendered

    def assert_xref(self, data):
        match = re.search(rb"startxref\s+(\d+)\s+%%EOF", data)
        self.assertIsNotNone(match, "缺少 startxref")
        start = int(match.group(1))
        self.assertEqual(data[start:start + 4], b"xref")
        lines = data[start:].split(b"\n")
        self.assertEqual(lines[0], b"xref")
        total = int(lines[1].split()[1])
        self.assertEqual(lines[2], b"0000000000 65535 f ")
        for i in range(1, total):
            entry = lines[2 + i].split()
            self.assertEqual(len(entry), 3, "xref 行格式不对：%r" % lines[2 + i])
            self.assertEqual(entry[1], b"00000")
            self.assertEqual(entry[2], b"n")
            offset = int(entry[0])
            self.assertTrue(
                data[offset:].startswith(("%d 0 obj\n" % i).encode()),
                "xref 偏移 %d 未指向对象 %d" % (offset, i),
            )
        return total

    def assert_streams(self, data, pages):
        jpeg = base64.b64decode(TINY_JPEG)
        image_lengths = [
            int(m.group(1))
            for m in re.finditer(rb"/Filter /DCTDecode /Length (\d+) >>\nstream\n", data)
        ]
        self.assertEqual(image_lengths, [len(jpeg)] * pages)
        for m in re.finditer(rb"/Filter /DCTDecode /Length (\d+) >>\nstream\n", data):
            length = int(m.group(1))
            payload = data[m.end():m.end() + length]
            self.assertEqual(payload, jpeg, "JPEG 数据被改写")
            self.assertEqual(data[m.end() + length:m.end() + length + 1], b"\n")
        contents = [
            (int(m.group(1)), m.end())
            for m in re.finditer(rb"/Length (\d+) >>\nstream\n(?=q\n)", data)
        ]
        self.assertEqual(len(contents), pages, "每页都应有一个内容流")
        for length, start in contents:
            payload = data[start:start + length]
            self.assertTrue(payload.startswith(b"q\n"), payload[:20])
            self.assertTrue(payload.endswith(b"Q\n"), payload[-20:])
            self.assertEqual(data[start + length:start + length + len(b"endstream")], b"endstream")

    def test_single_page_structure(self):
        data, summary, rendered = self.build(1, render=True)
        self.assertTrue(data.startswith(b"%PDF-1.4\n"))
        self.assertTrue(data.rstrip().endswith(b"%%EOF"))
        self.assertIn(b"/Type /Catalog /Pages 2 0 R", data)
        self.assertIn(b"/Count 1", data)
        self.assertIn(b"/MediaBox [0 0 595.28 841.89]", data)
        self.assertEqual(len(re.findall(rb"/Type /Page\b", data)), 1)
        self.assertEqual(self.assert_xref(data), 6)  # 0 + Catalog + Pages + 3 个页对象
        self.assert_streams(data, 1)
        self.assertEqual(summary["bytes"], len(data))
        if rendered is not None:
            self.assertTrue(rendered, "系统图像栈无法渲染生成的 PDF")

    def test_three_pages(self):
        data, summary, _ = self.build(3)
        self.assertIn(b"/Count 3", data)
        self.assertEqual(len(re.findall(rb"/Type /Page\b", data)), 3)
        self.assertEqual(len(re.findall(rb"/Subtype /Image", data)), 3)
        kids = re.search(rb"/Kids \[([^]]+)\]", data).group(1)
        self.assertEqual(len(re.findall(rb"\d+ 0 R", kids)), 3)
        self.assertEqual(self.assert_xref(data), 12)
        self.assert_streams(data, 3)

    def test_empty_pages_rejected(self):
        _, summary, _ = self.build(1, render=False)
        self.assertTrue(summary["emptyThrows"], "buildPdf([]) 应抛错")

    def test_naming_weekday_and_globals(self):
        data, summary, _ = self.build(1)
        self.assertIn("2026-12-01", summary["filename"])
        self.assertIn("45次", summary["filename"])
        self.assertTrue(summary["filename"].endswith(".pdf"))
        self.assertEqual(summary["monday"], {"mon": 0, "fri": 4, "sat": 5, "sun": 6})
        self.assertEqual(summary["pagePt"], [595.28, 841.89])
        self.assertEqual(summary["pagePx"], {"width": 1190, "height": 1684})
        self.assertEqual(summary["metroGlobals"], ["MetroCore", "MetroPdf"])


if __name__ == "__main__":
    unittest.main()
