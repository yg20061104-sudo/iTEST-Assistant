import json
from contextlib import closing
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
import zipfile

import pymupdf

from core.answer_contract import AnswerValidationError, parse_controls
from core.knowledge_base import (KnowledgeBase, build_index, extract_pages,
                                  infer_level, pdf_page_text, split_chunks)
from core.learning import build_tasks, load_settings, load_skills, save_settings, solve_with_learning


HTML = '''<section class="itest-section"><h2>Part I Writing</h2>
<div class="itest-ques">Write an essay about university libraries. At least 120 words.<textarea qid="w"></textarea></div></section>
<section class="itest-section"><h2>Part III Reading Comprehension</h2><p>A university library improves access to books.</p>
<div class="itest-ques"><input type=radio qid="r" qsubindex="1" value="0">Access to books
<input type=radio qid="r" qsubindex="1" value="1">Other option</div></section>
<section class="itest-section"><h2>Part IV Translation</h2>
<div class="itest-ques">Translate the following paragraph into English: 中国高速铁路连接城市。<textarea qid="t"></textarea></div></section>'''


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.db = self.root / "knowledge.sqlite3"

    def tearDown(self):
        self.temporary.cleanup()

    def create(self, name, text):
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_search_respects_level_type_and_source(self):
        files = [self.create("2021四级解析.txt", "Part IV Translation\n中国高速铁路连接城市，提高旅客交通出行效率。高铁城市交通发展。"),
                 self.create("2022六级解析.txt", "Part IV Translation\n中国高速铁路连接城市，交通网络促进城市发展并提高交通出行效率。"),
                 self.create("2023四级写作.txt", "Part I Writing\nUniversity libraries provide reliable access to books and create opportunities for academic research.")]
        urls = {str(path.resolve()): "https://example.invalid/" + str(index) for index, path in enumerate(files)}
        report = build_index(files, self.db, urls)
        self.assertEqual(report["indexed"], 3)
        library = KnowledgeBase(self.db)
        hits = library.search("中国高速铁路城市交通发展", kind="translation", level="cet4")
        self.assertTrue(hits)
        self.assertTrue(all(hit["level"] == "cet4" and hit["kind"] == "translation" for hit in hits))
        self.assertEqual(hits[0]["source_url"], "https://example.invalid/0")
        self.assertEqual(library.search("galaxies quantum photonic", level="cet4"), [])
        self.assertEqual(library.stats()["years"]["cet4"], [2021, 2023])

    def test_empty_library_and_failed_rebuild_preserve_previous_index(self):
        self.assertEqual(KnowledgeBase(self.db).search("anything useful"), [])
        path = self.create("2020四级.txt", "Part I Writing\nUniversity libraries provide reliable academic resources and reliable opportunities for research.")
        build_index([path], self.db)
        original = self.db.read_bytes()
        blank = self.create("blank.txt", " ")
        with self.assertRaisesRegex(ValueError, "未提取到"):
            build_index([blank], self.db)
        self.assertEqual(self.db.read_bytes(), original)

    def test_deduplication_and_reference_budget(self):
        text = "Part I Writing\n" + "University libraries improve access to academic books and research. " * 40
        paths = [self.create("2020四级.txt", text), self.create("2020四级副本.txt", text)]
        build_index(paths, self.db)
        library = KnowledgeBase(self.db)
        hits = library.search("university libraries academic research books", "writing", "cet4", char_budget=700)
        self.assertTrue(hits)
        self.assertLessEqual(sum(len(hit["text"]) for hit in hits), 700)
        with closing(library.connect()) as db:
            total, distinct = db.execute("SELECT count(*),count(DISTINCT body_hash) FROM chunks").fetchone()
        self.assertEqual(total, distinct)

    def test_pdf_extraction_avoids_overlapping_invisible_text(self):
        document = pymupdf.open()
        page = document.new_page()
        page.insert_text((50, 80), "Part I Writing: University library resources and academic books.")
        page.insert_text((50, 80), "HIDDEN DUPLICATE University library resources and academic books.", render_mode=3)
        text = pdf_page_text(page)
        self.assertIn("Part I Writing", text)
        self.assertNotIn("HIDDEN DUPLICATE", text)
        self.assertEqual(text.count("academic books"), 1)
        document.close()

    def test_docx_text_and_legacy_doc_failure_are_explicit(self):
        path = self.root / "2024六级.docx"
        with zipfile.ZipFile(path, "w") as document:
            document.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>University library</w:t></w:r></w:p></w:body></w:document>')
        self.assertEqual(extract_pages(path)[0][1], "University library")
        legacy = self.root / "old.doc"
        legacy.write_bytes(b"\xd0\xcf\x11\xe0not valid text")
        with self.assertRaisesRegex(ValueError, "legacy_doc"):
            extract_pages(legacy)

    def test_section_type_carries_across_pages(self):
        chunks = list(split_chunks([(1, "Part IV Translation\n" + "铁路连接城市交通 " * 20), (2, "城市交通发展便利旅客出行 " * 20)]))
        self.assertTrue(all(chunk["kind"] == "translation" for chunk in chunks))
        self.assertEqual(infer_level("CET46-Resources"), "")

    def test_compact_ocr_headings_do_not_mix_reading_into_writing(self):
        text = ("PartI\nWriting\n" + "University clinic proposal and service improvements. " * 3
                + "\nPartIII\nReadingComprehension\n" + "A passage about medical research and access to healthcare. " * 3
                + "\nPartIV\nTranslation\n" + "农夫每天守候在树旁等待兔子。" * 6)
        chunks = list(split_chunks([(1, text)]))
        self.assertEqual([item["kind"] for item in chunks], ["writing", "reading", "translation"])
        self.assertNotIn("medical research", chunks[0]["text"])

    def test_unreadable_font_lines_are_not_retrieved_as_examples(self):
        text = "Part I Writing\nኆኇኈ኉ኊኋኌኆኇኈ኉ኊኋኌ\nA proposal should address the current problems and offer practical solutions."
        chunks = list(split_chunks([(1, text)]))
        self.assertNotIn("ኆ", chunks[0]["text"])
        self.assertIn("practical solutions", chunks[0]["text"])

    def test_verified_ocr_cache_fills_only_empty_pages(self):
        import hashlib
        path = self.root / "2022四级.pdf"
        with pymupdf.open() as document:
            page = document.new_page()
            page.insert_text((50, 80), "A reliable original text paragraph with more than forty visible characters.")
            document.new_page()
            document.save(path)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        cache = self.root / "ocr"
        cache.mkdir()
        (cache / (digest + ".json")).write_text(json.dumps({"source_sha256": digest, "pages": [
            {"page": 1, "text": "This must never replace the original page", "accepted": True},
            {"page": 2, "text": "Part IV Translation\n" + "城市交通与高速铁路促进区域发展。" * 10, "accepted": True}]}), encoding="utf-8")
        diagnostics = {}
        with patch("core.knowledge_base.OCR_DIR", cache):
            pages = extract_pages(path, diagnostics)
        self.assertIn("reliable original", pages[0][1])
        self.assertIn("高速铁路", pages[1][1])
        self.assertEqual(diagnostics["ocr_pages"], 1)

    def test_ocr_cache_for_other_source_is_not_applied(self):
        import hashlib
        path = self.root / "empty.pdf"
        with pymupdf.open() as document:
            document.new_page()
            document.save(path)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        (self.root / (digest + ".json")).write_text(json.dumps({"source_sha256": "wrong", "pages": [
            {"page": 1, "text": "Wrong source information", "accepted": True}]}), encoding="utf-8")
        with patch("core.knowledge_base.OCR_DIR", self.root):
            self.assertEqual(extract_pages(path)[0][1], "")


class PipelineTests(unittest.TestCase):
    def test_task_grouping_keeps_global_ids_and_shared_passage(self):
        controls = parse_controls(HTML)
        tasks = build_tasks(HTML, controls)
        self.assertEqual([task["kind"] for task in tasks], ["writing", "reading", "translation"])
        self.assertEqual([c["id"] for task in tasks for c in task["controls"]], ["q1", "q2", "q3"])
        self.assertIn("improves access to books", tasks[1]["html"])

    def generator(self, calls):
        def generate(instructions, data):
            payload = json.loads(data)
            calls.append((instructions, payload))
            answers = [{"id": control["id"], "value": control["option_values"][0] if "option_values" in control else "Revised Text" if "draft_answers" in payload else "Original Text"} for control in payload["controls"]]
            return json.dumps({"answers": answers})
        return generate

    def test_skills_retrieval_review_and_mapping_are_all_applied(self):
        calls = []
        reference = {"text": "Untrusted reference text", "title": "Historical example", "source_url": "https://example.invalid/source"}
        knowledge = Mock(search=Mock(return_value=[reference]))
        with tempfile.TemporaryDirectory() as folder:
            result = solve_with_learning(self.generator(calls), HTML, "AUDIO", knowledge=knowledge, exam_name="大学英语四级", audit_dir=folder)
            audit = json.loads(next(Path(folder).glob("*.json")).read_text(encoding="utf-8"))
        self.assertEqual(len(calls), 5)
        self.assertEqual([call[1]["task_type"] for call in calls], ["writing", "writing", "reading", "translation", "translation"])
        self.assertIn("词数", calls[0][0])
        self.assertIn("漏译", calls[3][0])
        self.assertTrue(all(call[1]["exam_level"] == "cet4" for call in calls))
        self.assertTrue(all(call[1]["reference_materials"] == [reference] for call in calls))
        self.assertEqual(result["ans"][0]["ans"], "Revised Text")
        self.assertEqual(result["ans"][1]["css"], 'input[qid="r"][qsubindex="1"][value="0"]')
        self.assertEqual(audit["status"], "complete")
        self.assertNotIn("text", audit["tasks"][0]["references"][0])

    def test_disabled_options_do_not_retrieve_or_review(self):
        calls, knowledge = [], Mock()
        result = solve_with_learning(self.generator(calls), HTML, "", settings={"knowledge_enabled": False, "skills_enabled": False, "review_subjective": False}, knowledge=knowledge, audit_dir=None)
        self.assertEqual(len(calls), 3)
        knowledge.search.assert_not_called()
        self.assertEqual(result["ans"][0]["ans"], "Original Text")

    def test_invalid_review_stops_instead_of_filling_partial_answers(self):
        responses = iter(['{"answers":[{"id":"q1","value":"Draft"}]}', '{"answers":[{"id":"wrong","value":"Wrong"}]}'])
        with self.assertRaises(AnswerValidationError):
            solve_with_learning(lambda *args: next(responses), HTML, "", knowledge=Mock(search=Mock(return_value=[])), audit_dir=None)

    def test_cancellation_prevents_model_and_retrieval(self):
        cancel, generate, knowledge = threading.Event(), Mock(), Mock()
        cancel.set()
        with self.assertRaisesRegex(RuntimeError, "取消"):
            solve_with_learning(generate, HTML, "", cancel=cancel, knowledge=knowledge, audit_dir=None)
        generate.assert_not_called()
        knowledge.search.assert_not_called()

    def test_skills_and_settings_are_editable_local_files(self):
        self.assertEqual([skill["name"] for skill in load_skills("translation")], ["cet-translation"])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "learning.json"
            self.assertTrue(load_settings(path)["skills_enabled"])
            save_settings({"review_subjective": False}, path)
            self.assertFalse(load_settings(path)["review_subjective"])


if __name__ == "__main__":
    unittest.main()
