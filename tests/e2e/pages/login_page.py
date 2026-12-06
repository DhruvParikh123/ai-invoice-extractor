"""
Page Object for Authentication / Login Page (/login/).
"""
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from tests.e2e.pages.base_page import BasePage


class LoginPage(BasePage):
    """Encapsulates UI interactions on the Sign In page."""

    URL_PATH = "/login/"

    # Locators
    LOC_USERNAME_INPUT = (By.ID, "id_username")
    LOC_PASSWORD_INPUT = (By.ID, "id_password")
    LOC_SUBMIT_BTN = (By.ID, "btn_submit_login")
    LOC_REMEMBER_ME = (By.ID, "id_remember_me")
    LOC_ALERT_MESSAGE = (By.CSS_SELECTOR, ".alert")
    LOC_ALERT_ERROR = (By.CSS_SELECTOR, ".alert.alert-error, .alert-danger")
    LOC_ALERT_CONTAINER = (By.CSS_SELECTOR, ".messages-container")
    LOC_DEMO_CHIPS = (By.CSS_SELECTOR, ".demo-chip")
    LOC_AUTH_FORM = (By.ID, "auth_login_form")
    LOC_PASSWORD_TOGGLE = (By.ID, "btn_toggle_password")

    def __init__(self, driver: WebDriver):
        super().__init__(driver)

    def navigate(self):
        """Opens the login page."""
        self.open(self.URL_PATH)
        self.wait_for_visible(*self.LOC_USERNAME_INPUT)

    def login(self, username: str, password: str, remember_me: bool = False):
        """Fills credentials and submits the login form."""
        self.fill_text(*self.LOC_USERNAME_INPUT, username)
        self.fill_text(*self.LOC_PASSWORD_INPUT, password)
        if remember_me:
            checkbox = self.find_element(*self.LOC_REMEMBER_ME)
            if not checkbox.is_selected():
                self.click(*self.LOC_REMEMBER_ME)
        self.click(*self.LOC_SUBMIT_BTN)

    def submit_raw(self, username: str = "", password: str = ""):
        """Submits form directly even if fields are empty by removing HTML5 required attribute if needed."""
        user_el = self.find_element(*self.LOC_USERNAME_INPUT)
        pass_el = self.find_element(*self.LOC_PASSWORD_INPUT)
        form_el = self.find_element(*self.LOC_AUTH_FORM)
        self.driver.execute_script("arguments[0].noValidate = true; arguments[1].removeAttribute('required'); arguments[2].removeAttribute('required');", form_el, user_el, pass_el)
        user_el.clear()
        if username:
            user_el.send_keys(username)
        pass_el.clear()
        if password:
            pass_el.send_keys(password)
        self.click(*self.LOC_SUBMIT_BTN)

    def get_alert_text(self) -> str:
        """Returns the visible text of any alert message banner."""
        if self.is_visible(*self.LOC_ALERT_MESSAGE, timeout=4):
            return self.get_text(*self.LOC_ALERT_MESSAGE)
        return ""

    def is_on_login_page(self) -> bool:
        """Checks if current page is the login page."""
        return "/login" in self.current_url or self.is_visible(*self.LOC_USERNAME_INPUT, timeout=2)
