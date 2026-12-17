import unittest
from types import SimpleNamespace

from core.answer_contract import AnswerValidationError, normalize_answers, parse_controls
from core.audio_processor import _natural_order
from core.itest_core import ITest, ITestError


HTML = '''<div class="itest-ques"><input type="radio" qid="10" qsubindex="1" value="0">
<input type="radio" qid="10" qsubindex="1" value="1"></div>
<input type="text" qid="20" qsubindex="1"><textarea qid="30"></textarea>'''


class MappingTests(unittest.TestCase):
    def setUp(self):
        self.controls = parse_controls(HTML)
        self.answers = {"answers": [{"id": "q1", "value": "1"}, {"id": "q2", "value": "Mixed Case"},
                                    {"id": "q3", "value": "Essay."}]}

    def test_mapping_is_local_and_preserves_case(self):
        self.answers["answers"][0]["css"] = "#submit-answer"
        result = normalize_answers(self.answers, self.controls)["ans"]
        self.assertEqual(result[0]["css"], 'input[qid="10"][qsubindex="1"][value="1"]')
        self.assertEqual(result[1]["ans"], "Mixed Case")
        self.assertEqual(len(result), 3)

    def test_missing_duplicate_and_unknown_ids_are_rejected(self):
        for data in ({"answers": self.answers["answers"][:1]},
                     {"answers": self.answers["answers"] + self.answers["answers"][:1]},
                     {"answers": [{"id": "wrong", "value": "x"}]}):
            with self.assertRaises(AnswerValidationError):
                normalize_answers(data, self.controls)

    def test_invalid_option_and_empty_text_are_rejected(self):
        self.answers["answers"][0]["value"] = "999"
        with self.assertRaises(AnswerValidationError):
            normalize_answers(self.answers, self.controls)
        self.answers["answers"][0]["value"] = "1"
        self.answers["answers"][2]["value"] = None
        with self.assertRaises(AnswerValidationError):
            normalize_answers(self.answers, self.controls)

    def test_multi_choice_and_unmapped_control(self):
        controls = parse_controls('<input type=checkbox qid="x" value="a"><input type=checkbox qid="x" value="b">')
        result = normalize_answers({"answers": [{"id": "q1", "value": ["a", "b"]}]}, controls)
        self.assertEqual(len(result["ans"][0]["css"]), 2)
        with self.assertRaises(AnswerValidationError):
            parse_controls('<input type=text qid="x"><input type=text qid="x">')

    def test_audio_sort_is_numeric(self):
        files = ["hear10.wav", "hear2.wav", "hear1.wav"]
        self.assertEqual(sorted(files, key=_natural_order), ["hear1.wav", "hear2.wav", "hear10.wav"])

    def test_mixed_unsupported_controls_do_not_silently_disappear(self):
        with self.assertRaises(AnswerValidationError):
            parse_controls(HTML + '<select qid="40"><option value="a">A</option></select>')


class FillingTests(unittest.TestCase):
    def test_failed_readback_stops_before_later_questions(self):
        element = SimpleNamespace(clear=lambda: None, send_keys=lambda text: None,
                                  get_attribute=lambda key: "wrong")
        task = ITest.__new__(ITest)
        task.cancel_event = None
        task.session = SimpleNamespace(driver=SimpleNamespace(execute_script=lambda *args: None))
        located = []
        def locate(css):
            located.append(css)
            return element
        task._locate_visible = locate
        with self.assertRaises(ITestError):
            task.write_ans([{"qid": "1", "type": "input", "css": "first", "ans": "right"},
                            {"qid": "2", "type": "input", "css": "second", "ans": "later"}])
        self.assertNotIn("second", located)

    def test_cancelled_task_never_fills(self):
        import threading
        task = ITest.__new__(ITest)
        task.cancel_event = threading.Event()
        task.cancel_event.set()
        task.session = SimpleNamespace(driver=None)
        with self.assertRaises(ITestError):
            task.write_ans([{"qid": "1", "css": "first"}])


if __name__ == "__main__":
    unittest.main()
