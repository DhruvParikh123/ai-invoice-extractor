"""
Base Page Object providing explicit waits, standard interactions,
viewport resizing, and failure diagnostic helpers.
"""
import time
from pathlib import Path
from typing import List, Optional
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.remote.webelement import WebElement
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, NoSuchElementException, StaleElementReferenceException

from tests.e2e import config


class BasePage:
    """Foundational page object containing robust Selenium interaction methods."""

    def __init__(self, driver: WebDriver, timeout: int = config.TIMEOUT):
        self.driver = driver
        self.timeout = timeout
        self.wait = WebDriverWait(driver, timeout)

    def open(self, path: str = "/"):
        """Navigates to a specific path relative to the base URL."""
        target_url = f"{config.BASE_URL}{path}"
        self.driver.get(target_url)

    @property
    def current_url(self) -> str:
        return self.driver.current_url

    @property
    def page_title(self) -> str:
        return self.driver.title

    def wait_for_visible(self, by: By, selector: str, timeout: Optional[int] = None) -> WebElement:
        """Explicitly waits until an element is visible in the DOM."""
        wait = WebDriverWait(self.driver, timeout or self.timeout)
        return wait.until(EC.visibility_of_element_located((by, selector)))

    def wait_for_presence(self, by: By, selector: str, timeout: Optional[int] = None) -> WebElement:
        """Explicitly waits until an element is present in the DOM."""
        wait = WebDriverWait(self.driver, timeout or self.timeout)
        return wait.until(EC.presence_of_element_located((by, selector)))

    def wait_for_clickable(self, by: By, selector: str, timeout: Optional[int] = None) -> WebElement:
        """Explicitly waits until an element is visible and enabled to be clicked."""
        wait = WebDriverWait(self.driver, timeout or self.timeout)
        return wait.until(EC.element_to_be_clickable((by, selector)))

    def wait_for_url_contains(self, text: str, timeout: Optional[int] = None) -> bool:
        """Waits until the current URL contains the given substring."""
        wait = WebDriverWait(self.driver, timeout or self.timeout)
        return wait.until(EC.url_contains(text))

    def wait_for_invisibility(self, by: By, selector: str, timeout: Optional[int] = None) -> bool:
        """Explicitly waits until an element is invisible or removed from the DOM."""
        wait = WebDriverWait(self.driver, timeout or self.timeout)
        return wait.until(EC.invisibility_of_element_located((by, selector)))

    def wait_for_url_matches(self, pattern: str, timeout: Optional[int] = None) -> bool:
        """Waits until URL matches pattern."""
        wait = WebDriverWait(self.driver, timeout or self.timeout)
        return wait.until(EC.url_matches(pattern))

    def find_element(self, by: By, selector: str, timeout: Optional[int] = None) -> WebElement:
        """Finds a single visible element with explicit wait."""
        return self.wait_for_visible(by, selector, timeout)

    def find_elements(self, by: By, selector: str, timeout: Optional[int] = None) -> List[WebElement]:
        """Finds multiple elements in DOM with explicit wait."""
        wait = WebDriverWait(self.driver, timeout or self.timeout)
        try:
            return wait.until(EC.presence_of_all_elements_located((by, selector)))
        except TimeoutException:
            return []

    def click(self, by: By, selector: str, timeout: Optional[int] = None):
        """Safely scrolls into view and clicks an element."""
        element = self.wait_for_clickable(by, selector, timeout)
        self.scroll_into_view(element)
        try:
            element.click()
        except Exception:
            # Fallback to JavaScript click if overlapping element caught click
            self.driver.execute_script("arguments[0].click();", element)

    def fill_text(self, by: By, selector: str, text: str, clear_first: bool = True, timeout: Optional[int] = None):
        """Types text into an input field after ensuring visibility."""
        element = self.wait_for_visible(by, selector, timeout)
        self.scroll_into_view(element)
        if clear_first:
            element.clear()
        element.send_keys(text)

    def get_text(self, by: By, selector: str, timeout: Optional[int] = None) -> str:
        """Retrieves trimmed text content of an element."""
        element = self.wait_for_visible(by, selector, timeout)
        return element.text.strip()

    def is_visible(self, by: By, selector: str, timeout: int = 2) -> bool:
        """Non-blocking check if an element is currently visible."""
        try:
            WebDriverWait(self.driver, timeout).until(EC.visibility_of_element_located((by, selector)))
            return True
        except (TimeoutException, NoSuchElementException):
            return False

    def scroll_into_view(self, element: WebElement):
        """Scrolls element into center of viewport."""
        try:
            self.driver.execute_script("arguments[0].scrollIntoView({behavior: 'instant', block: 'center'});", element)
        except Exception:
            pass

    def set_desktop_viewport(self):
        """Sets standard desktop window dimensions."""
        self.driver.set_window_size(config.WINDOW_WIDTH, config.WINDOW_HEIGHT)

    def set_mobile_viewport(self):
        """Sets standard mobile viewport dimensions (iPhone-like)."""
        self.driver.set_window_size(375, 812)

    def get_browser_console_errors(self) -> List[dict]:
        """Collects SEVERE browser console logs where supported."""
        try:
            logs = self.driver.get_log("browser")
            return [log for log in logs if log.get("level") == "SEVERE"]
        except Exception:
            return []

    def capture_screenshot(self, name_prefix: str) -> Path:
        """Saves a screenshot to the screenshots directory."""
        timestamp = int(time.time())
        filename = f"{name_prefix}_{timestamp}.png"
        path = config.SCREENSHOTS_DIR / filename
        self.driver.save_screenshot(str(path))
        return path
