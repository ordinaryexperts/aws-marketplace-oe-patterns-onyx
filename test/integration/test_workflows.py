"""
Level 3: user workflows through the Onyx web UI with Playwright.

Login is done through the API and the session cookie is injected into the browser
context, so these tests do not depend on the login form's markup. The chat test does
a real round trip to Amazon Bedrock through the seeded default provider.
"""

from urllib.parse import urlparse

import pytest
from playwright.sync_api import sync_playwright, expect


@pytest.mark.ui
class TestOnyxUIWorkflows:

    @pytest.fixture(scope="class")
    def playwright_browser(self):
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            yield browser
            browser.close()

    @pytest.fixture
    def anonymous_page(self, playwright_browser):
        context = playwright_browser.new_context(viewport={"width": 1280, "height": 800})
        page = context.new_page()
        yield page
        context.close()

    @pytest.fixture
    def admin_page(self, playwright_browser, admin_session, base_url):
        """A page whose browser context carries the API login cookie."""
        host = urlparse(base_url).hostname
        context = playwright_browser.new_context(viewport={"width": 1280, "height": 800})
        context.add_cookies([
            {"name": c.name, "value": c.value, "domain": host, "path": "/", "secure": True, "httpOnly": True}
            for c in admin_session.cookies
        ])
        page = context.new_page()
        yield page
        context.close()

    def test_login_page_renders(self, anonymous_page, base_url):
        anonymous_page.goto(base_url, wait_until="domcontentloaded", timeout=60000)
        # Unauthenticated visitors land on the login page with email + password inputs.
        anonymous_page.wait_for_url("**/auth/login**", timeout=30000)
        expect(anonymous_page.locator("input[type='email'], input[name='email']").first).to_be_visible(timeout=30000)
        expect(anonymous_page.locator("input[type='password']").first).to_be_visible()

    def test_signup_page_renders(self, anonymous_page, base_url):
        anonymous_page.goto(f"{base_url}/auth/signup", wait_until="domcontentloaded", timeout=60000)
        expect(anonymous_page.locator("input[type='password']").first).to_be_visible(timeout=30000)

    # Onyx's chat input is a contenteditable div, not a textarea:
    # <div id="onyx-chat-input-textbox" role="textbox" aria-label="Message input" contenteditable="true">
    def _chat_input(self, page):
        return page.get_by_role("textbox", name="Message input")

    def test_logged_in_admin_reaches_the_chat_app(self, admin_page, base_url):
        admin_page.goto(f"{base_url}/app", wait_until="domcontentloaded", timeout=60000)
        admin_page.wait_for_load_state("networkidle", timeout=60000)
        assert "/auth/login" not in admin_page.url, "cookie login did not stick; redirected to login"
        expect(self._chat_input(admin_page)).to_be_visible(timeout=60000)

    def test_chat_round_trip_through_bedrock(self, admin_page, base_url, config):
        admin_page.goto(f"{base_url}/app", wait_until="domcontentloaded", timeout=60000)
        box = self._chat_input(admin_page)
        expect(box).to_be_visible(timeout=60000)
        # The expected word must not appear in the prompt, so the assertion sees the reply.
        box.click()
        box.type("What is the capital city of France? Answer with just the city name.")
        box.press("Enter")
        timeout_ms = config["test"]["chat_reply_timeout_seconds"] * 1000
        expect(admin_page.get_by_text("Paris", exact=False).first).to_be_visible(timeout=timeout_ms)

    def test_admin_language_models_page_lists_bedrock(self, admin_page, base_url, config):
        admin_page.goto(f"{base_url}/admin/language-models", wait_until="domcontentloaded", timeout=60000)
        admin_page.wait_for_load_state("networkidle", timeout=60000)
        assert "/auth/login" not in admin_page.url
        expect(admin_page.get_by_text(config["application"]["expected_provider_name"], exact=False).first) \
            .to_be_visible(timeout=60000)
