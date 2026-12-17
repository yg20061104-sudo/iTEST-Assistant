import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt5.QtCore import QTimer, Qt
from PyQt5.QtWidgets import QApplication

from core.answer_contract import normalize_answers, parse_controls
from gui.main_window import MainWindow, WorkerThread
from gui.plan_window import ChatGPTMainWindow, ConnectionDialog


class GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_dialog_does_not_login_or_infer_on_open(self):
        manager = Mock()
        manager.store.profiles.return_value = []
        dialog = ConnectionDialog(manager=manager)
        self.assertFalse(dialog.use_button.isEnabled())
        self.assertEqual(dialog.connect_button.text(), "Continue with ChatGPT")
        manager.login.assert_not_called()
        dialog.reject()

    def test_learning_dialog_exposes_cost_and_persists_toggles(self):
        from gui.learning_dialog import LearningDialog
        from core.learning import DEFAULTS
        with patch("gui.learning_dialog.load_settings", return_value=dict(DEFAULTS)), \
             patch("gui.learning_dialog.KnowledgeBase") as library, \
             patch("gui.learning_dialog.save_settings") as save:
            library.return_value.stats.return_value = {"documents": 5, "chunks": 20, "needs_attention": 1,
                                                       "years": {"cet4": [2020], "cet6": [2021]}}
            dialog = LearningDialog()
            self.assertIn("额外一次", dialog.checks["review_subjective"].text())
            self.assertIn("5", dialog.summary.text())
            dialog.checks["review_subjective"].setChecked(False)
            dialog.save()
            self.assertFalse(save.call_args.args[0]["review_subjective"])

    def test_completed_login_populates_account_model_selection(self):
        manager = Mock()
        profile = {"profile_id": "a" * 24, "email": "test@example.invalid", "signed_in": True, "plan_enabled": True}
        manager.store.profiles.return_value = [profile]
        manager.login.return_value = dict(profile, scopes=["chatgpt.tokens.use.direct"])
        with patch("gui.plan_window.ChatGPTPlanClient") as client:
            client.return_value.list_models.return_value = [{"slug": "test-model", "display_name": "Test model"}]
            dialog = ConnectionDialog(manager=manager)
            dialog.login()
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and not dialog.use_button.isEnabled():
                self.app.processEvents()
                time.sleep(0.01)
            self.assertTrue(dialog.use_button.isEnabled())
            dialog.accept_selection()
            self.assertEqual(dialog.selection["model"], "test-model")
            self.assertEqual(dialog.selection["profile_id"], "a" * 24)
            self.assertNotIn("access_token", dialog.selection)

    def test_main_window_requires_plan_and_preserves_manual_review(self):
        config = SimpleNamespace(accounts=[], models=[], get_default_model=lambda: None)
        with patch("gui.main_window.get_config_manager", return_value=config), \
                patch("gui.plan_window.QMessageBox.information") as info:
            window = ChatGPTMainWindow()
            self.assertFalse(window.auto_submit.isChecked())
            self.assertFalse(window.enable_wait.isChecked())
            window._start_task()
            self.assertTrue(info.called)
            self.assertIsNone(window.current_worker)
            window.close()

    def test_stop_is_cooperative(self):
        worker = WorkerThread(lambda: None)
        worker.terminate = Mock()
        worker.stop()
        self.assertTrue(worker.cancel_event.is_set())
        worker.terminate.assert_not_called()

    def test_answer_review_gates_browser_write_and_uses_edits(self):
        html = '''<div class="itest-ques">Choose one
          <input type="radio" qid="s" value="0">First option
          <label><input type="radio" qid="s" value="2">Second option</label></div>
          <div class="itest-ques"><input type="checkbox" qid="m" value="x">X
          <input type="checkbox" qid="m" value="y">Y</div>
          <input qid="f"><textarea qid="w"></textarea>'''
        originals = ['0', ['x'], 'Original fill', 'Original essay']
        draft = normalize_answers({'answers': [{'id': f'q{i}', 'value': value}
                                  for i, value in enumerate(originals, 1)]}, parse_controls(html))
        for approve in (False, True):
            with self.subTest(approve=approve):
                account = {'id': 1, 'username': 'test', 'password': 'test', 'name': 'test'}
                model = {'id': 'test', 'model': 'test', 'base_url': 'https://example.invalid',
                         'api_key': 'test', 'is_default': True, 'name': 'test'}
                config = SimpleNamespace(accounts=[account], models=[model])
                with patch('gui.main_window.get_config_manager', return_value=config), \
                     patch('gui.main_window.ITest') as itest:
                    browser = itest.return_value
                    browser.session.driver.current_url = 'https://example.invalid/answer'
                    browser.ai_get_ans.return_value = {**draft, 'page_html': html}
                    window = MainWindow()
                    window.enable_wait.setChecked(False)
                    window.selected_exam = {'name': '练习'}
                    window.selected_is_mock = True
                    observed = []

                    def respond():
                        dialog = self.app.activeModalWidget()
                        if dialog is None:
                            return
                        timer.stop()
                        observed.append((browser.write_ans.call_count, dialog.editors[0].itemText(0)))
                        if approve:
                            dialog.editors[0].setCurrentIndex(1)
                            dialog.editors[1].item(1).setCheckState(Qt.Checked)
                            dialog.editors[2].setPlainText('Edited fill')
                            dialog.editors[3].setPlainText('Edited essay\nSecond paragraph')
                            dialog.accept()
                        else:
                            dialog.reject()

                    timer = QTimer(window)
                    timer.timeout.connect(respond)
                    timer.start(20)
                    window._start_task()
                    deadline = time.monotonic() + 3
                    while window.current_worker.isRunning() and time.monotonic() < deadline:
                        self.app.processEvents()
                        time.sleep(0.01)
                    timer.stop()
                    if window.current_worker.isRunning():
                        window.current_worker.stop()
                        window.current_worker.wait(1000)
                        self.fail('Worker did not finish after review')
                    self.app.processEvents()
                    self.assertEqual(observed, [(0, 'A · First option')])
                    if approve:
                        browser.write_ans.assert_called_once()
                        written = browser.write_ans.call_args.args[0]
                        self.assertEqual([item['ans'] for item in written],
                                         ['2', ['x', 'y'], 'Edited fill', 'Edited essay\nSecond paragraph'])
                        self.assertIn('[value="2"]', written[0]['css'])
                    else:
                        browser.write_ans.assert_not_called()
                    browser.submit.assert_not_called()
                    window.close()


if __name__ == "__main__":
    unittest.main()
