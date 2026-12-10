"""Real administrator UI generation and source playback; never supplies clinical fixtures."""

import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def verify_ingestion(page: Any, origin: str) -> dict[str, Any]:
    report: dict[str, Any] = {
        "status": "FAIL",
        "started_at": datetime.now(UTC).isoformat(),
        "phase2_complete": False,
    }
    stage = "open_simulator"
    target = Path("docs/phase2-ingestion-verification.json")
    try:
        page.goto(origin + "/admin/simulator", wait_until="networkidle")
        page.get_by_role("heading", name="Live simulator", exact=True).wait_for(
            timeout=60000
        )
        choices = page.locator('select[name="patient_id"] option')
        if choices.count() < 2:
            raise RuntimeError("LIVE_PATIENT_SELECTION_REQUIRED")
        page.locator('select[name="patient_id"]').select_option(index=1)
        stage = "submit_live_encounter"
        page.get_by_role("button", name="Generate encounter", exact=False).click()
        deadline = time.monotonic() + 1200
        last_stage = None
        while time.monotonic() < deadline:
            if page.get_by_role("link", name="Open encounter", exact=False).count():
                break
            if page.locator(".generation-stage").count():
                text = page.locator(".generation-stage").inner_text()
                if text == "Generation failed":
                    raise RuntimeError("LIVE_WORKFLOW_FAILED")
            errors = page.locator('[role="alert"]')
            if errors.count():
                raise RuntimeError("LIVE_GENERATION_REJECTED")
            active = page.locator('.generation-progress [aria-current="step"]')
            if active.count():
                current = (
                    active.inner_text().splitlines()[1]
                    if len(active.inner_text().splitlines()) > 1
                    else "processing"
                )
                if current != last_stage:
                    # Stage labels only; no transcript, note, tokens or source identifiers.
                    print(json.dumps({"ingestion_stage": current}), flush=True)
                    last_stage = current
            time.sleep(5)
        else:
            raise RuntimeError("LIVE_WORKFLOW_TIMEOUT")
        stage = "open_source_workspace"
        page.get_by_role("link", name="Open encounter", exact=False).click()
        page.locator(".clinical-note").wait_for(timeout=60000)
        if not page.locator(".clinical-note").inner_text().strip():
            raise RuntimeError("REAL_NOTE_REQUIRED")
        turns = page.locator(".transcript-turn")
        turn_count = turns.count()
        if turn_count < 3:
            raise RuntimeError("REAL_TRANSCRIPT_REQUIRED")
        audio = page.locator("audio")
        audio.evaluate("(element)=>{element.muted=true;}")
        page.wait_for_function(
            'document.querySelector("audio").readyState>=1', timeout=60000
        )
        third = page.locator(".timestamp").nth(2)
        third.click()
        initial_time = audio.evaluate("(element)=>element.currentTime")
        page.wait_for_function(
            'initial=>document.querySelector("audio").currentTime>initial+0.2 && !document.querySelector("audio").paused && document.querySelector("audio").readyState>=3',
            arg=initial_time,
            timeout=60000,
        )
        audio.evaluate("(element)=>element.pause()")
        report.update(
            status="LIVE_UI_INGESTION_PASS",
            actual_patient_selection=True,
            real_aws_generation=True,
            source_note_rendered=True,
            transcript_turns=turn_count,
            authenticated_audio_metadata_loaded=True,
            transcript_click_to_play=True,
            verification_marked_not_audited=page.get_by_text(
                "Not audited", exact=True
            ).count()
            == 1,
            clinical_content_recorded=False,
        )
    except Exception as error:  # noqa: BLE001 -- no browser/provider content in diagnostic reports
        report.update(failure_stage=stage, error_type=type(error).__name__)
        raise RuntimeError("LIVE_INGESTION_VERIFICATION_FAILED") from None
    finally:
        target.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report
