"""Readiness and authentication-state checks with synthetic controls only."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from selenium.common.exceptions import ElementNotInteractableException, TimeoutException

from core.browser_session import SeleniumSession
from core.itest_core import ITest, ITestError


def control(*, visible=True, enabled=True, value="", readonly=False):
    item = Mock()
    item.is_displayed.return_value = visible
    item.is_enabled.return_value = enabled
    item.is_selected.return_value = False
    item.get_attribute.side_effect = lambda key: ("true" if readonly else None) if key == "readonly" else value
    return item


class ReadyControlTests(unittest.TestCase):
    def session(self, elements):
        session = SeleniumSession.__new__(SeleniumSession)
        session.driver = Mock()
        session.driver.find_elements.return_value = elements
        return session

    def test_hidden_duplicate_is_skipped_and_visible_input_is_filled(self):
        hidden, visible = control(visible=False), control(value="FAKE_TEXT")
        session = self.session([hidden, visible])
        session.fill_input("input", "FAKE_TEXT", timeout=0)
        hidden.send_keys.assert_not_called()
        visible.clear.assert_called_once_with()
        visible.send_keys.assert_called_once_with("FAKE_TEXT")

    def test_initially_hidden_form_is_waited_for(self):
        item = control(value="FAKE_TEXT")
        item.is_displayed.side_effect = [False, True]
        session = self.session([item])
        session.fill_input("input", "FAKE_TEXT", timeout=1)
        item.send_keys.assert_called_once_with("FAKE_TEXT")

    def test_mid_render_failure_is_retried_without_duplicating_input(self):
        item = control(value="FAKE_TEXT")
        item.send_keys.side_effect = [ElementNotInteractableException("rerender"), None]
        session = self.session([item])
        session.fill_input("input", "FAKE_TEXT", timeout=1)
        self.assertEqual(item.clear.call_count, 2)
        self.assertEqual(item.send_keys.call_count, 2)

    def test_readonly_input_is_not_edited(self):
        item = control(readonly=True)
        with self.assertRaises(TimeoutException):
            self.session([item]).fill_input("input", "FAKE_TEXT", timeout=0)
        item.clear.assert_not_called()

    def test_already_selected_agreement_is_preserved(self):
        item = control()
        item.is_selected.return_value = True
        self.session([item]).ensure_checked("checkbox", timeout=0)
        item.click.assert_not_called()

    def test_agreement_click_is_confirmed(self):
        item = control()
        item.is_selected.side_effect = [False, True]
        self.session([item]).ensure_checked("checkbox", timeout=0)
        item.click.assert_called_once_with()

    def test_disabled_login_button_is_not_clicked(self):
        item = control(enabled=False)
        with self.assertRaises(TimeoutException):
            self.session([item]).click_ready("#login", timeout=0)
        item.click.assert_not_called()


class LoginFlowTests(unittest.TestCase):
    def task(self):
        task = ITest.__new__(ITest)
        task.username = "FAKE_USER"
        task.password = "FAKE_PASSWORD"
        task.is_logged_in = False
        task.session = Mock()
        task._wait_login_result = Mock()
        return task

    def test_login_is_successful_only_after_confirmation(self):
        task = self.task()
        task.login()
        self.assertTrue(task.is_logged_in)
        task._wait_login_result.assert_called_once_with()
        task.session.ensure_checked.assert_called_once_with(".help-block input[type='checkbox']")
        task.session.selenium_cookies_to_session.assert_called_once_with()

    def test_unconfirmed_login_does_not_report_success(self):
        task = self.task()
        task._wait_login_result.side_effect = TimeoutException("FAKE_PASSWORD must not be logged")
        with self.assertRaises(ITestError) as caught:
            task.login()
        self.assertFalse(task.is_logged_in)
        self.assertIn("确认登录结果", str(caught.exception))
        self.assertNotIn("FAKE_PASSWORD", str(caught.exception))

    def test_input_failure_stops_before_login_submission(self):
        task = self.task()
        task.session.fill_input.side_effect = TimeoutException("FAKE_USER")
        with self.assertRaises(ITestError) as caught:
            task.login()
        self.assertIn("填写账号", str(caught.exception))
        self.assertFalse(task.is_logged_in)
        task.session.click_ready.assert_not_called()

    def test_success_redirect_accepts_application_root_and_inner_page(self):
        for path in ("/utest/itest", "/utest/itest/", "/utest/itest/s/exam"):
            task = ITest.__new__(ITest)
            task.session = SimpleNamespace(driver=SimpleNamespace(current_url="https://itestcloud.unipus.cn" + path))
            task._wait_login_result(timeout=0)

    def test_login_and_untrusted_redirect_are_not_success(self):
        for url in ("https://sso.unipus.cn/sso/login", "https://itestcloud.unipus.cn/utest/itest/login",
                    "https://example.invalid/utest/itest/s/exam"):
            task = ITest.__new__(ITest)
            task.session = SimpleNamespace(driver=SimpleNamespace(current_url=url))
            with self.assertRaises(TimeoutException):
                task._wait_login_result(timeout=0)
