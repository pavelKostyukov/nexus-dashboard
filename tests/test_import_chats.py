"""Тесты для scripts/import_chats.py (только стандартная библиотека).

Запуск: python3 -m unittest discover -s tests
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import import_chats as ic  # noqa: E402

CHATGPT = {
    "id": "gpt-1",
    "title": "Бюджет на 2025",
    "create_time": 1735689600,  # 2025-01-01
    "update_time": 1735776000,
    "mapping": {
        "a": {"message": {"author": {"role": "user"}, "create_time": 1,
                          "content": {"parts": ["Хочу откладывать 50 000 рублей в месяц на ИИС. Мой email me@example.com"]}}},
        "b": {"message": {"author": {"role": "assistant"}, "create_time": 2,
                          "content": {"parts": ["Хороший план."]}}},
        "c": {"message": None},
    },
}

CLAUDE = {
    "uuid": "cl-1",
    "name": "Сон и апноэ",
    "created_at": "2025-03-10T08:00:00Z",
    "updated_at": "2025-03-11T08:00:00Z",
    "chat_messages": [
        {"sender": "human", "text": "Врач сказал, что у меня апноэ, нужно пройти сомнографию до апреля."},
        {"sender": "assistant", "text": "Понял."},
    ],
}

OTHER = {
    "uuid": "cl-2", "name": "Рецепт борща", "created_at": "2024-05-01T00:00:00Z",
    "chat_messages": [{"sender": "human", "text": "Как сварить борщ со свёклой?"}],
}


class StreamParserTest(unittest.TestCase):
    def test_small_chunks(self):
        data = [CHATGPT, CLAUDE, OTHER] * 20
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "conversations.json"
            p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            got = list(ic.iter_json_array(p, chunk_size=37))
        self.assertEqual(got, data)

    def test_empty_array(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.json"
            p.write_text(" [ ] ", encoding="utf-8")
            self.assertEqual(list(ic.iter_json_array(p, chunk_size=2)), [])


class PipelineTest(unittest.TestCase):
    def _run(self, src, out):
        ic.main([str(src), "--out", str(out)])
        return {a: json.loads((out / f"{a}.json").read_text()) for a in ic.AREAS}

    def test_classification_and_redaction(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "conversations.json"
            src.write_text(json.dumps([CHATGPT, CLAUDE, OTHER], ensure_ascii=False), encoding="utf-8")
            res = self._run(src, Path(d) / "out")
            index = json.loads((Path(d) / "out" / "index.json").read_text())

        fin = res["finance"]["items"]
        self.assertEqual([i["id"] for i in fin], ["gpt-1"])
        self.assertEqual(fin[0]["date"], "2025-01-01")
        self.assertTrue(any("50 000" in f for f in fin[0]["facts"]))
        self.assertFalse(any("me@example.com" in f for f in fin[0]["facts"]))

        self.assertEqual([i["id"] for i in res["health"]["items"]], ["cl-1"])
        self.assertEqual([i["id"] for i in res["other"]["items"]], ["cl-2"])
        self.assertEqual(res["other"]["items"][0]["facts"], [])
        self.assertEqual(index["total"], 3)
        self.assertEqual(index["by_month"]["2025-03"], {"health": 1})

    def test_split_7z(self):
        try:
            import py7zr  # noqa: F401
        except ImportError:
            if not any(__import__("shutil").which(b) for b in ("7z", "7za", "7zz")):
                self.skipTest("нет ни 7z, ни py7zr")
            self.skipTest("тест создания архива требует py7zr")
        import py7zr
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            raw = d / "src" / "conversations.json"
            raw.parent.mkdir()
            # «шумные» данные, чтобы архив не сжался в один том
            import random
            rnd = random.Random(1)
            convs = [dict(CLAUDE, uuid=f"cl-{i}", name="".join(rnd.choice("абвгдеёжз ") for _ in range(4000)))
                     for i in range(40)]
            raw.write_text(json.dumps(convs, ensure_ascii=False), encoding="utf-8")
            arc = d / "conversations.json.7z"
            with py7zr.SevenZipFile(arc, "w") as z:
                z.write(raw, "conversations.json")
            blob = arc.read_bytes()
            exp = d / "export"
            exp.mkdir()
            size = max(1, len(blob) // 3 + 1)
            for n, off in enumerate(range(0, len(blob), size), start=1):
                (exp / f"conversations.json.7z.{n:03d}").write_bytes(blob[off:off + size])
            self.assertGreaterEqual(len(list(exp.iterdir())), 3)
            ic.main([str(exp / "conversations.json.7z.001"), "--out", str(d / "out")])
            index = json.loads((d / "out" / "index.json").read_text())
            self.assertEqual(index["total"], 40)

    def test_missing_volume(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            for n in (1, 3):
                (d / f"x.7z.{n:03d}").write_bytes(b"0")
            with self.assertRaises(SystemExit):
                ic.find_volumes(d / "x.7z.001")


if __name__ == "__main__":
    unittest.main()
