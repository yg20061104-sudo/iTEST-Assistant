"""Keep the upstream browser helpers while managing Edge's driver by version."""

from pathlib import Path

from husky_spider_utils import SeleniumSession as UpstreamSession
from loguru import logger
from selenium import webdriver
from selenium.common.exceptions import ElementClickInterceptedException, ElementNotInteractableException, StaleElementReferenceException, TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.common.selenium_manager import SeleniumManager
from selenium.webdriver.edge.service import Service
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait


class SeleniumSession(UpstreamSession):
    def selenium_get(self, url):
        # The upstream implementation installs a global 60-second implicit wait,
        # which overrides the intent of short explicit waits for optional dialogs.
        self.driver.implicitly_wait(0)
        safe_url = url.split("?", 1)[0].split("#", 1)[0] if url.startswith(("https://", "http://")) else "local page"
        logger.debug(f"浏览器请求: {safe_url}")
        self.driver.get(url)
        self.selenium_cookies_to_session()

    def _interact_ready(self, value, action, by=By.CSS_SELECTOR, timeout=30):
        self.driver.implicitly_wait(0)

        def interact(driver):
            for element in driver.find_elements(by, value):
                try:
                    if element.is_displayed() and element.is_enabled() and action(element):
                        return True
                except (ElementNotInteractableException, ElementClickInterceptedException, StaleElementReferenceException):
                    # Rendering can change between checking visibility and acting.
                    continue
            return False

        WebDriverWait(self.driver, timeout, poll_frequency=0.2).until(
            interact, message=f"控件尚未就绪：{value}")

    def fill_input(self, value, text, by=By.CSS_SELECTOR, timeout=30):
        def fill(element):
            if element.get_attribute("readonly") in {"true", "readonly"}:
                return False
            element.clear()
            element.send_keys(text)
            return element.get_attribute("value") == str(text)
        self._interact_ready(value, fill, by, timeout)

    def click_ready(self, value, by=By.CSS_SELECTOR, timeout=30):
        def click(element):
            element.click()
            return True
        self._interact_ready(value, click, by, timeout)

    def ensure_checked(self, value, by=By.CSS_SELECTOR, timeout=30):
        def check(element):
            if not element.is_selected():
                element.click()
            return element.is_selected()
        self._interact_ready(value, check, by, timeout)

    def click_optional(self, value, by=By.CSS_SELECTOR, timeout=3):
        """Dismiss a known optional prompt; absence is a normal page state."""
        self.driver.implicitly_wait(0)

        def click_when_ready(driver):
            try:
                element = EC.element_to_be_clickable((by, value))(driver)
                if not element:
                    return False
                element.click()
                return True
            except (StaleElementReferenceException, ElementClickInterceptedException):
                return False

        try:
            WebDriverWait(self.driver, timeout, poll_frequency=0.2).until(click_when_ready)
        except TimeoutException:
            logger.info(f"未出现可点击的可选提示（{value}），继续")
            return False
        logger.debug(f"已关闭可选提示（{value}）")
        return True

    def init_driver(self, driver_type):
        if driver_type != "edge":
            return super().init_driver(driver_type)

        cache = Path(__file__).resolve().parent.parent / "cache" / "webdriver"
        cache.mkdir(parents=True, exist_ok=True)
        logger.info("正在匹配本机 Edge 和浏览器驱动（首次使用可能需要下载）…")
        try:
            paths = SeleniumManager().binary_paths([
                "--browser", "edge", "--cache-path", str(cache),
                "--skip-driver-in-path", "--avoid-browser-download", "--avoid-stats",
                "--driver-mirror-url", "https://msedgedriver.microsoft.com", "--timeout", "45",
            ])
        except Exception as exc:
            raise RuntimeError("Edge 驱动自动匹配失败，请检查网络或代理后重试。") from exc
        options = self.option if self.option is not None else webdriver.EdgeOptions()
        prefs = {"profile.default_content_setting_values.automatic_downloads": 1}
        if self.download_path and Path(self.download_path).exists():
            prefs["download.default_directory"] = str(Path(self.download_path).resolve())
        options.add_experimental_option("prefs", prefs)
        if paths.get("browser_path"):
            options.binary_location = paths["browser_path"]
        self.driver_path = paths["driver_path"]
        self.driver = webdriver.Edge(service=Service(executable_path=self.driver_path), options=options)
