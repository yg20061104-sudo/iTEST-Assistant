import unittest
from unittest.mock import Mock, patch

from selenium.common.exceptions import ElementClickInterceptedException, InvalidSessionIdException, NoSuchElementException, StaleElementReferenceException

from core.browser_session import SeleniumSession


class DriverTests(unittest.TestCase):
    def session(self):
        session = SeleniumSession.__new__(SeleniumSession)
        session.option = None
        session.download_path = ""
        return session

    @patch("core.browser_session.webdriver.Edge")
    @patch("core.browser_session.SeleniumManager")
    def test_edge_uses_managed_driver_and_detected_browser(self, manager, edge):
        manager.return_value.binary_paths.return_value = {
            "driver_path": "cache/matching/msedgedriver.exe", "browser_path": "C:/Edge/msedge.exe"}
        session = self.session()
        session.init_driver("edge")
        args = manager.return_value.binary_paths.call_args.args[0]
        self.assertIn("--skip-driver-in-path", args)
        self.assertIn("--avoid-browser-download", args)
        self.assertEqual(edge.call_args.kwargs["service"].path, "cache/matching/msedgedriver.exe")
        self.assertEqual(edge.call_args.kwargs["options"].binary_location, "C:/Edge/msedge.exe")
        self.assertIs(session.driver, edge.return_value)

    @patch("core.browser_session.webdriver.Edge")
    @patch("core.browser_session.SeleniumManager")
    def test_matching_failure_never_falls_back_to_bundled_driver(self, manager, edge):
        manager.return_value.binary_paths.side_effect = RuntimeError("download failed")
        with self.assertRaisesRegex(RuntimeError, "驱动自动匹配失败"):
            self.session().init_driver("edge")
        edge.assert_not_called()


class OptionalPromptTests(unittest.TestCase):
    def session(self):
        session = SeleniumSession.__new__(SeleniumSession)
        session.driver = Mock()
        session.driver.find_element.return_value.is_displayed.return_value = True
        session.driver.find_element.return_value.is_enabled.return_value = True
        session.selenium_cookies_to_session = Mock()
        return session

    @patch("core.browser_session.logger")
    def test_navigation_removes_implicit_wait_and_redacts_query(self, logger):
        session = self.session()
        url = "https://example.invalid/answer?token=FAKE_SECRET#private"
        session.selenium_get(url)
        session.driver.implicitly_wait.assert_called_once_with(0)
        session.driver.get.assert_called_once_with(url)
        session.selenium_cookies_to_session.assert_called_once_with()
        self.assertNotIn("FAKE_SECRET", str(logger.mock_calls))

    @patch("core.browser_session.logger")
    def test_absent_optional_prompt_is_not_an_error(self, logger):
        session = self.session()
        session.driver.find_element.side_effect = NoSuchElementException("missing")
        self.assertFalse(session.click_optional("#optional", timeout=0))
        session.driver.implicitly_wait.assert_called_once_with(0)
        self.assertGreaterEqual(session.driver.find_element.call_count, 1)
        logger.error.assert_not_called()
        logger.warning.assert_not_called()

    def test_visible_enabled_prompt_is_clicked_once(self):
        session = self.session()
        self.assertTrue(session.click_optional("#optional", timeout=0))
        session.driver.find_element.return_value.click.assert_called_once_with()

    def test_hidden_prompt_is_not_clicked(self):
        session = self.session()
        element = session.driver.find_element.return_value
        element.is_displayed.return_value = False
        self.assertFalse(session.click_optional("#optional", timeout=0))
        element.click.assert_not_called()

    def test_stale_prompt_is_relocated_before_clicking(self):
        session = self.session()
        element = session.driver.find_element.return_value
        session.driver.find_element.side_effect = [StaleElementReferenceException("rerender"), element]
        self.assertTrue(session.click_optional("#optional", timeout=1))
        self.assertEqual(session.driver.find_element.call_count, 2)

    def test_temporarily_covered_prompt_can_be_clicked_later(self):
        session = self.session()
        session.driver.find_element.return_value.click.side_effect = [ElementClickInterceptedException("covered"), None]
        self.assertTrue(session.click_optional("#optional", timeout=1))
        self.assertEqual(session.driver.find_element.return_value.click.call_count, 2)

    def test_broken_browser_session_is_not_treated_as_missing_prompt(self):
        session = self.session()
        session.driver.find_element.side_effect = InvalidSessionIdException("closed")
        with self.assertRaises(InvalidSessionIdException):
            session.click_optional("#optional", timeout=0)
