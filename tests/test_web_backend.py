# -*- coding: utf-8 -*-
"""web_backend（网页版本地后端）单元测试。

只用标准库 + 项目内模块；不依赖浏览器。运行：
    python -m unittest tests.test_web_backend -v
或：  python tests/test_web_backend.py

进度读写一律用临时文件，绝不碰真实的 image_viewer.json。
"""

import io
import json
import re
import os
import shutil
import struct
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
import urllib.request
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import web_backend as wb
from tests.make_web_fixtures import png, rar3  # 复用样本生成器，测试自带数据


def _write(path, data):
    with open(path, "wb") as f:
        f.write(data)


def http_get(url, token=None, headers=None):
    """返回 (status, headers, body_bytes)。偶发的 loopback 中断重试一次。"""
    if token:
        sep = "&" if "?" in url else "?"
        url += "%st=%s" % (sep, urllib.parse.quote(token))
    for attempt in range(2):
        req = urllib.request.Request(url, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()
        except (ConnectionError, OSError):
            if attempt:
                raise
            import time
            time.sleep(0.3)


def http_put(url, payload, token=None):
    body = json.dumps(payload).encode("utf-8")
    if token:
        url += ("%st=%s" % ("&" if "?" in url else "?", urllib.parse.quote(token)))
    req = urllib.request.Request(url, data=body, method="PUT",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


class FixtureCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="iv-backend-")
        self.book = os.path.join(self.tmp, "漫画")
        os.makedirs(os.path.join(self.book, "第1话"))
        os.makedirs(os.path.join(self.book, "第2话"))
        self.cover = png(120, 80, (34, 102, 136))
        self.p1 = png(100, 160, (17, 34, 51))
        self.p2 = png(100, 160, (68, 85, 102))
        _write(os.path.join(self.book, "00_cover.png"), self.cover)
        _write(os.path.join(self.book, "第1话", "01.png"), self.p1)
        _write(os.path.join(self.book, "第2话", "01.png"), self.p2)
        _write(os.path.join(self.book, "说明.txt"), b"x")

        self.cbz = os.path.join(self.tmp, "book.cbz")
        with zipfile.ZipFile(self.cbz, "w") as z:
            z.writestr("00_cover.png", self.cover, compress_type=zipfile.ZIP_STORED)
            z.writestr("第1话/01.png", self.p1)
            z.writestr("第1话/02.png", self.p1)
            z.writestr("__MACOSX/._00_cover.png", b"junk")
            z.writestr("scan.pdf", b"%PDF-1.4")

        self.cbr = os.path.join(self.tmp, "book.cbr")
        with open(self.cbr, "wb") as f:
            f.write(rar3([("00_cover.png", self.cover),
                          ("第1话/01.png", self.p1),
                          ("第1话/02.png", self.p2),
                          ("第2话/01.png", self.p1),
                          ("readme.txt", b"not an image")]))
        # 进度文件指向临时目录
        self._cfg = wb.CONFIG_PATH
        wb.CONFIG_PATH = os.path.join(self.tmp, "image_viewer.json")

    def tearDown(self):
        wb.CONFIG_PATH = self._cfg
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestGuards(FixtureCase):
    def test_is_servable_blocks_non_media(self):
        for p in ("a.exe", "image_viewer.json", "notes.txt", "a.py", "x.dll", "a.html", "a.docx"):
            self.assertFalse(wb.is_servable(p), p)
        # 压缩包/视频/PDF 都是要能读的（rar 由后端 rarfile+7-Zip 解）
        for p in ("a.png", "a.JPG", "a.cbz", "a.cbr", "a.rar", "a.zip", "a.pdf",
                  "a.mp4", "a.flac", "a.tif"):
            self.assertTrue(wb.is_servable(p), p)

    def test_read_file_refuses_arbitrary_path(self):
        secret = os.path.join(self.tmp, "secret.json")
        _write(secret, b'{"key":"leak"}')
        with self.assertRaises(PermissionError):
            wb.read_file(secret)
        with self.assertRaises(PermissionError):
            wb.read_file(os.path.join(self.tmp, "说明.txt"))

    def test_missing_file(self):
        with self.assertRaises(OSError):
            wb.read_file(os.path.join(self.tmp, "没有这个.png"))

    def test_list_dir_requires_directory(self):
        with self.assertRaises(NotADirectoryError):
            wb.list_dir(self.cbz)


class TestListDir(FixtureCase):
    def test_recursive_entries_and_kinds(self):
        r = wb.list_dir(self.book, recursive=True)
        rels = sorted(e["rel"] for e in r["entries"])
        self.assertEqual(rels, ["00_cover.png", "第1话/01.png", "第2话/01.png"])
        kinds = {e["rel"]: e["kind"] for e in r["entries"]}
        self.assertEqual(kinds["00_cover.png"], "image")
        for e in r["entries"]:
            self.assertTrue(os.path.isfile(e["path"]))
            self.assertGreater(e["size"], 0)

    def test_non_recursive_lists_dirs(self):
        r = wb.list_dir(self.book, recursive=False)
        by = {e["rel"]: e["kind"] for e in r["entries"]}
        self.assertEqual(by.get("第1话"), "dir")
        self.assertEqual(by.get("00_cover.png"), "image")
        self.assertNotIn("第1话/01.png", by)


class TestArchive(FixtureCase):
    def test_zip_entries_and_chapters(self):
        ents = wb.archive_entries(self.cbz)
        names = [e["name"] for e in ents]
        self.assertIn("第1话/01.png", names)
        self.assertNotIn("", names)
        chs = wb.archive_chapters(self.cbz)
        self.assertEqual([c["title"] for c in chs], ["根目录", "第1话"])
        self.assertEqual(len(chs[1]["sources"]), 2)

    def test_zip_read_entry(self):
        self.assertEqual(wb.archive_read(self.cbz, "00_cover.png"), self.cover)
        self.assertEqual(wb.archive_read(self.cbz, "第1话/01.png"), self.p1)
        with self.assertRaises(KeyError):
            wb.archive_read(self.cbz, "没有.png")

    def test_rar_entries_chapters_read(self):
        if wb.rarfile is None:
            self.skipTest("没装 rarfile")
        if not wb.configure_rar_tool():
            self.skipTest("本机没有 7-Zip / WinRAR，跳过 rar")
        names = [e["name"] for e in wb.archive_entries(self.cbr)]
        self.assertEqual(names, ["00_cover.png", "第1话/01.png", "第1话/02.png",
                                 "第2话/01.png", "readme.txt"])
        chs = wb.archive_chapters(self.cbr)
        self.assertEqual([c["title"] for c in chs], ["根目录", "第1话", "第2话"])
        self.assertEqual(wb.archive_read(self.cbr, "第1话/01.png"), self.p1)
        with self.assertRaises(Exception):
            wb.archive_read(self.cbr, "没有.png")

    def test_thumbnail_from_file_and_entry(self):
        if wb.Image is None:
            self.skipTest("没装 Pillow")
        for data in (wb.make_thumbnail(os.path.join(self.book, "第1话", "01.png"), width=64),
                     wb.make_thumbnail(self.cbz, "第1话/01.png", 64),
                     wb.make_thumbnail(self.cbr, "第1话/01.png", 64)):
            self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
            self.assertGreater(len(data), 50)
        with self.assertRaises(Exception):
            wb.make_thumbnail(os.path.join(self.book, "说明.txt"))


class TestRange(FixtureCase):
    @staticmethod
    def _slice(path, start, end):
        with open(path, "rb") as f:
            return f.read()[start:end]

    def test_range_slice(self):
        data, s, e, total = wb.read_file(self.cbz, 0, 10)
        self.assertEqual((s, e, total), (0, 9, os.path.getsize(self.cbz)))
        self.assertEqual(len(data), 10)
        data2, s2, e2, _ = wb.read_file(self.cbz, 100, 5)
        self.assertEqual((s2, e2), (100, 104))
        self.assertEqual(data2, self._slice(self.cbz, 100, 105))

    def test_range_past_eof(self):
        size = os.path.getsize(self.cbz)
        data, s, e, total = wb.read_file(self.cbz, size + 100)
        self.assertEqual(data, b"")
        self.assertEqual(total, size)


class TestProgress(FixtureCase):
    def test_roundtrip_creates_file(self):
        self.assertEqual(wb.progress_store(), {})
        wb.progress_save("C:/漫画/第1话", {"index": 7, "chapter": 2, "spread": True})
        got = wb.progress_store()
        self.assertEqual(got["C:/漫画/第1话"]["index"], 7)
        self.assertTrue(os.path.isfile(wb.CONFIG_PATH))

    def test_save_keeps_other_keys(self):
        wb.progress_save("a", {"index": 1})
        wb.progress_save("b", {"index": 2})
        self.assertEqual(sorted(wb.progress_store()), ["a", "b"])

    def test_bad_record_rejected(self):
        with self.assertRaises(ValueError):
            wb.progress_save("a", "不是对象")

    def test_corrupt_config_degrades(self):
        _write(wb.CONFIG_PATH, "{坏 json".encode("utf-8"))
        self.assertEqual(wb.progress_store(), {})


class TestCapabilities(unittest.TestCase):
    def test_shape(self):
        caps = wb.capabilities()
        for k in ("api", "rar", "pdf", "pillow", "extensions"):
            self.assertIn(k, caps)
        self.assertEqual(caps["api"], wb.API_VERSION)
        self.assertIsInstance(caps["rar"], bool)
        self.assertIn(".cbz", caps["extensions"])


class TestVideoServing(FixtureCase):
    """视频：Range（200/206/后缀/416）、Content-Type、旁挂字幕。"""

    @classmethod
    def setUpClass(cls):
        cls.httpd, cls.thread, cls.url = wb.serve(0, open_browser=False)
        cls.base = cls.url.rstrip("/")

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def setUp(self):
        super().setUp()
        self.token = wb.Handler.token
        self.vdir = os.path.join(self.tmp, "视频")
        os.makedirs(self.vdir)
        self.blob = bytes(range(256)) * 40            # 10240 字节，内容可定位
        self.mp4 = os.path.join(self.vdir, "电影.mp4")
        _write(self.mp4, self.blob)
        for ext in ("webm", "ogv", "mov", "m4v", "mkv", "avi"):
            _write(os.path.join(self.vdir, "x." + ext), b"0123456789")

    def _get(self, path, rng=None):
        u = self.base + "/api/data?path=" + urllib.parse.quote(path)
        return http_get(u, self.token, {"Range": rng} if rng else None)

    def test_parse_range_unit(self):
        self.assertIsNone(wb.parse_range("", 100))
        self.assertIsNone(wb.parse_range("items=0-1", 100))
        self.assertIsNone(wb.parse_range("bytes=0-1,5-6", 100))     # 多段：忽略 Range
        self.assertEqual(wb.parse_range("bytes=0-9", 100), (0, 9))
        self.assertEqual(wb.parse_range("bytes=90-", 100), (90, 99))
        self.assertEqual(wb.parse_range("bytes=90-500", 100), (90, 99))   # 终点越界按文件尾截断
        self.assertEqual(wb.parse_range("bytes=-10", 100), (90, 99))
        self.assertEqual(wb.parse_range("bytes=-500", 100), (0, 99))
        for bad in ("bytes=100-", "bytes=5-2", "bytes=-0", "bytes=abc", "bytes=-", "bytes=1-x"):
            with self.assertRaises(wb.RangeNotSatisfiable, msg=bad):
                wb.parse_range(bad, 100)

    def test_full_response_has_accept_ranges_and_mime(self):
        st, hdr, body = self._get(self.mp4)
        self.assertEqual((st, body), (200, self.blob))
        self.assertEqual(hdr["Accept-Ranges"], "bytes")
        self.assertEqual(hdr["Content-Type"], "video/mp4")
        self.assertEqual(hdr["Content-Length"], str(len(self.blob)))

    def test_partial_range(self):
        st, hdr, body = self._get(self.mp4, "bytes=100-199")
        self.assertEqual(st, 206)
        self.assertEqual(body, self.blob[100:200])
        self.assertEqual(hdr["Content-Range"], "bytes 100-199/%d" % len(self.blob))
        self.assertEqual(hdr["Content-Length"], "100")
        self.assertEqual(hdr["Accept-Ranges"], "bytes")

    def test_open_ended_and_suffix_range(self):
        n = len(self.blob)
        st, hdr, body = self._get(self.mp4, "bytes=%d-" % (n - 50))
        self.assertEqual((st, body), (206, self.blob[-50:]))
        self.assertEqual(hdr["Content-Range"], "bytes %d-%d/%d" % (n - 50, n - 1, n))
        st, hdr, body = self._get(self.mp4, "bytes=-30")
        self.assertEqual((st, body), (206, self.blob[-30:]))
        self.assertEqual(hdr["Content-Range"], "bytes %d-%d/%d" % (n - 30, n - 1, n))

    def test_range_start_zero_is_206(self):
        """<video> 常先发 bytes=0-，必须回 206 + Content-Range，Chrome/Safari 才认为可拖动。"""
        st, hdr, body = self._get(self.mp4, "bytes=0-")
        self.assertEqual((st, body), (206, self.blob))
        self.assertTrue(hdr["Content-Range"].startswith("bytes 0-"))

    def test_invalid_range_416(self):
        n = len(self.blob)
        for bad in ("bytes=%d-" % n, "bytes=99999-100000", "bytes=50-10", "bytes=-0", "bytes=zz"):
            st, hdr, _ = self._get(self.mp4, bad)
            self.assertEqual(st, 416, bad)
            self.assertEqual(hdr["Content-Range"], "bytes */%d" % n, bad)

    def test_cache_control_only_on_video(self):
        st, hdr, _ = self._get(self.mp4)
        self.assertIn("max-age=60", hdr.get("Cache-Control", ""))
        st, hdr, _ = http_get(self.base + "/api/data?path=" + urllib.parse.quote(os.path.join(self.book, "00_cover.png")), self.token)
        self.assertEqual(st, 200)
        self.assertNotIn("Cache-Control", hdr)

    def test_head_has_no_body(self):
        u = self.base + "/api/data?path=" + urllib.parse.quote(self.mp4) + "&t=" + urllib.parse.quote(self.token)
        req = urllib.request.Request(u, method="HEAD", headers={"Range": "bytes=0-9"})
        with urllib.request.urlopen(req, timeout=10) as r:
            self.assertEqual(r.status, 206)
            self.assertEqual(r.headers["Content-Length"], "10")
            self.assertEqual(r.read(), b"")

    def test_content_types_by_extension(self):
        want = {"webm": "video/webm", "ogv": "video/ogg", "mov": "video/quicktime", "m4v": "video/mp4",
                "mkv": "video/x-matroska", "avi": "video/x-msvideo"}
        for ext, mime in want.items():
            st, hdr, _ = self._get(os.path.join(self.vdir, "x." + ext))
            self.assertEqual((st, hdr["Content-Type"]), (200, mime), ext)

    def test_video_needs_token_and_whitelist(self):
        u = self.base + "/api/data?path=" + urllib.parse.quote(self.mp4)
        self.assertEqual(http_get(u)[0], 403)
        txt = os.path.join(self.vdir, "电影.txt")
        _write(txt, b"x")
        self.assertEqual(self._get(txt)[0], 400)

    def test_ls_marks_video_kind(self):
        u = self.base + "/api/ls?recursive=0&path=" + urllib.parse.quote(self.vdir)
        st, _, body = http_get(u, self.token)
        kinds = {e["name"]: e["kind"] for e in json.loads(body)["entries"]}
        self.assertEqual(kinds["电影.mp4"], "video")
        self.assertEqual(kinds["x.mkv"], "video")

    def test_resume_roundtrip_shares_desktop_key(self):
        u = self.base + "/api/videoresume?path=" + urllib.parse.quote(self.mp4)
        self.assertEqual(json.loads(http_get(u, self.token)[2])["ms"], None)
        st, _ = http_put(u, {"path": self.mp4, "ms": 65000, "length": 600000}, self.token)
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(http_get(u, self.token)[2])["ms"], 65000)
        # 与桌面版同一个字段：_video_resume_[规范化绝对路径] = 毫秒
        self.assertEqual(wb.progress_store()["_video_resume_"][os.path.normcase(os.path.abspath(self.mp4))], 65000)
        # 别的 key 不被碰
        wb.progress_save("book", {"index": 3})
        http_put(u, {"path": self.mp4, "ms": 70000, "length": 600000}, self.token)
        self.assertEqual(wb.progress_store()["book"]["index"], 3)
        # 快到结尾 / 开头 3 秒内 -> 清除
        http_put(u, {"path": self.mp4, "ms": 598000, "length": 600000}, self.token)
        self.assertIsNone(wb.video_resume_get(self.mp4))

    def test_resume_rejects_non_video(self):
        u = self.base + "/api/videoresume?path=" + urllib.parse.quote(os.path.join(self.book, "00_cover.png"))
        self.assertEqual(http_get(u, self.token)[0], 400)
        st, _ = http_put(u, {"path": os.path.join(self.book, "00_cover.png"), "ms": 9000}, self.token)
        self.assertEqual(st, 400)

    def test_sidecar_subtitles_list_and_read(self):
        _write(os.path.join(self.vdir, "电影.srt"), ("1" + chr(10) + "00:00:01,000 --> 00:00:02,000" + chr(10) + "你好" + chr(10)).encode("utf-8"))
        _write(os.path.join(self.vdir, "电影.zh.vtt"), b"WEBVTT")
        _write(os.path.join(self.vdir, "别的.srt"), b"nope")
        base = self.base + "/api/subtitle?path=" + urllib.parse.quote(self.mp4)
        st, _, body = http_get(base, self.token)
        self.assertEqual(st, 200)
        self.assertEqual([s["name"] for s in json.loads(body)["subs"]], ["电影.srt", "电影.zh.vtt"])
        st, _, raw = http_get(base + "&name=" + urllib.parse.quote("电影.srt"), self.token)
        self.assertEqual(st, 200)
        self.assertIn("你好".encode("utf-8"), raw)

    def test_sidecar_subtitle_rejects_unlisted_and_traversal(self):
        _write(os.path.join(self.vdir, "别的.srt"), b"nope")
        base = self.base + "/api/subtitle?path=" + urllib.parse.quote(self.mp4)
        for name in ("别的.srt", "../漫画/说明.txt", "..%sx.srt" % chr(92), "电影.mp4"):
            st, _, _ = http_get(base + "&name=" + urllib.parse.quote(name), self.token)
            self.assertEqual(st, 400, name)
        # path 不是视频 -> 不能借这个接口读别的目录
        u = self.base + "/api/subtitle?path=" + urllib.parse.quote(os.path.join(self.book, "00_cover.png"))
        self.assertEqual(http_get(u, self.token)[0], 400)
        self.assertEqual(http_get(base)[0], 403)


class TestAListLikeRelay(FixtureCase):
    """AList 风格的 WebDAV：文件 GET 302 到 CDN、上游忽略 Range / 没有长度、PROPFIND 的 href 形态。"""

    BLOB = bytes(range(256)) * 40

    @classmethod
    def setUpClass(cls):
        cls.httpd, cls.thread, cls.url = wb.serve(0, open_browser=False)
        cls.base = cls.url.rstrip("/")

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def setUp(self):
        super().setUp()
        self.token = wb.Handler.token
        wb._remote_cache.clear()
        self._stop = []

    def tearDown(self):
        for f in self._stop:
            f()
        wb._remote_cache.clear()
        super().tearDown()

    def _dav(self, **kw):
        from tests.fake_webdav import FakeWebDav
        files = {"/dav/百度网盘/电影/大片.mp4": self.BLOB, "/dav/百度网盘/电影/大片.srt": b"1"}
        dav = FakeWebDav(files, user="u", pw="p", **kw)
        root = dav.start()
        self._stop.append(dav.stop)
        st, body = http_post(self.base + "/api/remote/config",
                             {"base_url": root, "username": "u", "password": "p"}, token=self.token)
        self.assertEqual(st, 200, body)
        return dav, root

    def _u(self, path="/dav/百度网盘/电影/大片.mp4"):
        return self.base + "/api/remote/data?path=" + urllib.parse.quote(path)

    def test_302_to_cdn_follows_without_leaking_auth_and_keeps_range(self):
        from tests.fake_webdav import FakeCdn
        cdn = FakeCdn({"/dav/百度网盘/电影/大片.mp4": self.BLOB})
        cdn.start()
        self._stop.append(cdn.stop)
        dav, _ = self._dav(cdn=cdn)
        st, hdr, body = http_get(self._u(), self.token, {"Range": "bytes=100-199"})
        self.assertEqual((st, body), (206, self.BLOB[100:200]))
        self.assertEqual(hdr["Content-Range"], "bytes 100-199/%d" % len(self.BLOB))
        self.assertEqual(hdr["Content-Length"], "100")
        self.assertEqual(hdr["Content-Type"], "video/mp4")
        st, hdr, body = http_get(self._u(), self.token)
        self.assertEqual((st, body), (200, self.BLOB))
        # CDN 收到了 Range，但绝没收到 WebDAV 的 Authorization
        self.assertTrue(cdn.requests)
        for _path, heads in cdn.requests:
            self.assertNotIn("authorization", heads)
        self.assertEqual(cdn.requests[0][1].get("range"), "bytes=100-199")
        # WebDAV 这边确实带过凭据（否则不会 302）
        self.assertTrue(any(m == "GET" for m, _ in dav.requests))

    def test_cdn_error_is_a_message_not_a_hang(self):
        from tests.fake_webdav import FakeCdn
        cdn = FakeCdn({})                       # CDN 上没有这个文件 -> 404
        cdn.start()
        self._stop.append(cdn.stop)
        self._dav(cdn=cdn)
        st, _, body = http_get(self._u(), self.token)
        self.assertEqual(st, 404)
        self.assertFalse(json.loads(body)["ok"])

    def test_upstream_ignores_range_relay_slices_it(self):
        self._dav(ignore_range=True)
        n = len(self.BLOB)
        st, hdr, body = http_get(self._u(), self.token, {"Range": "bytes=1000-1099"})
        self.assertEqual((st, body), (206, self.BLOB[1000:1100]))
        self.assertEqual(hdr["Content-Range"], "bytes 1000-1099/%d" % n)
        self.assertEqual(hdr["Content-Length"], "100")
        st, hdr, body = http_get(self._u(), self.token, {"Range": "bytes=-50"})
        self.assertEqual((st, body), (206, self.BLOB[-50:]))
        st, hdr, _ = http_get(self._u(), self.token, {"Range": "bytes=%d-" % n})
        self.assertEqual(st, 416)
        st, _, body = http_get(self._u(), self.token)
        self.assertEqual((st, body), (200, self.BLOB))

    def test_upstream_without_content_length_streams_and_closes(self):
        self._dav(no_length=True)
        st, hdr, body = http_get(self._u(), self.token)
        self.assertEqual((st, body), (200, self.BLOB))
        self.assertNotIn("Content-Length", hdr)
        self.assertEqual(hdr.get("Accept-Ranges"), "none")
        st, hdr, body = http_get(self._u(), self.token, {"Range": "bytes=10-19"})
        self.assertEqual((st, body), (200, self.BLOB))          # 不知道总长：老实回整个，不假装 206

    # ---------- 云端视频续播点 ----------
    def _ru(self, remote):
        return self.base + "/api/videoresume?remote=" + urllib.parse.quote(remote)

    def test_remote_resume_roundtrip_key_shape_and_no_secrets(self):
        dav, root = self._dav()
        vp = "/dav/百度网盘/电影/大片.mp4"
        st, _, body = http_get(self._ru(vp), self.token)
        self.assertEqual((st, json.loads(body)["ms"]), (200, None))
        st, _ = http_put(self.base + "/api/videoresume", {"remote": vp, "ms": 125000, "length": 600000}, self.token)
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(http_get(self._ru(vp), self.token)[2])["ms"], 125000)
        host = urllib.parse.urlsplit(root).netloc
        store = wb.progress_store()["_video_resume_"]
        self.assertEqual(store, {"dav:%s/dav/百度网盘/电影/大片.mp4" % host: 125000})
        raw = json.dumps(wb.progress_store(), ensure_ascii=False)
        self.assertNotIn("u:p@", raw)
        # 百分号编码 / 带 query / 带 .. 都归一到同一个 key
        enc = urllib.parse.quote(vp)
        self.assertEqual(json.loads(http_get(self._ru(enc + "?sign=abc"), self.token)[2])["ms"], 125000)
        self.assertEqual(json.loads(http_get(self._ru("/dav/x/../百度网盘/电影/大片.mp4"), self.token)[2])["ms"], 125000)
        # 看到最后 3 秒内 -> 清除
        http_put(self.base + "/api/videoresume", {"remote": vp, "ms": 599000, "length": 600000}, self.token)
        self.assertEqual(wb.progress_store()["_video_resume_"], {})

    def test_remote_resume_key_cannot_collide_with_local(self):
        self._dav()
        local = os.path.join(self.tmp, "a.mp4")
        _write(local, b"x")
        wb.video_resume_save(local, 70000, 600000)
        http_put(self.base + "/api/videoresume", {"remote": "/dav/百度网盘/电影/大片.mp4", "ms": 80000, "length": 600000}, self.token)
        keys = list(wb.progress_store()["_video_resume_"])
        self.assertEqual(len(keys), 2)
        self.assertEqual(len([k for k in keys if k.startswith("dav:")]), 1)
        self.assertEqual(wb.video_resume_get(local), 70000)

    def test_remote_resume_validation(self):
        self._dav()
        put = lambda body: http_put(self.base + "/api/videoresume", body, self.token)[0]
        vp = "/dav/百度网盘/电影/大片.mp4"
        self.assertEqual(put({"remote": vp, "ms": -5, "length": 100}), 400)
        self.assertEqual(put({"remote": vp, "ms": 10 ** 12, "length": 0}), 400)
        self.assertEqual(put({"remote": vp, "ms": "abc", "length": 0}), 400)
        self.assertEqual(put({"remote": vp, "ms": True, "length": 0}), 400)
        self.assertEqual(put({"remote": vp, "ms": 5000, "length": [1]}), 400)
        self.assertEqual(put({"remote": "/dav/说明.txt", "ms": 50000, "length": 0}), 400)       # 不是视频
        self.assertEqual(put({"remote": "/dav/" + "a" * 3000 + ".mp4", "ms": 50000, "length": 0}), 400)
        self.assertEqual(put({"remote": "/dav/a\x00.mp4", "ms": 50000, "length": 0}), 400)
        self.assertEqual(http_get(self._ru("/dav/说明.txt"), self.token)[0], 400)
        self.assertEqual(wb.progress_store().get("_video_resume_", {}), {})
        # 本机路径的输入也一样校验
        local = os.path.join(self.tmp, "b.mp4")
        _write(local, b"x")
        self.assertEqual(put({"path": local, "ms": -1, "length": 0}), 400)
        # 要 token
        self.assertEqual(http_get(self._ru(vp))[0], 403)

    def test_remote_resume_needs_configured_webdav(self):
        wb.remote_clear_config()
        st, _, _ = http_get(self._ru("/dav/a.mp4"), self.token)
        self.assertEqual(st, 400)
        st, _ = http_put(self.base + "/api/videoresume", {"remote": "/dav/a.mp4", "ms": 50000}, self.token)
        self.assertEqual(st, 400)

    def test_resume_store_is_capped(self):
        old = wb.RESUME_MAX_KEYS
        wb.RESUME_MAX_KEYS = 3
        try:
            for i in range(5):
                wb.video_resume_save(key="dav:h/%d.mp4" % i, position_ms=10000 + i, length_ms=0)
            self.assertEqual(list(wb.progress_store()["_video_resume_"]), ["dav:h/2.mp4", "dav:h/3.mp4", "dav:h/4.mp4"])
        finally:
            wb.RESUME_MAX_KEYS = old

    # ---------- 云端字幕 ----------
    def test_remote_sidecar_subtitle_listing_and_bytes(self):
        """AList 风格目录：中文名、空格、方括号、语言后缀；字幕经中转原样给出（GBK 字节不被改）。"""
        from tests.fake_webdav import FakeWebDav
        gbk = "1\r\n00:00:01,000 --> 00:00:02,000\r\n你好，世界\r\n".encode("gbk")
        d = "/dav/天翼云盘/[字幕组] 电影 (2020)/"
        files = {
            d + "S01E01 第一集.mkv": self.BLOB,
            d + "S01E01 第一集.zh.srt": gbk,
            d + "S01E01 第一集.chs.ass": b"[Events]\n",
            d + "S01E01 第一集.en.srt": b"1",
            d + "S01E01 第一集.srt": b"1",
            d + "别的电影.srt": b"1",
            d + "封面.jpg": b"jpg",
            d + "大字幕.mp4": self.BLOB,
            d + "大字幕.srt": b"x" * (wb.SUBTITLE_MAX_BYTES + 10),
        }
        dav = FakeWebDav(files, user="u", pw="p", trailing_slash_dirs=True)
        root = dav.start()
        self._stop.append(dav.stop)
        st, _ = http_post(self.base + "/api/remote/config", {"base_url": root, "username": "u", "password": "p"}, token=self.token)
        self.assertEqual(st, 200)
        st, _, body = http_get(self.base + "/api/remote/ls?path=" + urllib.parse.quote(d), self.token)
        ents = {e["name"]: e for e in json.loads(body)["entries"]}
        self.assertEqual(ents["S01E01 第一集.mkv"]["kind"], "video")
        for n in ("S01E01 第一集.zh.srt", "S01E01 第一集.chs.ass", "S01E01 第一集.en.srt", "S01E01 第一集.srt"):
            self.assertEqual(ents[n]["kind"], "subtitle", n)
        # 列出来的 path 直接取字节
        st, hdr, data = http_get(self._u(ents["S01E01 第一集.zh.srt"]["path"]), self.token)
        self.assertEqual((st, data), (200, gbk))
        # 太大的字幕：明确的错误，不灌给浏览器
        st, _, body = http_get(self._u(d + "大字幕.srt"), self.token)
        self.assertEqual(st, 413)
        self.assertIn("太大", json.loads(body)["error"])

    def test_local_sidecar_names_with_spaces_brackets_and_suffixes(self):
        vd = os.path.join(self.tmp, "[组] 电影 (2020)")
        os.makedirs(vd)
        v = os.path.join(vd, "S01E01 第一集.mkv")
        _write(v, b"x")
        for n in ("S01E01 第一集.zh.srt", "S01E01 第一集.CHS.ass", "S01E01 第一集.en.vtt", "S01E01 第一集.srt",
                  "S01E01 第一集X.srt", "别的.srt", "S01E01 第一集.txt"):
            _write(os.path.join(vd, n), b"1")
        names = [x["name"] for x in wb.find_sidecar_subtitles(v)]
        self.assertEqual(sorted(names), sorted(["S01E01 第一集.zh.srt", "S01E01 第一集.CHS.ass",
                                               "S01E01 第一集.en.vtt", "S01E01 第一集.srt"]))
        self.assertEqual(wb.read_sidecar_subtitle(v, "S01E01 第一集.zh.srt"), b"1")

    def test_propfind_alist_style_hrefs(self):
        """目录 href 带尾斜杠 + 中文 + /dav 前缀；绝对 URL 的 href 也认。"""
        for kw in ({"trailing_slash_dirs": True}, {"trailing_slash_dirs": True, "absolute_href": True}):
            wb._remote_cache.clear()
            dav, root = self._dav(**kw)
            st, _, body = http_get(self.base + "/api/remote/ls?path=" + urllib.parse.quote("/dav"), self.token)
            self.assertEqual(st, 200, kw)
            ents = json.loads(body)["entries"]
            self.assertEqual([(e["name"], e["kind"]) for e in ents], [("百度网盘", "dir")], kw)
            sub = ents[0]["path"]
            self.assertNotIn("://", sub)
            st, _, body = http_get(self.base + "/api/remote/ls?path=" + urllib.parse.quote(sub), self.token)
            ents = json.loads(body)["entries"]
            self.assertEqual([(e["name"], e["kind"]) for e in ents], [("电影", "dir")], kw)
            st, _, body = http_get(self.base + "/api/remote/ls?path=" + urllib.parse.quote(ents[0]["path"]), self.token)
            kinds = {e["name"]: e["kind"] for e in json.loads(body)["entries"]}
            self.assertEqual(kinds, {"大片.mp4": "video", "大片.srt": "subtitle"}, kw)
            # 列出来的 path 直接拿去播（往返不丢字）
            vid = [e for e in json.loads(body)["entries"] if e["kind"] == "video"][0]["path"]
            st, _, data = http_get(self._u(vid), self.token, {"Range": "bytes=0-9"})
            self.assertEqual((st, data), (206, self.BLOB[:10]), kw)
            dav.stop()

    def test_dav_proxy_for_shelf(self):
        """书架在后端模式：/api/dav/<token>/<相对路径> 代理 PROPFIND / GET(Range)，href 换成代理前缀，账号不下发，令牌错回 403。"""
        for kw in ({}, {"trailing_slash_dirs": True, "absolute_href": True}):
            wb._remote_cache.clear()
            dav, root = self._dav(**kw)
            base = self.base + "/api/dav/" + urllib.parse.quote(self.token)
            # 书架账号和「云端」账号分开存：只配了云端时，书架代理不能偷用它
            with self.assertRaises(urllib.error.HTTPError) as cm0:
                urllib.request.urlopen(urllib.request.Request(base + "/", method="PROPFIND"), timeout=10)
            self.assertEqual(cm0.exception.code, 404)
            st, body = http_post(self.base + "/api/shelf/config",
                                 {"base_url": root, "username": "u", "password": "p"}, token=self.token)
            self.assertEqual(st, 200, body)
            st, _, body = http_get(self.base + "/api/shelf/config", self.token)
            self.assertTrue(json.loads(body)["connected"] and "password" not in json.loads(body))
            rel = "/" + urllib.parse.quote("百度网盘") + "/" + urllib.parse.quote("电影") + "/"
            req = urllib.request.Request(base + rel, method="PROPFIND", headers={"Depth": "1"},
                                         data=b'<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop><d:resourcetype/></d:prop></d:propfind>')
            with urllib.request.urlopen(req, timeout=10) as r:
                self.assertEqual(r.status, 207, kw)
                xml = r.read().decode("utf-8")
            hrefs = re.findall(r"<(?:\w+:)?href>([^<]*)<", xml)
            self.assertTrue(hrefs and all(h.startswith("/api/dav/" + urllib.parse.quote(self.token) + "/") for h in hrefs), (hrefs, kw))
            self.assertTrue(any(urllib.parse.unquote(h).endswith("大片.mp4") for h in hrefs), hrefs)
            self.assertNotIn("Authorization", xml)
            st, _, data = http_get(base + rel + urllib.parse.quote("大片.mp4"), None, {"Range": "bytes=0-9"})
            self.assertEqual((st, data), (206, self.BLOB[:10]), kw)
            bad = urllib.request.Request(self.base + "/api/dav/nope" + rel, method="PROPFIND")
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(bad, timeout=10)
            self.assertEqual(cm.exception.code, 403)
            st, _ = http_post(self.base + "/api/shelf/disconnect", {}, token=self.token)
            self.assertEqual(st, 200)
            dav.stop()


class TestHttpApi(FixtureCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd, cls.thread, cls.url = wb.serve(0, open_browser=False)
        cls.base = cls.url.rstrip("/")

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def setUp(self):
        super().setUp()
        # 每个用例重新取 token（serve 里是类属性）
        self.token = wb.Handler.token

    def test_html_has_token(self):
        st, _, body = http_get(self.base + "/")
        self.assertEqual(st, 200)
        self.assertIn(b"__IV_TOKEN", body)
        self.assertIn(self.token.encode(), body)
        self.assertIn(b"<script id=\"iv-core\">", body)

    def test_ping_is_public(self):
        st, _, body = http_get(self.base + "/api/ping")
        self.assertEqual(st, 200)
        j = json.loads(body)
        self.assertTrue(j["ok"])
        self.assertEqual(j["token"], self.token)

    def test_pdfjs_static_route(self):
        # 后端模式下 PDF 要走浏览器端 pdf.js，所以后端得托管 vendor/pdfjs（只读、限目录内）
        self.assertTrue(json.loads(http_get(self.base + "/api/ping")[2])["pdfjs"])
        st, hd, body = http_get(self.base + "/vendor/pdfjs/pdf.min.js")
        self.assertEqual(st, 200)
        self.assertIn("javascript", hd.get("Content-Type", ""))
        self.assertGreater(len(body), 1000)
        for bad in ("/vendor/pdfjs/../../web_backend.py", "/vendor/pdfjs/%2e%2e/%2e%2e/web_backend.py",
                    "/vendor/pdfjs/C:/Windows/win.ini", "/vendor/pdfjs/nope.js", "/vendor/pdfjs/"):
            self.assertEqual(http_get(self.base + bad)[0], 404, bad)

    def test_tts_relay_forwards_bearer_and_body(self):
        import http.server, threading
        seen = {}

        class Up(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                seen["auth"], seen["path"], seen["body"] = self.headers.get("Authorization"), self.path, self.rfile.read(n)
                ok = seen["auth"] == "Bearer good"
                data = b"MP3DATA" if ok else b'{"error":"bad token"}'
                self.send_response(200 if ok else 401)
                self.send_header("Content-Type", "audio/mpeg" if ok else "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        up = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Up)
        threading.Thread(target=up.serve_forever, daemon=True).start()
        old = os.environ.get("IV_TTS_BASE")
        os.environ["IV_TTS_BASE"] = "http://127.0.0.1:%d" % up.server_address[1]
        try:
            def post(path, auth, body=b'{"text":"hi"}'):
                req = urllib.request.Request(self.base + path, data=body, method="POST",
                                             headers={"Authorization": auth, "Content-Type": "application/json"})
                try:
                    with urllib.request.urlopen(req, timeout=10) as r:
                        return r.status, r.read()
                except urllib.error.HTTPError as e:
                    return e.code, e.read()
            # 注意：不带后端的 t= 令牌也能走（浏览器 fetch 只带用户自己的 Bearer）
            self.assertEqual(post("/tts/v1/speak", "Bearer good"), (200, b"MP3DATA"))
            self.assertEqual(seen["path"], "/tts/v1/speak")
            self.assertEqual(seen["body"], b'{"text":"hi"}')
            self.assertEqual(post("/tts/v1/speak", "Bearer bad")[0], 401)       # 上游状态码原样回传
            self.assertEqual(post("/tts/v1/evil", "Bearer good")[0], 404)        # 只放行 speak/voices/usage
            self.assertEqual(post("/tts/v1/speak", "Bearer good", b"x" * 9000)[0], 413)
        finally:
            up.shutdown()
            if old is None: os.environ.pop("IV_TTS_BASE", None)
            else: os.environ["IV_TTS_BASE"] = old

    def test_ocr_relay_forwards_bearer_big_body_retry_after_and_keeps_tts_cap(self):
        import http.server, threading
        seen = {}

        class Up(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def _reply(self, code, data, extra=None):
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                seen["get"] = (self.path, self.headers.get("Authorization"))
                self._reply(200, b'{"pagesToday":3,"pagesLimit":300}')

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                seen["auth"], seen["path"], seen["n"] = self.headers.get("Authorization"), self.path, len(self.rfile.read(n))
                if self.headers.get("Authorization") == "Bearer slow":
                    return self._reply(429, b'{"code":"rate_limited","retryAfter":2}', {"Retry-After": "2"})
                self._reply(200, b'{"text":"ok"}')

        up = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Up)
        threading.Thread(target=up.serve_forever, daemon=True).start()
        old = os.environ.get("IV_TTS_BASE")
        os.environ["IV_TTS_BASE"] = "http://127.0.0.1:%d" % up.server_address[1]
        try:
            def post(path, auth, body):
                req = urllib.request.Request(self.base + path, data=body, method="POST",
                                             headers={"Authorization": auth, "Content-Type": "application/json"})
                try:
                    with urllib.request.urlopen(req, timeout=10) as r:
                        return r.status, r.read(), r.headers
                except urllib.error.HTTPError as e:
                    return e.code, e.read(), e.headers
            big = b"x" * (1500 * 1024)                                           # 一页 JPEG 的 base64 体量：ocr 放行
            st, body, _ = post("/ocr/v1/page", "Bearer good", big)
            self.assertEqual((st, body), (200, b'{"text":"ok"}'))
            self.assertEqual((seen["path"], seen["auth"], seen["n"]), ("/ocr/v1/page", "Bearer good", len(big)))
            try:                                                                  # ocr 上限 2MB：超了回 413（Windows 上客户端还在发体时可能直接被断开）
                self.assertEqual(post("/ocr/v1/page", "Bearer good", b"x" * (2 * 1024 * 1024 + 1))[0], 413)
            except (ConnectionError, urllib.error.URLError):
                pass
            self.assertEqual(seen["n"], len(big))                                  # 超限的体没有被转发
            st, _, hd = post("/ocr/v1/page", "Bearer slow", b"{}")
            self.assertEqual((st, hd.get("Retry-After")), (429, "2"))             # 上游状态码和 Retry-After 原样回传
            self.assertEqual(post("/ocr/v1/evil", "Bearer good", b"{}")[0], 404)  # 只放行 page / usage
            self.assertEqual(post("/tts/v1/speak", "Bearer good", b"x" * 9000)[0], 413)   # tts 的 8KB 上限不变
            req = urllib.request.Request(self.base + "/ocr/v1/usage", headers={"Authorization": "Bearer good"})
            with urllib.request.urlopen(req, timeout=10) as r:
                self.assertEqual((r.status, json.loads(r.read())["pagesLimit"]), (200, 300))
            self.assertEqual(seen["get"], ("/ocr/v1/usage", "Bearer good"))
        finally:
            up.shutdown()
            if old is None: os.environ.pop("IV_TTS_BASE", None)
            else: os.environ["IV_TTS_BASE"] = old

    def test_translate_relay_forwards_bearer_body_and_caps(self):
        import http.server, threading
        seen = {}

        class Up(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def do_GET(self):
                seen["get"] = (self.path, self.headers.get("Authorization"))
                data = b'{"sentencesToday":1,"sentencesLimit":1000}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                seen["auth"], seen["path"], seen["body"] = self.headers.get("Authorization"), self.path, self.rfile.read(n)
                data = b'{"text":"ok"}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        up = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Up)
        threading.Thread(target=up.serve_forever, daemon=True).start()
        old = os.environ.get("IV_TTS_BASE")
        os.environ["IV_TTS_BASE"] = "http://127.0.0.1:%d" % up.server_address[1]
        try:
            def post(path, auth, body):
                req = urllib.request.Request(self.base + path, data=body, method="POST",
                                             headers={"Authorization": auth, "Content-Type": "application/json"})
                try:
                    with urllib.request.urlopen(req, timeout=10) as r:
                        return r.status, r.read()
                except urllib.error.HTTPError as e:
                    return e.code, e.read()
            body = b'{"text":"hi","provider":"qwen","target":"auto"}'
            self.assertEqual(post("/translate/v1/tr", "Bearer good", body), (200, b'{"text":"ok"}'))
            self.assertEqual((seen["path"], seen["auth"], seen["body"]), ("/translate/v1/tr", "Bearer good", body))
            self.assertEqual(post("/translate/v1/evil", "Bearer good", b"{}")[0], 404)   # 只放行 tr / usage
            try:
                self.assertEqual(post("/translate/v1/tr", "Bearer good", b"x" * (64 * 1024 + 1))[0], 413)
            except (ConnectionError, urllib.error.URLError):
                pass
            req = urllib.request.Request(self.base + "/translate/v1/usage", headers={"Authorization": "Bearer good"})
            with urllib.request.urlopen(req, timeout=10) as r:
                self.assertEqual((r.status, json.loads(r.read())["sentencesLimit"]), (200, 1000))
            self.assertEqual(seen["get"], ("/translate/v1/usage", "Bearer good"))
        finally:
            up.shutdown()
            if old is None: os.environ.pop("IV_TTS_BASE", None)
            else: os.environ["IV_TTS_BASE"] = old

    def test_api_requires_token(self):
        st, _, body = http_get(self.base + "/api/ls?path=" + urllib.parse.quote(self.book))
        self.assertEqual(st, 403)
        self.assertIn("token", json.loads(body)["error"])

    def test_ls_over_http(self):
        st, _, body = http_get(self.base + "/api/ls?path=" + urllib.parse.quote(self.book), self.token)
        self.assertEqual(st, 200)
        j = json.loads(body)
        self.assertEqual(sorted(e["rel"] for e in j["entries"]),
                         ["00_cover.png", "第1话/01.png", "第2话/01.png"])

    def test_data_file_and_entry(self):
        u = self.base + "/api/data?path=" + urllib.parse.quote(os.path.join(self.book, "00_cover.png"))
        st, hdr, body = http_get(u, self.token)
        self.assertEqual((st, body), (200, self.cover))
        self.assertTrue(hdr["Content-Type"].startswith("image/"))
        u2 = (self.base + "/api/data?path=" + urllib.parse.quote(self.cbz)
              + "&entry=" + urllib.parse.quote("第1话/01.png"))
        st2, _, body2 = http_get(u2, self.token)
        self.assertEqual((st2, body2), (200, self.p1))

    def test_data_rejects_non_media(self):
        cfg = os.path.join(self.tmp, "secret.txt")
        _write(cfg, b"nope")
        st, _, _ = http_get(self.base + "/api/data?path=" + urllib.parse.quote(cfg), self.token)
        self.assertEqual(st, 400)

    def test_data_range(self):
        u = self.base + "/api/data?path=" + urllib.parse.quote(self.cbz) + "&range=bytes=0-9"
        st, hdr, body = http_get(u, self.token)
        self.assertEqual(st, 206)
        self.assertEqual(len(body), 10)
        self.assertIn("/%d" % os.path.getsize(self.cbz), hdr["Content-Range"])

    def test_thumb_over_http(self):
        if wb.Image is None:
            self.skipTest("没装 Pillow")
        u = (self.base + "/api/thumb?path=" + urllib.parse.quote(self.cbz)
             + "&entry=" + urllib.parse.quote("第1话/01.png") + "&w=48")
        st, hdr, body = http_get(u, self.token)
        self.assertEqual(st, 200)
        self.assertEqual(hdr["Content-Type"], "image/png")
        self.assertEqual(body[:8], b"\x89PNG\r\n\x1a\n")

    def test_archive_over_http(self):
        st, _, body = http_get(self.base + "/api/archive?path=" + urllib.parse.quote(self.cbz), self.token)
        j = json.loads(body)
        self.assertEqual(st, 200)
        self.assertEqual([c["title"] for c in j["chapters"]], ["根目录", "第1话"])

    def test_progress_get_put(self):
        st, _, body = http_get(self.base + "/api/progress", self.token)
        self.assertEqual(json.loads(body)["books"], {})
        st2, _ = http_put(self.base + "/api/progress",
                          {"key": self.book.replace("\\", "/"),
                           "record": {"index": 3, "chapter": 1, "trim": True}}, self.token)
        self.assertEqual(st2, 200)
        st3, _, body3 = http_get(self.base + "/api/progress", self.token)
        books = json.loads(body3)["books"]
        self.assertEqual(books[self.book.replace("\\", "/")]["index"], 3)

    def test_all_path_endpoints_guard_extension(self):
        """任何拿 path 的接口都不能被用来读非媒体文件（目录列表除外）。"""
        for route in ("/api/data", "/api/archive", "/api/pdf", "/api/thumb", "/api/pdfpage"):
            u = self.base + route + "?path=" + urllib.parse.quote(
                os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "web_backend.py"))
            st, _, _ = http_get(u, self.token)
            self.assertEqual(st, 400, route)
        # 目录列表是设计上要开放的（用户自己选的库），但仍要 token
        st, _, _ = http_get(self.base + "/api/ls?path=.", self.token)
        self.assertIn(st, (200, 400))

    def test_unknown_route(self):
        st, _, _ = http_get(self.base + "/api/nope", self.token)
        self.assertEqual(st, 404)

    def test_bind_is_loopback(self):
        self.assertEqual(self.httpd.server_address[0], "127.0.0.1")


class TestPdf(FixtureCase):
    def test_pdf_page_render(self):
        if wb.fitz is None or wb.Image is None:
            self.skipTest("没装 PyMuPDF / Pillow")
        import fitz
        p = os.path.join(self.tmp, "comic.pdf")
        doc = fitz.open()
        for i in range(3):
            page = doc.new_page(width=300, height=420)
            page.insert_text((40, 80), "page %d" % i)
        doc.save(p)
        doc.close()
        self.assertEqual(wb.pdf_page_count(p), 3)
        png1 = wb.pdf_render(p, 1, scale=1.5)
        self.assertEqual(png1[:8], b"\x89PNG\r\n\x1a\n")
        with self.assertRaises(IndexError):
            wb.pdf_render(p, 99)
        with self.assertRaises(Exception):
            wb.pdf_page_count(os.path.join(self.tmp, "没有.pdf"))


if __name__ == "__main__":
    unittest.main(verbosity=2)


class TestServerLifecycle(unittest.TestCase):
    """桌面版菜单用的 start_server / stop_server。"""

    def setUp(self):
        self._cfg = wb.CONFIG_PATH
        wb.CONFIG_PATH = os.path.join(tempfile.mkdtemp(), "image_viewer.json")

    def tearDown(self):
        wb.stop_server()
        wb.CONFIG_PATH = self._cfg

    def test_start_stop_idempotent(self):
        u1 = wb.start_server(port=0, open_browser=False)
        self.assertTrue(u1.startswith("http://127.0.0.1:"))
        u2 = wb.start_server(port=0, open_browser=False)   # 复用同一个，不重复开端口
        self.assertEqual(u1, u2)
        st, _, body = http_get(u1 + "api/ping")
        self.assertEqual(st, 200)
        self.assertTrue(json.loads(body)["ok"])
        wb.stop_server()
        with self.assertRaises(OSError):        # 停了就连不上
            http_get(u1 + "api/ping")

    def test_stop_without_start_is_safe(self):
        wb.stop_server()   # 不该抛

    def test_desktop_menu_wired(self):
        """桌面版源码里要挂上「网页版」菜单项，退出时要停服务。"""
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with io.open(os.path.join(root, "image_viewer.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn("command=self.open_web_server", src)
        self.assertIn('label="网页版（本地服务', src)
        self.assertIn("wb.stop_server()", src)
        self.assertIn("def open_web_server(self)", src)


class TestM3uAndLan(FixtureCase):
    """手机 / VLC：m3u 播放列表 + --lan 绑定。"""

    def test_m3u_for_dir_archive_and_file(self):
        base = "http://192.168.1.75:1899"
        text, items = wb.build_m3u(self.book, base, "TOK")
        self.assertTrue(text.startswith("#EXTM3U"))
        names = [n for n, _ in items]
        self.assertEqual(names, ["00_cover.png", "第1话/01.png", "第2话/01.png"])   # 说明.txt 不进来
        self.assertTrue(all(u.startswith(base + "/api/data?") for _, u in items))
        self.assertTrue(all("t=TOK" in u for _, u in items))
        self.assertNotIn("entry=", text)       # 目录：直接指文件路径
        text2, items2 = wb.build_m3u(self.cbr, base, "TOK")
        self.assertIn("entry=", text2)         # 压缩包：条目走 entry 参数
        self.assertEqual([n for n, _ in items2], ["00_cover.png", "第1话/01.png",
                                                 "第1话/02.png", "第2话/01.png"])
        text3, items3 = wb.build_m3u(os.path.join(self.book, "00_cover.png"), base, "TOK")
        self.assertEqual(len(items3), 1)
        self.assertNotIn("entry=", text3)

    def test_m3u_over_http(self):
        httpd, t, url = wb.serve(0, open_browser=False)
        try:
            tok = wb.Handler.token
            q = "/api/m3u?path=" + urllib.parse.quote(self.book) + "&t=" + tok
            st, hdr, body = http_get(url.rstrip("/") + q)
            self.assertEqual(st, 200)
            self.assertIn("mpegurl", hdr.get("Content-Type", ""))
            self.assertEqual(hdr.get("X-Item-Count"), "3")
            txt = body.decode("utf-8")
            self.assertTrue(txt.startswith("#EXTM3U"))
            self.assertIn("127.0.0.1:%d/api/data?" % httpd.server_address[1], txt)
            st2, _, _ = http_get(url.rstrip("/") + "/api/m3u?path=" + urllib.parse.quote(self.book))
            self.assertEqual(st2, 403)          # 没 token
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_lan_binding_and_caps(self):
        httpd, t, url = wb.serve(0, open_browser=False, lan=True)
        try:
            host, port = httpd.server_address[0], httpd.server_address[1]
            self.assertEqual(host, "0.0.0.0")            # 手机能连
            self.assertNotIn("127.0.0.1", url) if wb.lan_ip() else None
            st, _, body = http_get("http://127.0.0.1:%d/api/ping" % port)
            caps = json.loads(body)
            self.assertTrue(caps["lan"])
            self.assertIn(":%d/" % port, caps["lan_url"])
            self.assertTrue(caps["lan_url"].startswith("http://"))
        finally:
            httpd.shutdown()
            httpd.server_close()
            wb.Handler.lan = False
            wb.Handler.lan_url = ""

    def test_lan_menu_wired(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with io.open(os.path.join(root, "image_viewer.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn("def open_web_server_lan(self)", src)
        self.assertIn("command=self.open_web_server_lan", src)
        self.assertIn("lan=True", src)


class TestArchivePathDetection(unittest.TestCase):
    """后端要能认出 rar/cbr（前端靠 caps + /api/archive）。"""

    def test_servable_archives(self):
        for p in ("a.zip", "a.cbz", "a.rar", "a.cbr"):
            self.assertTrue(wb.is_servable(p), p)

    def test_rar3_builder_roundtrip(self):
        from tests.make_web_fixtures import rar3, png
        data = png(40, 50, (1, 2, 3))
        blob = rar3([("a.png", data), ("ch1/b.png", data)])
        self.assertEqual(blob[:7], b"Rar!\x1a\x07\x00")
        d = tempfile.mkdtemp()
        try:
            p = os.path.join(d, "x.cbr")
            with open(p, "wb") as f:
                f.write(blob)
            names = [e["name"] for e in wb.archive_entries(p)]
            self.assertEqual(names, ["a.png", "ch1/b.png"])
            self.assertEqual(wb.archive_read(p, "ch1/b.png"), data)
            chs = wb.archive_chapters(p)
            self.assertEqual([c["title"] for c in chs], ["根目录", "ch1"])
        finally:
            shutil.rmtree(d, ignore_errors=True)


def http_post(url, body=None, token=None, raw=None, ctype="application/json"):
    if token:
        url += ("%st=%s" % ("&" if "?" in url else "?", urllib.parse.quote(token)))
    data = raw if raw is not None else json.dumps(body or {}).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Content-Type": ctype})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


class TestUploadAndRemote(FixtureCase):
    """上传通道 + WebDAV（用假 WebDAV 服务，真走 remote_source 的 PROPFIND 解析）。"""

    @classmethod
    def setUpClass(cls):
        from tests.fake_webdav import FakeWebDav
        from tests.make_web_fixtures import png, rar3
        cls.FIX_P1 = png(100, 160, (10, 20, 30))
        cls.FIX_P2 = png(120, 90, (40, 50, 60))
        cls.FIX_CBZ = io.BytesIO()
        with zipfile.ZipFile(cls.FIX_CBZ, "w") as z:
            z.writestr("01.png", cls.FIX_P1)
            z.writestr("02.png", cls.FIX_P2)
        cls.FIX_CBZ = cls.FIX_CBZ.getvalue()
        cls.FIX_CBR = rar3([("01.png", cls.FIX_P1), ("ch2/02.png", cls.FIX_P2)])
        cls.dav = FakeWebDav({
            "/dav/cover.png": cls.FIX_P2,
            "/dav/漫画/01.png": cls.FIX_P1,
            "/dav/漫画/02.png": cls.FIX_P1,
            "/dav/漫画/书.cbz": cls.FIX_CBZ,
            "/dav/漫画/扫描.pdf": b"%PDF-1.4\nfake\n",
            "/dav/漫画/说明.txt": b"junk",
            "/dav/视频/电影.mp4": bytes(range(256)) * 40,
            "/dav/视频/电影.srt": b"1",
        }, user="u", pw="p")
        cls.root = cls.dav.start()
        cls.httpd, cls.thread, cls.url = wb.serve(0, open_browser=False)
        cls.base = cls.url.rstrip("/")
        cls.token = wb.Handler.token

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.dav.stop()

    def setUp(self):
        super().setUp()
        wb._remote_cache.clear()

    def test_upload_then_open_as_archive(self):
        st, body = http_post(self.base + "/api/upload?name=%E4%B9%A6.cbr&mtime=123",
                             raw=self.FIX_CBR, token=self.token, ctype="application/octet-stream")
        self.assertEqual(st, 200)
        path = json.loads(body)["path"]
        self.assertTrue(path.endswith(".cbr"))
        ents = [e["name"] for e in wb.archive_entries(path)]
        self.assertEqual(ents, ["01.png", "ch2/02.png"])
        # 再传一次同样的（name/size/mtime 相同）应复用，不重复写盘
        st2, body2 = http_post(self.base + "/api/upload?name=%E4%B9%A6.cbr&mtime=123",
                               raw=self.FIX_CBR, token=self.token, ctype="application/octet-stream")
        self.assertEqual(json.loads(body2)["path"], path)

    def test_upload_over_http_and_too_large(self):
        st, body = http_post(self.base + "/api/upload?name=a.cbz", raw=self.FIX_CBZ,
                             token=self.token, ctype="application/octet-stream")
        self.assertEqual(st, 200)
        st2, b2 = http_post(self.base + "/api/upload?name=b.cbz", raw=b"",
                            token=self.token, ctype="application/octet-stream")
        self.assertEqual(st2, 400)

    def test_upload_requires_token(self):
        st, _ = http_post(self.base + "/api/upload?name=x.cbz", raw=self.FIX_CBZ,
                          ctype="application/octet-stream")
        self.assertEqual(st, 403)

    def test_remote_config_bad_password_not_saved(self):
        st, body = http_post(self.base + "/api/remote/config",
                             {"base_url": self.root, "username": "u", "password": "错"},
                             token=self.token)
        self.assertEqual(st, 400)
        self.assertIn("401", json.loads(body)["error"] + str(type(body)))
        self.assertEqual(wb.remote_config(), {})          # 没保存

    def test_remote_config_roundtrip_hides_password(self):
        st, _ = http_post(self.base + "/api/remote/config",
                          {"base_url": self.root, "username": "u", "password": "p"},
                          token=self.token)
        self.assertEqual(st, 200)
        cfg = wb.remote_config()
        self.assertEqual(cfg["base_url"], self.root)
        self.assertEqual(cfg["password"], "p")            # 存的是本地 json（和桌面版一样明文，已知问题）
        st2, _h2, body2 = http_get(self.base + "/api/remote/config", self.token)
        j = json.loads(body2)
        self.assertTrue(j["connected"])
        self.assertNotIn("password", j)                    # 不回传给页面
        self.assertTrue(j["has_password"])
        st3, _ = http_post(self.base + "/api/remote/disconnect", {}, token=self.token)
        self.assertEqual(st3, 200)
        self.assertEqual(wb.remote_config(), {})

    def _connect(self):
        st, _ = http_post(self.base + "/api/remote/config",
                          {"base_url": self.root, "username": "u", "password": "p"},
                          token=self.token)
        assert st == 200, st

    def test_remote_ls_kinds(self):
        self._connect()
        st, _h, body = http_get(self.base + "/api/remote/ls?path=/dav", self.token)
        self.assertEqual(st, 200)
        ents = json.loads(body)["entries"]
        kinds = {e["name"]: e["kind"] for e in ents}
        self.assertEqual(kinds.get("漫画"), "dir")
        self.assertEqual(kinds.get("cover.png"), "image")
        st2, _h2, body2 = http_get(self.base + "/api/remote/ls?path=/dav/%E6%BC%AB%E7%94%BB", self.token)
        ents2 = {e["name"]: e["kind"] for e in json.loads(body2)["entries"]}
        self.assertEqual(ents2["书.cbz"], "archive")
        self.assertEqual(ents2["扫描.pdf"], "pdf")
        self.assertEqual(ents2["01.png"], "image")
        self.assertNotIn("说明.txt", ents2)     # 非媒体不显示

    def test_remote_data_and_range(self):
        self._connect()
        st, _, data = http_get(self.base + "/api/remote/data?path=/dav/%E6%BC%AB%E7%94%BB/01.png",
                               self.token)
        self.assertEqual((st, data), (200, self.FIX_P1))
        st2, hdr, chunk = http_get(self.base + "/api/remote/data?path=/dav/%E6%BC%AB%E7%94%BB/01.png"
                                   "&range=bytes=0-9", self.token)
        self.assertEqual(st2, 206)
        self.assertEqual(len(chunk), 10)
        self.assertIn("Content-Range", hdr)

    def test_remote_video_range_through_relay(self):
        """<video> 经后端中转：200 / 206 / 后缀 / 416，类型按扩展名给 video/mp4。"""
        self._connect()
        blob = bytes(range(256)) * 40
        u = self.base + "/api/remote/data?path=" + urllib.parse.quote("/dav/视频/电影.mp4")
        st, hdr, body = http_get(u, self.token)
        self.assertEqual((st, body), (200, blob))
        self.assertEqual(hdr["Content-Type"], "video/mp4")          # 网盘回 octet-stream 也要纠正
        self.assertEqual(hdr["Accept-Ranges"], "bytes")
        self.assertEqual(hdr["Content-Length"], str(len(blob)))
        st, hdr, body = http_get(u, self.token, {"Range": "bytes=100-199"})
        self.assertEqual((st, body), (206, blob[100:200]))
        self.assertEqual(hdr["Content-Range"], "bytes 100-199/%d" % len(blob))
        st, hdr, body = http_get(u, self.token, {"Range": "bytes=-30"})
        self.assertEqual((st, body), (206, blob[-30:]))
        st, hdr, _ = http_get(u, self.token, {"Range": "bytes=%d-" % len(blob)})
        self.assertEqual(st, 416)
        self.assertEqual(hdr["Content-Range"], "bytes */%d" % len(blob))

    def test_remote_credentials_not_leaked_to_browser(self):
        self._connect()
        u = self.base + "/api/remote/data?path=" + urllib.parse.quote("/dav/视频/电影.mp4")
        st, hdr, body = http_get(u, self.token, {"Range": "bytes=0-9"})
        self.assertEqual(st, 206)
        blob = " ".join("%s: %s" % kv for kv in hdr.items()).lower()
        self.assertNotIn("authorization", blob)
        self.assertNotIn("www-authenticate", blob)
        import base64
        self.assertNotIn(base64.b64encode(b"u:p").decode().lower(), blob)
        # 配置接口也只报 has_password，不回密码
        _, _, cfg = http_get(self.base + "/api/remote/config", self.token)
        self.assertNotIn(b'"p"', cfg)
        self.assertTrue(json.loads(cfg)["has_password"])
        # 上游确实收到了 Basic（凭据只在后端 -> 网盘这一段）
        self.assertTrue(any(m == "GET" and p.endswith("电影.mp4") for m, p in self.dav.requests))

    def test_remote_data_needs_token_and_config(self):
        u = self.base + "/api/remote/data?path=" + urllib.parse.quote("/dav/视频/电影.mp4")
        self.assertEqual(http_get(u)[0], 403)                       # 没 token
        wb.remote_clear_config()
        st, _, _ = http_get(u, self.token)
        self.assertEqual(st, 400)                                   # 没配置 WebDAV

    def test_remote_bad_credentials_and_missing_file(self):
        http_post(self.base + "/api/remote/config", {"base_url": self.root, "username": "u", "password": "p"}, token=self.token)
        u404 = self.base + "/api/remote/data?path=" + urllib.parse.quote("/dav/视频/没有.mp4")
        self.assertEqual(http_get(u404, self.token)[0], 404)
        wb.remote_save_config(self.root, "u", "wrong")               # 绕过校验直接写错密码
        st, hdr, _ = http_get(self.base + "/api/remote/data?path=" + urllib.parse.quote("/dav/视频/电影.mp4"), self.token)
        self.assertEqual(st, 502)
        self.assertNotIn("WWW-Authenticate", hdr)                    # 不让浏览器弹原生登录框

    def test_remote_ls_marks_video_and_subtitle_sibling(self):
        self._connect()
        st, _, body = http_get(self.base + "/api/remote/ls?path=" + urllib.parse.quote("/dav/视频"), self.token)
        kinds = {e["name"]: e["kind"] for e in json.loads(body)["entries"]}
        self.assertEqual(kinds.get("电影.mp4"), "video")

    def test_remote_thumb_and_local_cache(self):
        self._connect()
        if wb.Image is None:
            self.skipTest("没装 Pillow")
        st, _, data = http_get(self.base + "/api/remote/thumb?path=/dav/%E6%BC%AB%E7%94%BB/01.png&w=64",
                               self.token)
        self.assertEqual((st, data[:8]), (200, b"\x89PNG\r\n\x1a\n"))
        # 注意：URL 里已有 %E6 这类百分号，不能再拿 % 格式化拼 size
        dav_cbz = "/api/remote/local?path=/dav/%E6%BC%AB%E7%94%BB/%E4%B9%A6.cbz&size=" + str(len(self.FIX_CBZ))
        st2, _h2, body2 = http_get(self.base + dav_cbz, self.token)
        local = json.loads(body2)["path"]
        self.assertTrue(os.path.isfile(local))
        self.assertEqual([e["name"] for e in wb.archive_entries(local)], ["01.png", "02.png"])
        # 缓存：再要一次是同一个文件
        st3, _h3, body3 = http_get(self.base + dav_cbz, self.token)
        self.assertEqual(json.loads(body3)["path"], local)

    def test_remote_endpoints_need_config_and_token(self):
        with self.assertRaises(RuntimeError):
            wb.remote_list("/dav")
        st, _h, _b = http_get(self.base + "/api/remote/ls?path=/dav")
        self.assertEqual(st, 403)

    def test_capabilities_mentions_webdav(self):
        self.assertIn("webdav", wb.capabilities())
