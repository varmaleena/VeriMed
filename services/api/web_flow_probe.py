"""Exercise real authenticated navigation without recording page content."""

import json
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from playwright.sync_api import expect


def verify_shell_flow(page: Any, origin: str) -> dict[str, Any]:
    checks: list[str] = []
    stage = "start"
    result: dict[str, Any] = {"status": "FAIL"}
    try:
        for width in (360, 768, 1440):
            page.set_viewport_size({"width": width, "height": 900})
            page.goto(origin + "/worklist", wait_until="networkidle")
            navigation = page.get_by_role("navigation", name="Clinical navigation")
            for label, route in (
                ("Settings", "/settings"),
                ("Patients", "/patients"),
                ("Worklist", "/worklist"),
            ):
                stage = str(width) + "px_" + label.lower() + "_navigation"
                navigation.get_by_role("link", name=label, exact=True).click()
                page.wait_for_url(origin + route)
                expect(
                    page.get_by_role("heading", name=label, exact=True)
                ).to_be_visible()
                expect(navigation.locator('[aria-current="page"]')).to_have_count(1)
                expect(
                    navigation.get_by_role("link", name=label, exact=True)
                ).to_have_attribute("aria-current", "page")
                stage = str(width) + "px_" + label.lower() + "_overflow"
                if page.evaluate(
                    "document.documentElement.scrollWidth > window.innerWidth + 1"
                ):
                    raise RuntimeError("SHELL_HORIZONTAL_OVERFLOW")
            checks.append(str(width) + "px_navigation_without_page_overflow")
        page.goto(origin + "/settings", wait_until="networkidle")
        for theme, density in (("dark", "compact"), ("light", "comfortable")):
            stage = "appearance_" + theme
            page.locator('input[name="theme"][value="' + theme + '"]').check()
            page.locator('input[name="density"][value="' + density + '"]').check()
            stage = "appearance_" + theme + "_submit"
            with page.expect_response(
                lambda response: (
                    response.request.method == "POST"
                    and urlsplit(response.url).path == "/settings"
                ),
                timeout=30000,
            ) as pending:
                page.get_by_role("button", name="Save preferences", exact=True).click()
            if pending.value.status not in {200, 303}:
                raise RuntimeError("APPEARANCE_SAVE_REJECTED")
            stage = "appearance_" + theme + "_render"
            expect(page.get_by_role("status")).to_have_text("Appearance saved.")
            expect(page.locator("html")).to_have_attribute("data-theme", theme)
            stage = "appearance_" + theme + "_persistence"
            page.reload(wait_until="networkidle")
            expect(page.locator("html")).to_have_attribute("data-theme", theme)
            expect(page.locator("html")).to_have_attribute("data-density", density)
        checks.append("appearance_server_action_and_reload_persistence")
        page.emulate_media(reduced_motion="reduce")
        page.goto(origin + "/worklist", wait_until="networkidle")
        stage = "skip_link_focus"
        page.keyboard.press("Tab")
        expect(page.get_by_role("link", name="Skip to content")).to_be_focused()
        stage = "skip_main_focus"
        page.keyboard.press("Enter")
        expect(page.locator("#content")).to_be_focused()
        checks.append("keyboard_skip_to_main_content")
        stage = "missing_route_recovery"
        missing = page.goto(origin + "/__routing-check__", wait_until="networkidle")
        if missing is None or missing.status != 404:
            raise RuntimeError("MISSING_ROUTE_STATUS_INVALID")
        expect(
            page.get_by_role("heading", name="Page not found", exact=True)
        ).to_be_visible()
        page.get_by_role("link", name="Return to Worklist", exact=True).click()
        page.wait_for_url(origin + "/worklist")
        expect(page.get_by_role("heading", name="Worklist", exact=True)).to_be_visible()
        checks.append("missing_route_404_and_recovery_link")
        result = {
            "status": "PASS",
            "checks": checks,
            "clinical_page_content_recorded": False,
        }
        return result
    finally:
        if result["status"] != "PASS":
            result.update(failure_stage=stage, checks=checks)
        Path("docs/web-shell-verification.json").write_text(
            json.dumps(result, indent=2) + "\n", encoding="utf-8"
        )
