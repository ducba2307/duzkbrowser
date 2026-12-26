from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from workflow_core import (
    SUPPORTED_ACTIONS,
    WorkflowStore,
    builtin_presets,
    execute_playwright_workflow,
    validate_workflow_steps,
)


class TestValidateWorkflowSteps(unittest.TestCase):
    def test_valid_all_step_types_and_normalization(self) -> None:
        raw = [
            {"action": " GOTO ", "url": " https://example.com "},
            {"action": "wait", "seconds": "0.5"},
            {"action": "Click", "selector": " #submit "},
            {"action": "type", "selector": "input[name='q']", "text": "hello"},
            {"action": "type", "selector": "#clear", "text": ""},
            {"action": "scroll", "delta_y": "300"},
            {"action": "scroll", "delta_y": -120.5},
            {"action": "press", "key": " Enter "},
            {"action": "screenshot", "filename": " shot.png "},
            {"action": "eval_js", "script": " document.title "},
        ]
        result = validate_workflow_steps(raw)
        self.assertEqual(len(result), 10)
        self.assertEqual(result[0], {"action": "goto", "url": "https://example.com"})
        self.assertEqual(result[1], {"action": "wait", "seconds": 0.5})
        self.assertEqual(result[2], {"action": "click", "selector": "#submit"})
        self.assertEqual(result[3], {"action": "type", "selector": "input[name='q']", "text": "hello"})
        self.assertEqual(result[4], {"action": "type", "selector": "#clear", "text": ""})
        self.assertEqual(result[5], {"action": "scroll", "delta_y": 300})
        self.assertEqual(result[6], {"action": "scroll", "delta_y": -120.5})
        self.assertEqual(result[7], {"action": "press", "key": "Enter"})
        self.assertEqual(result[8], {"action": "screenshot", "filename": "shot.png"})
        self.assertEqual(result[9], {"action": "eval_js", "script": "document.title"})

    def test_empty_steps_list(self) -> None:
        self.assertEqual(validate_workflow_steps([]), [])

    def test_invalid_inputs_raise_value_error(self) -> None:
        invalid_cases = [
            "not a list",
            [123],
            [{}],
            [{"action": "unknown_action"}],
            [{"action": "goto"}],
            [{"action": "goto", "url": "   "}],
            [{"action": "wait"}],
            [{"action": "wait", "seconds": -1}],
            [{"action": "wait", "seconds": "abc"}],
            [{"action": "wait", "seconds": True}],
            [{"action": "click"}],
            [{"action": "click", "selector": ""}],
            [{"action": "type", "selector": "#a"}],
            [{"action": "type", "selector": "#a", "text": None}],
            [{"action": "scroll"}],
            [{"action": "scroll", "delta_y": "nan_text"}],
            [{"action": "press"}],
            [{"action": "screenshot"}],
            [{"action": "eval_js"}],
        ]
        for case in invalid_cases:
            with self.subTest(case=case):
                with self.assertRaises(ValueError):
                    validate_workflow_steps(case)  # type: ignore[arg-type]

    def test_supported_actions_tuple(self) -> None:
        self.assertEqual(
            set(SUPPORTED_ACTIONS),
            {
                "goto",
                "wait",
                "click",
                "type",
                "scroll",
                "press",
                "screenshot",
                "eval_js",
                "wait_for_selector",
                "click_human",
                "type_human",
                "if_exists",
                "loop",
                "random_wait",
                "random_scroll",
                "random_goto",
                "select_option",
                "upload_file",
                "wait_for_network_idle",
                "switch_tab",
                "extract_schema",
                "assert_health",
                "if_url_contains",
                "retry",
                "fill_2fa",
            },
        )


class TestBuiltinPresets(unittest.TestCase):
    def test_builtin_presets_structure(self) -> None:
        presets = builtin_presets()
        self.assertEqual(len(presets), 17)
        self.assertEqual(presets, WorkflowStore.builtin_presets())

        names = [p["name"] for p in presets]
        self.assertIn("Kiểm tra IP & Fingerprint", names)
        self.assertIn("Làm ấm Google Search", names)
        self.assertIn("Chụp ảnh trang web", names)
        self.assertIn("Cookie Robot VN (Pre-Login)", names)
        self.assertIn("Cookie Robot Global (Pre-Login)", names)
        self.assertIn("Facebook Warm-up Tự nhiên", names)
        self.assertIn("Facebook Nick mới (An toàn 1-3 ngày)", names)
        self.assertIn("TikTok Warm-up For You", names)
        self.assertIn("YouTube Warm-up & Shorts", names)
        self.assertIn("TikTok Studio Check", names)
        self.assertIn("YouTube Studio Check", names)
        self.assertIn("Nuôi Cookie Đa nền tảng (Profile Chung)", names)

        for preset in presets:
            for key in ("id", "name", "description", "steps", "created_at"):
                self.assertIn(key, preset)
                self.assertTrue(preset[key])
            validated = validate_workflow_steps(preset["steps"])
            self.assertEqual(validated, preset["steps"])


class TestWorkflowStore(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.store_path = Path(self.tmpdir.name) / "workflows.json"

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_crud_and_persistence(self) -> None:
        store = WorkflowStore(self.store_path)
        self.assertEqual(store.list(), [])

        created = store.create(
            name="Test Flow",
            description="Sample workflow",
            steps=[
                {"action": "goto", "url": "https://example.com"},
                {"action": "screenshot", "filename": "home.png"},
            ],
        )
        self.assertTrue(created["id"])
        self.assertEqual(created["name"], "Test Flow")
        self.assertEqual(created["description"], "Sample workflow")
        self.assertEqual(len(created["steps"]), 2)
        self.assertTrue(created["created_at"])

        # Reload from disk
        reloaded = WorkflowStore(self.store_path)
        self.assertEqual(len(reloaded.list()), 1)
        fetched = reloaded.get(created["id"])
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched["name"], "Test Flow")

        # Update
        updated = reloaded.update(
            created["id"],
            name="Updated Flow",
            steps=[{"action": "wait", "seconds": 1}],
        )
        self.assertEqual(updated["name"], "Updated Flow")
        self.assertEqual(updated["steps"], [{"action": "wait", "seconds": 1.0}])

        # Verify persisted update
        reloaded2 = WorkflowStore(self.store_path)
        self.assertEqual(reloaded2.get(created["id"])["name"], "Updated Flow")

        # Delete
        self.assertTrue(reloaded2.delete(created["id"]))
        self.assertFalse(reloaded2.delete(created["id"]))
        self.assertEqual(WorkflowStore(self.store_path).list(), [])

    def test_validation_and_errors(self) -> None:
        store = WorkflowStore(self.store_path)
        with self.assertRaises(ValueError):
            store.create(name="  ", steps=[])

        wf = store.create(name="Unique", steps=[], workflow_id="wf-1")
        self.assertEqual(wf["id"], "wf-1")
        with self.assertRaises(ValueError):
            store.create(name="Dup", steps=[], workflow_id="wf-1")

        with self.assertRaises(KeyError):
            store.update("nonexistent", name="X")


class TestExecutePlaywrightWorkflow(unittest.TestCase):
    def test_execute_all_steps_on_mock_page(self) -> None:
        page = MagicMock()
        logs: list[str] = []

        with tempfile.TemporaryDirectory() as tmpdir:
            steps = [
                {"action": "goto", "url": "https://example.com"},
                {"action": "wait", "seconds": 0},
                {"action": "click", "selector": "#btn"},
                {"action": "type", "selector": "#input", "text": "cloak"},
                {"action": "scroll", "delta_y": 500},
                {"action": "press", "key": "Enter"},
                {"action": "screenshot", "filename": "../nested/cap.png"},
                {"action": "eval_js", "script": "1 + 1"},
            ]
            result = execute_playwright_workflow(
                page,
                steps,
                on_log=logs.append,
                screenshot_dir=tmpdir,
            )

            expected_shot = str(Path(tmpdir) / "cap.png")
            self.assertTrue(result["ok"])
            self.assertEqual(result["completed"], 8)
            self.assertEqual(result["total"], 8)
            self.assertEqual(result["screenshots"], [expected_shot])

            page.goto.assert_called_once_with("https://example.com")
            page.click.assert_called_once_with("#btn")
            page.fill.assert_called_once_with("#input", "cloak")
            page.mouse.wheel.assert_called_once_with(0, 500)
            page.keyboard.press.assert_called_once_with("Enter")
            page.screenshot.assert_called_once_with(path=expected_shot)
            page.evaluate.assert_called_once_with("1 + 1")
            self.assertTrue(len(logs) >= 8)

    def test_stop_event_aborts_execution(self) -> None:
        page = MagicMock()
        stop_event = threading.Event()
        stop_event.set()

        result = execute_playwright_workflow(
            page,
            [{"action": "goto", "url": "https://example.com"}],
            stop_event=stop_event,
        )
        self.assertFalse(result["ok"])
        self.assertTrue(result.get("stopped"))
        self.assertEqual(result["completed"], 0)
        self.assertEqual(result["total"], 1)
        page.goto.assert_not_called()

    def test_step_exception_returns_error_dict(self) -> None:
        page = MagicMock()
        page.click.side_effect = RuntimeError("Element not found")

        result = execute_playwright_workflow(
            page,
            [
                {"action": "goto", "url": "https://example.com"},
                {"action": "click", "selector": "#missing"},
            ],
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["completed"], 1)
        self.assertEqual(result["total"], 2)
        self.assertIn("Element not found", result["error"])


class TestWorkflowV2Features(unittest.TestCase):
    def test_v2_steps_variables_and_batch_runner(self) -> None:
        from workflow_core import load_variables_file, run_batch_workflow, substitute_variables

        self.assertEqual(
            substitute_variables("https://example.com/?u={{email}}", {"email": "a@b.com"}),
            "https://example.com/?u=a@b.com",
        )

        steps = validate_workflow_steps(
            [
                {"action": "wait_for_selector", "selector": "#email", "timeout_ms": 5000},
                {"action": "type_human", "selector": "#email", "text": "{{email}}", "delay_ms": 10},
                {"action": "click_human", "selector": "#submit"},
                {
                    "action": "if_exists",
                    "selector": "#otp",
                    "steps": [{"action": "type", "selector": "#otp", "text": "123456"}],
                },
                {
                    "action": "loop",
                    "count": 2,
                    "steps": [{"action": "eval_js", "script": "window.n={{loop_index}}"}],
                },
            ]
        )
        self.assertEqual(len(steps), 5)

        calls: list[tuple[str, Any]] = []

        class MockPageV2:
            class mouse:
                @staticmethod
                def wheel(dx, dy):
                    pass

            class keyboard:
                @staticmethod
                def press(k):
                    pass

            def wait_for_selector(self, sel, timeout=10000):
                calls.append(("wait_for_selector", sel))

            def hover(self, sel):
                calls.append(("hover", sel))

            def click(self, sel):
                calls.append(("click", sel))

            def type(self, sel, text, delay=0):
                calls.append(("type", (sel, text)))

            def fill(self, sel, text):
                calls.append(("fill", (sel, text)))

            def query_selector(self, sel):
                return object() if sel == "#otp" else None

            def evaluate(self, script):
                calls.append(("eval_js", script))

        res = execute_playwright_workflow(MockPageV2(), steps, variables={"email": "user@test.io"})
        self.assertTrue(res["ok"])
        self.assertIn(("type", ("#email", "user@test.io")), calls)
        self.assertIn(("fill", ("#otp", "123456")), calls)
        self.assertIn(("eval_js", "window.n=1"), calls)
        self.assertIn(("eval_js", "window.n=2"), calls)

        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "vars.csv"
            csv_path.write_text("email,code\na@b.com,111\nc@d.com,222\n", encoding="utf-8")
            rows = load_variables_file(csv_path)
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[1]["email"], "c@d.com")

            batch = run_batch_workflow(
                ["p1", "p2"],
                [{"action": "goto", "url": "https://{{email}}.example"}],
                lambda pid, st, v: {"ok": True, "email": v["email"]},
                variables_rows=rows,
                max_concurrency=2,
            )
            self.assertTrue(batch["ok"])
            self.assertEqual(batch["succeeded"], 2)
            self.assertEqual(batch["results"]["p1"]["email"], "a@b.com")
            self.assertEqual(batch["results"]["p2"]["email"], "c@d.com")

    def test_random_wait_scroll_goto_actions(self) -> None:
        mock_page = MagicMock()
        mock_page.mouse = MagicMock()
        steps = [
            {"action": "random_goto", "urls": ["https://a.example", "https://b.example"]},
            {"action": "random_wait", "min_seconds": 0.01, "max_seconds": 0.02},
            {"action": "random_scroll", "min_y": 100, "max_y": 200},
        ]
        res = execute_playwright_workflow(mock_page, steps)
        self.assertTrue(res["ok"])
        self.assertEqual(res["completed"], 3)
        mock_page.goto.assert_called_once()
        self.assertGreaterEqual(mock_page.mouse.wheel.call_count, 2)


if __name__ == "__main__":
    unittest.main()
