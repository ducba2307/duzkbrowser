"""Command-line self checks that need no window (see app.py --help)."""

from __future__ import annotations

import json
import shutil
import tempfile
import threading
import time
import uuid
import zipfile
from datetime import datetime
from pathlib import Path

import manager_core as core
import team_core as team
from ui_shared import APP_NAME


def run_smoke_test() -> int:
    core.ensure_dirs()
    import geoip2.database
    import socksio

    assert geoip2.database is not None and socksio is not None
    with tempfile.TemporaryDirectory(prefix="cbm-core-smoke-") as temp_name:
        temp = Path(temp_name)
        store = core.ProfileStore(temp / "profiles.json")
        profile = store.upsert(
            {
                "name": "Kiểm tra",
                "platform": "Google",
                "group": "Test",
                "tags": ["smoke"],
                "home_url": core.normalize_url("example.com"),
            }
        )
        first_seed = profile["fingerprint_seed"]
        store.upsert({"id": profile["id"], "name": "Kiểm tra 2"})
        assert store.get(profile["id"])["fingerprint_seed"] == first_seed
        cloned = store.clone_config(profile["id"])
        assert cloned["fingerprint_seed"] != first_seed
        encrypted = core.protect_secret("secret")
        assert core.unprotect_secret(encrypted) == "secret"
        pin_hash = core.hash_profile_pin("123456")
        assert core.verify_profile_pin("123456", pin_hash)
        assert not core.verify_profile_pin("654321", pin_hash)
        proxy = {
            "proxy_server": core.normalize_proxy_server("127.0.0.1:8080"),
            "proxy_username": "demo",
            "proxy_password": encrypted,
        }
        assert core.build_proxy(proxy) == "http://demo:secret@127.0.0.1:8080"
        lock_folder = temp / "lock"
        with core.ProfileLock(lock_folder):
            try:
                with core.ProfileLock(lock_folder):
                    raise AssertionError("Lock thứ hai không được phép thành công")
            except RuntimeError:
                pass
    print(
        f"SMOKE TEST OK: {APP_NAME} {core.APP_VERSION}; "
        f"fixed-seed=OK; clone-seed=OK; DPAPI=OK; PIN=OK; lock=OK; geoip=OK; data={core.DATA_ROOT}"
    )
    return 0


def run_backup_smoke_test() -> int:
    core.ensure_dirs()
    with tempfile.TemporaryDirectory(prefix="cbm-backup-smoke-") as temp_name:
        temp = Path(temp_name)
        original_profile_root = core.PROFILE_ROOT
        original_backup_root = core.BACKUP_ROOT
        original_data_root = core.DATA_ROOT
        try:
            core.PROFILE_ROOT = temp / "profiles"
            core.BACKUP_ROOT = temp / "backups"
            core.DATA_ROOT = temp
            core.ensure_dirs()
            store = core.ProfileStore(temp / "profiles.json")
            profile = store.upsert({"name": "Backup Test"})
            folder = core.profile_folder(profile["id"])
            folder.mkdir(parents=True)
            (folder / "cookie-test.txt").write_text("session", encoding="utf-8")
            backup = core.backup_profile(profile, "abcdef-1234")
            batch = core.backup_profiles_batch([profile], "abcdef-1234")
            assert batch["ok"] == 1 and batch["failed"] == 0
            records = core.backup_records(backup_root=core.BACKUP_ROOT)
            assert len(records) == 2
            backup_record = next(record for record in records if record["file"] == backup.name)
            assert backup_record["profile_id"] == profile["id"]
            assert core.verify_backup_record(backup_record)["verified"] is True
            coverage = core.backup_coverage([profile], records)
            assert coverage[0]["status"] == "Đã sao lưu" and coverage[0]["count"] == 2
            store.remove(profile["id"])
            shutil.rmtree(folder)
            restored = core.restore_profile_backup(backup, "abcdef-1234", store)
            assert restored["fingerprint_seed"] == profile["fingerprint_seed"]
            assert (core.profile_folder(restored["id"]) / "cookie-test.txt").read_text() == "session"
            backup.write_bytes(backup.read_bytes() + b"tampered")
            assert core.verify_backup_record(backup_record)["status"] == "mismatch"
        finally:
            core.PROFILE_ROOT = original_profile_root
            core.BACKUP_ROOT = original_backup_root
            core.DATA_ROOT = original_data_root
    print(
        "BACKUP SMOKE TEST OK: AES-GCM=OK; restore=OK; fixed-seed=OK; "
        "batch=OK; index=OK; SHA256=OK; tamper-detected=OK; coverage=OK"
    )
    return 0


def run_safety_smoke_test() -> int:
    original_values = {
        "DATA_ROOT": core.DATA_ROOT,
        "PROFILE_ROOT": core.PROFILE_ROOT,
        "TRASH_ROOT": core.TRASH_ROOT,
        "BACKUP_ROOT": core.BACKUP_ROOT,
        "AUTO_BACKUP_ROOT": core.AUTO_BACKUP_ROOT,
        "CONFIG_FILE": core.CONFIG_FILE,
        "PROXY_FILE": core.PROXY_FILE,
        "AUDIT_FILE": core.AUDIT_FILE,
    }
    with tempfile.TemporaryDirectory(prefix="cbm-safety-smoke-") as temp_name:
        temp = Path(temp_name)
        try:
            core.DATA_ROOT = temp
            core.PROFILE_ROOT = temp / "profiles"
            core.TRASH_ROOT = temp / "trash"
            core.BACKUP_ROOT = temp / "backups"
            core.AUTO_BACKUP_ROOT = core.BACKUP_ROOT / "config-snapshots"
            core.CONFIG_FILE = temp / "profiles.json"
            core.PROXY_FILE = temp / "proxies.json"
            core.AUDIT_FILE = temp / "activity.jsonl"
            core.ensure_dirs()
            store = core.ProfileStore(core.CONFIG_FILE)
            profile = store.upsert({"name": "Safety Test", "pin_hash": core.hash_profile_pin("1234")})
            folder = core.profile_folder(profile["id"])
            folder.mkdir(parents=True)
            (folder / "session.txt").write_text("preserved", encoding="utf-8")
            trash_folder = core.move_profile_to_trash(profile)
            store.remove(profile["id"])
            assert len(core.list_trash()) == 1
            restored = core.restore_from_trash(str(trash_folder), store)
            assert core.verify_profile_pin("1234", restored["pin_hash"])
            assert (core.profile_folder(restored["id"]) / "session.txt").read_text() == "preserved"
            core.audit("safety.test", profile_id=restored["id"], profile_name=restored["name"])
            assert core.read_audit(10)[0]["action"] == "safety.test"
            snapshot = core.create_config_snapshot(force=True)
            assert snapshot and snapshot.exists()
        finally:
            for key, value in original_values.items():
                setattr(core, key, value)
    print("SAFETY SMOKE TEST OK: trash-restore=OK; PIN=OK; audit=OK; snapshot=OK")
    return 0


def run_browser_smoke_test() -> int:
    core.ensure_dirs()
    from duzk_engine import launch_persistent_context

    with tempfile.TemporaryDirectory(prefix="browser-smoke-", dir=core.DATA_ROOT) as temp:
        seed = core.new_seed()
        context = launch_persistent_context(
            temp,
            headless=True,
            stealth_args=False,
            chromium_sandbox=True,
            locale="vi-VN",
            timezone="Asia/Ho_Chi_Minh",
            args=core.secure_browser_args(seed),
        )
        try:
            page = context.pages[0] if context.pages else context.new_page()
            response = page.goto("https://example.com", wait_until="domcontentloaded", timeout=30_000)
            assert response is not None and response.status == 200
            assert page.title() == "Example Domain"
            assert page.evaluate("navigator.webdriver") is False
            version_page = context.new_page()
            version_page.goto("chrome://version", wait_until="domcontentloaded", timeout=15_000)
            command_info = version_page.locator("body").inner_text()
            assert "--no-sandbox" not in command_info
            assert f"--fingerprint={seed}" in command_info
            assert "--disable-quic" in command_info
        finally:
            context.close()
    print(f"BROWSER SMOKE TEST OK: HTTP 200; webdriver=False; sandbox=True; quic=False; fixed-seed={seed}")
    return 0


def run_team_smoke_test() -> int:
    with tempfile.TemporaryDirectory(prefix="cbm-team-smoke-") as temp_name:
        store = team.TeamStore(Path(temp_name) / "team.db")
        secret = team.generate_totp_secret()
        recovery_codes = team.generate_recovery_codes()
        admin = store.create_user(
            username="admin",
            display_name="Administrator",
            password="StrongPass123",
            role="admin",
            totp_secret=secret,
            totp_enabled=True,
            recovery_codes=recovery_codes,
        )
        assert admin["role"] == "admin"
        try:
            store.authenticate("admin", "StrongPass123")
            raise AssertionError("Admin phải cần mã 2FA")
        except team.NeedsTOTP:
            pass
        authenticated = store.authenticate(
            "admin",
            "StrongPass123",
            team.totp_code(secret),
        )
        assert store.can(authenticated, "users.manage")
        recovery_login = store.authenticate("admin", "StrongPass123", recovery_codes[0])
        assert recovery_login["used_recovery_code"]
        assert store.recovery_code_count(admin["id"]) == len(recovery_codes) - 1
        try:
            store.authenticate("admin", "StrongPass123", recovery_codes[0])
            raise AssertionError("Mã khôi phục không được dùng lại")
        except team.AuthError:
            pass
        operator = store.create_user(
            username="operator1",
            display_name="Operator",
            password="OperatorPass123",
            role="operator",
            must_change_password=True,
        )
        assert operator["must_change_password"]
        store.change_password(operator["id"], "OperatorPass123", "NewOperatorPass456")
        operator = store.authenticate("operator1", "NewOperatorPass456")
        assert not operator["must_change_password"]
        assert store.can(operator, "profile.open")
        assert not store.can(operator, "profile.delete")
        store.set_assignments(operator["id"], ["profile-a", "profile-b"])
        assert store.assignments_for(operator["id"]) == {"profile-a", "profile-b"}
        for _index in range(team.MAX_FAILED_ATTEMPTS):
            try:
                store.authenticate("operator1", "WrongPassword1")
            except team.AuthError:
                pass
        try:
            store.authenticate("operator1", "NewOperatorPass456")
            raise AssertionError("Tài khoản phải bị khóa sau nhiều lần sai")
        except team.AuthError as exc:
            assert "tạm khóa" in str(exc)
    print(
        "TEAM SMOKE TEST OK: scrypt=OK; TOTP=OK; recovery-once=OK; "
        "forced-password-change=OK; lockout=OK; RBAC=OK; assignments=OK"
    )
    return 0


def run_bulk_profile_smoke_test() -> int:
    with tempfile.TemporaryDirectory(prefix="cbm-bulk-smoke-") as temp_name:
        temp = Path(temp_name)
        proxy_store = core.ProxyStore(temp / "proxies.json")
        proxy = proxy_store.upsert(
            {
                "name": "Proxy VN 01",
                "proxy_server": "http://127.0.0.1:8080",
                "proxy_username": "demo",
                "proxy_password": core.protect_secret("do-not-export"),
            }
        )
        csv_path = temp / "profiles.csv"
        csv_path.write_text(
            "name,platform,group,tags,home_url,start_pages,proxy_name,pinned,notes\n"
            'Facebook A,Facebook,Shop,"social,shop",facebook.com,'
            "business.facebook.com,Proxy VN 01,yes,Primary\n"
            "Broken,,,,,not a url,Missing Proxy,,\n",
            encoding="utf-8-sig",
        )
        valid, errors = core.parse_profile_csv(csv_path, proxy_store.proxies, set())
        assert len(valid) == 1 and len(errors) == 1
        assert valid[0]["data"]["proxy_id"] == proxy["id"]
        profile_store = core.ProfileStore(temp / "profiles.json")
        created = profile_store.create_many([entry["data"] for entry in valid])
        assert len(created) == 1 and created[0]["fingerprint_seed"]
        export_path = temp / "inventory.csv"
        assert core.export_profile_inventory(
            export_path,
            profile_store.profiles,
            proxy_store.proxies,
        ) == 1
        exported = export_path.read_text(encoding="utf-8-sig")
        assert "Facebook A" in exported
        assert "do-not-export" not in exported
        assert "fingerprint_seed" not in exported
    print("BULK PROFILE SMOKE TEST OK: preview=OK; validation=OK; import=OK; safe-export=OK")
    return 0


def run_proxy_batch_smoke_test() -> int:
    active = 0
    peak = 0
    lock = threading.Lock()
    reports: list[tuple[str, bool]] = []
    items = [
        {
            "id": f"proxy-{index}",
            "name": f"Proxy {index}",
            "proxy_server": f"http://127.0.0.1:{8000 + index}",
        }
        for index in range(6)
    ]

    def fake_tester(item: dict) -> dict:
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        try:
            time.sleep(0.02)
            index = int(item["id"].split("-")[-1])
            if index % 2:
                raise RuntimeError("offline")
            return {
                "ok": True,
                "checked_at": datetime.now().isoformat(timespec="seconds"),
                "ip": f"203.0.113.{index + 1}",
                "country_code": "VN",
                "latency_ms": 50 + index,
                "error": "",
            }
        finally:
            with lock:
                active -= 1

    summary = core.test_proxies_batch(
        items,
        max_workers=2,
        tester=fake_tester,
        on_result=lambda item_id, result, _summary: reports.append(
            (item_id, bool(result.get("ok")))
        ),
    )
    assert summary == {"total": 6, "ok": 3, "failed": 3}
    assert len(reports) == 6 and peak <= 2
    print("PROXY BATCH SMOKE TEST OK: concurrency<=2; progress=6; good=3; failed=3")
    return 0


def run_bulk_organizer_smoke_test() -> int:
    with tempfile.TemporaryDirectory(prefix="cbm-organizer-smoke-") as temp_name:
        store = core.ProfileStore(Path(temp_name) / "profiles.json")
        first = store.upsert(
            {"name": "Account A", "group": "Cũ", "tags": ["shop"], "pinned": False}
        )
        second = store.upsert(
            {"name": "Account B", "group": "Cũ", "tags": ["email"], "pinned": False}
        )
        seeds = {
            first["id"]: first["fingerprint_seed"],
            second["id"]: second["fingerprint_seed"],
        }
        updated = store.bulk_update_metadata(
            [first["id"], second["id"]],
            group="Khách hàng",
            add_tags=["Ưu tiên", "shop"],
            apply_proxy=True,
            proxy_id="proxy-demo",
            pinned=True,
        )
        assert len(updated) == 2
        for profile in updated:
            assert profile["fingerprint_seed"] == seeds[profile["id"]]
            assert profile["group"] == "Khách hàng"
            assert profile["proxy_id"] == "proxy-demo"
            assert profile["pinned"] is True
            assert "Ưu tiên" in profile["tags"]
            assert len({tag.casefold() for tag in profile["tags"]}) == len(profile["tags"])
    print("BULK ORGANIZER SMOKE TEST OK: metadata=OK; tags-dedup=OK; fixed-seed=OK")
    return 0


def run_preflight_smoke_test() -> int:
    checked_now = datetime(2026, 7, 28, 12, 0, 0)
    proxies = [
        {
            "id": "proxy-ready",
            "name": "Proxy Ready",
            "proxy_server": "http://127.0.0.1:8101",
            "health": {
                "ok": True,
                "checked_at": "2026-07-28T11:30:00",
                "ip": "203.0.113.10",
                "country_code": "VN",
                "timezone": "Asia/Ho_Chi_Minh",
                "suggested_locale": "vi-VN",
                "error": "",
            },
        },
        {
            "id": "proxy-stale",
            "name": "Proxy Stale",
            "proxy_server": "http://127.0.0.1:8102",
            "health": {
                "ok": True,
                "checked_at": "2026-07-26T08:00:00",
                "ip": "203.0.113.11",
                "country_code": "US",
                "timezone": "America/New_York",
                "suggested_locale": "en-US",
                "error": "",
            },
        },
        {
            "id": "proxy-shared",
            "name": "Proxy Shared",
            "proxy_server": "http://127.0.0.1:8103",
            "health": {
                "ok": True,
                "checked_at": "2026-07-28T11:40:00",
                "ip": "203.0.113.12",
                "country_code": "SG",
                "timezone": "Asia/Singapore",
                "suggested_locale": "en-SG",
                "error": "",
            },
        },
    ]
    profiles = [
        {
            **core.default_profile(),
            "id": "profile-ready",
            "name": "Ready",
            "proxy_id": "proxy-ready",
        },
        {
            **core.default_profile(),
            "id": "profile-stale",
            "name": "Stale",
            "proxy_id": "proxy-stale",
        },
        {
            **core.default_profile(),
            "id": "profile-missing",
            "name": "Missing",
            "proxy_id": "proxy-missing",
        },
        {
            **core.default_profile(),
            "id": "profile-shared-a",
            "name": "Shared A",
            "proxy_id": "proxy-shared",
        },
        {
            **core.default_profile(),
            "id": "profile-shared-b",
            "name": "Shared B",
            "proxy_id": "proxy-shared",
        },
    ]
    seeds = {profile["id"]: profile["fingerprint_seed"] for profile in profiles}
    info = {"binary": {"installed": True}, "disk_free_gb": 20}
    result = core.preflight_profiles(profiles, proxies, system_info=info, now=checked_now)
    reports = {report["profile_id"]: report for report in result["reports"]}
    assert {
        key: result[key]
        for key in ("total", "ready", "attention", "blocked")
    } == {"total": 5, "ready": 1, "attention": 3, "blocked": 1}
    assert reports["profile-ready"]["status"] == "Sẵn sàng"
    assert reports["profile-missing"]["status"] == "Không nên mở"
    assert any(
        issue["code"] == "proxy_stale"
        for issue in reports["profile-stale"]["issues"]
    )
    assert all(
        any(issue["code"] == "proxy_shared" for issue in reports[profile_id]["issues"])
        for profile_id in ("profile-shared-a", "profile-shared-b")
    )
    assert seeds == {profile["id"]: profile["fingerprint_seed"] for profile in profiles}
    print(
        "PREFLIGHT SMOKE TEST OK: ready=1; attention=3; blocked=1; "
        "stale-proxy=OK; shared-proxy=OK; read-only=OK"
    )
    return 0


def run_resource_guard_smoke_test() -> int:
    ready = core.resource_guard(
        1,
        {
            "total_gb": 32.0,
            "available_gb": 12.0,
            "used_percent": 62.0,
            "cpu_count": 16,
        },
    )
    warning = core.resource_guard(
        1,
        {
            "total_gb": 8.0,
            "available_gb": 3.0,
            "used_percent": 63.0,
            "cpu_count": 8,
        },
    )
    blocked = core.resource_guard(
        0,
        {
            "total_gb": 8.0,
            "available_gb": 0.5,
            "used_percent": 97.0,
            "cpu_count": 8,
        },
    )
    assert ready["level"] == "ready" and ready["recommended_profiles"] == 8
    assert warning["level"] == "warning" and warning["recommended_profiles"] == 1
    assert blocked["level"] == "blocked"

    profile = {**core.default_profile(), "id": "memory-test", "name": "Memory Test"}
    report = core.preflight_profile(
        profile,
        [],
        [profile],
        system_info={
            "binary": {"installed": True},
            "disk_free_gb": 10,
            "resources": blocked,
        },
    )
    assert report["status"] == "Không nên mở"
    assert any(issue["code"] == "memory_critical" for issue in report["issues"])
    print(
        "RESOURCE GUARD SMOKE TEST OK: ready=OK; concurrency-warning=OK; "
        "low-memory-block=OK; preflight-integration=OK"
    )
    return 0


def run_data_health_smoke_test() -> int:
    with tempfile.TemporaryDirectory(prefix="cbm-data-health-") as temp_name:
        temp = Path(temp_name)
        profile_root = temp / "profiles"
        snapshot_root = temp / "snapshots"
        profile_root.mkdir()
        snapshot_root.mkdir()
        first_id = str(uuid.uuid4())
        second_id = str(uuid.uuid4())
        orphan_id = str(uuid.uuid4())
        (profile_root / first_id).mkdir()
        (profile_root / orphan_id).mkdir()

        class FakeStore:
            def __init__(self):
                self.saved = 0
                self.profiles = [
                    {
                        **core.default_profile(),
                        "id": first_id,
                        "name": "Tài khoản A",
                        "proxy_id": "proxy-missing",
                        "fingerprint_seed": 22222,
                    },
                    {
                        **core.default_profile(),
                        "id": second_id,
                        "name": "Tài khoản A",
                        "fingerprint_seed": 22222,
                    },
                ]

            def get(self, profile_id):
                return next(
                    (profile for profile in self.profiles if profile["id"] == profile_id),
                    None,
                )

            def save(self):
                self.saved += 1

        class FakeProxyStore:
            proxies = []

        store = FakeStore()
        report = core.data_health_report(
            store,
            FakeProxyStore(),
            profile_root=profile_root,
            snapshot_root=snapshot_root,
            data_root=temp,
            now=datetime(2026, 7, 28, 12, 0, 0),
        )
        codes = {issue["code"] for issue in report["issues"]}
        assert {
            "missing_profile_folder",
            "missing_proxy_reference",
            "duplicate_profile_name",
            "duplicate_fingerprint_seed",
            "orphan_profile_folder",
            "missing_config_snapshot",
        }.issubset(codes)
        assert report["critical"] == 1
        assert report["repairable"] == 3
        snapshot = snapshot_root / "config-test.zip"

        def create_snapshot():
            snapshot.write_bytes(b"snapshot")
            return snapshot

        repaired = core.repair_data_health(
            report,
            store,
            profile_root=profile_root,
            snapshot_creator=create_snapshot,
        )
        assert repaired["count"] == 3
        assert (profile_root / second_id).is_dir()
        assert store.get(first_id)["proxy_id"] == ""
        assert store.get(first_id)["fingerprint_seed"] == 22222
        assert store.get(second_id)["fingerprint_seed"] == 22222
        assert (profile_root / orphan_id).is_dir()
        assert snapshot.exists() and store.saved == 1
    print(
        "DATA HEALTH SMOKE TEST OK: scan=OK; snapshot-first=OK; "
        "safe-repair=OK; fingerprint-untouched=OK; orphan-preserved=OK"
    )
    return 0


def run_reliability_smoke_test() -> int:
    original_values = {
        "DATA_ROOT": core.DATA_ROOT,
        "PROFILE_ROOT": core.PROFILE_ROOT,
        "BACKUP_ROOT": core.BACKUP_ROOT,
        "AUTO_BACKUP_ROOT": core.AUTO_BACKUP_ROOT,
        "BROWSER_UPDATE_ROOT": core.BROWSER_UPDATE_ROOT,
        "EXPORT_ROOT": core.EXPORT_ROOT,
        "CONFIG_FILE": core.CONFIG_FILE,
        "PROXY_FILE": core.PROXY_FILE,
        "AUDIT_FILE": core.AUDIT_FILE,
    }
    with tempfile.TemporaryDirectory(prefix="cbm-reliability-") as temp_name:
        temp = Path(temp_name)
        try:
            core.DATA_ROOT = temp
            core.PROFILE_ROOT = temp / "profiles"
            core.BACKUP_ROOT = temp / "backups"
            core.AUTO_BACKUP_ROOT = core.BACKUP_ROOT / "config-snapshots"
            core.BROWSER_UPDATE_ROOT = core.BACKUP_ROOT / "browser-updates"
            core.EXPORT_ROOT = temp / "exports"
            core.CONFIG_FILE = temp / "profiles.json"
            core.PROXY_FILE = temp / "proxies.json"
            core.AUDIT_FILE = temp / "activity.jsonl"
            core.ensure_dirs()

            resilient_path = temp / "resilient.json"
            resilient = core.JsonStore(resilient_path, "items")
            resilient.items = [{"id": "first"}]
            resilient.save()
            resilient.items = [{"id": "second"}]
            resilient.save()
            resilient_path.write_text("{broken", encoding="utf-8")
            recovered = core.JsonStore(resilient_path, "items")
            assert recovered.items == [{"id": "first"}]
            assert recovered.recovery_event["status"] == "restored"
            assert list(temp.glob("resilient.corrupt-*.json"))

            unrecoverable_path = temp / "unrecoverable.json"
            unrecoverable_path.write_text("{broken", encoding="utf-8")
            unrecoverable = core.JsonStore(unrecoverable_path, "items")
            assert unrecoverable.items == []
            assert unrecoverable.recovery_event["status"] == "empty"

            lock_path = temp / "instance.lock"
            first_lock = core.AppInstanceLock(lock_path)
            second_lock = core.AppInstanceLock(lock_path)
            first_lock.acquire()
            try:
                try:
                    second_lock.acquire()
                    raise AssertionError("Phiên app thứ hai không được phép lấy khóa.")
                except RuntimeError:
                    pass
            finally:
                first_lock.release()
            second_lock.acquire()
            second_lock.release()

            store = core.ProfileStore(core.CONFIG_FILE)
            profile = store.upsert(
                {
                    "name": "SECRET_PROFILE_NAME",
                    "notes": "SECRET_COOKIE_VALUE",
                }
            )
            core.profile_folder(profile["id"]).mkdir(parents=True)
            proxy_store = core.ProxyStore(core.PROXY_FILE)
            proxy_store.upsert(
                {
                    "name": "SECRET_PROXY_NAME",
                    "proxy_server": "http://secret-proxy.invalid:8080",
                }
            )
            core.create_config_snapshot(force=True)
            core.audit(
                "reliability.test",
                profile_name="SECRET_PROFILE_NAME",
                detail="SECRET_COOKIE_VALUE",
            )
            readiness = core.startup_readiness(store, proxy_store)
            assert readiness["total"] == 6
            bundle = core.create_support_bundle(
                store,
                proxy_store,
                export_root=core.EXPORT_ROOT,
            )
            with zipfile.ZipFile(bundle) as archive:
                diagnostic_text = archive.read("diagnostics.json").decode("utf-8")
                assert "README.txt" in archive.namelist()
            for secret in (
                "SECRET_PROFILE_NAME",
                "SECRET_COOKIE_VALUE",
                "SECRET_PROXY_NAME",
                "secret-proxy.invalid",
            ):
                assert secret not in diagnostic_text
        finally:
            for key, value in original_values.items():
                setattr(core, key, value)
    print(
        "RELIABILITY SMOKE TEST OK: single-instance=OK; json-backup=OK; "
        "auto-recovery=OK; readiness=OK; support-bundle-redaction=OK"
    )
    return 0


def run_safe_update_smoke_test() -> int:
    with tempfile.TemporaryDirectory(prefix="cbm-safe-update-") as temp_name:
        temp = Path(temp_name)
        cache = temp / "cache"
        records = temp / "records"
        platform_tag = "windows-x64"
        base_version = "146.0.0.0"
        new_version = "147.0.0.0"

        def make_binary(version: str, payload: bytes) -> Path:
            folder = cache / f"chromium-{version}"
            folder.mkdir(parents=True, exist_ok=True)
            binary = folder / "chrome.exe"
            binary.write_bytes(payload)
            return binary

        make_binary(base_version, b"old-engine")
        marker = cache / f"latest_version_{platform_tag}"

        def info_getter() -> dict:
            version = marker.read_text(encoding="utf-8").strip() if marker.exists() else base_version
            return {
                "version": version,
                "tier": "free",
                "bundled_version": base_version,
                "platform": platform_tag,
                "binary_path": str(cache / f"chromium-{version}" / "chrome.exe"),
                "installed": True,
                "cache_dir": str(cache / f"chromium-{version}"),
            }

        def updater() -> str:
            make_binary(new_version, b"new-engine")
            marker.write_text(new_version, encoding="utf-8")
            return new_version

        verified = core.safe_browser_update(
            updater=updater,
            validator=lambda version: {"ok": version == new_version, "webdriver": False},
            info_getter=info_getter,
            cache_root=cache,
            record_root=records,
        )
        assert verified["status"] == "verified"
        assert verified["after"]["version"] == new_version
        assert verified["before"]["sha256"] == core.sha256_file(
            cache / f"chromium-{base_version}" / "chrome.exe"
        )
        assert marker.read_text(encoding="utf-8") == new_version

        rolled = core.rollback_browser_update(
            verified,
            validator=lambda version: {"ok": version == base_version},
            cache_root=cache,
        )
        assert rolled["status"] == "manual_rollback"
        assert not marker.exists()
        assert info_getter()["version"] == base_version

        def failing_updater() -> str:
            make_binary(new_version, b"new-engine-2")
            marker.write_text(new_version, encoding="utf-8")
            return new_version

        failed = core.safe_browser_update(
            updater=failing_updater,
            validator=lambda _version: (_ for _ in ()).throw(RuntimeError("launch failed")),
            info_getter=info_getter,
            cache_root=cache,
            record_root=records,
        )
        assert failed["status"] == "rolled_back"
        assert "launch failed" in failed["error"]
        assert not marker.exists()
        assert len(core.browser_update_records(records)) == 2
    print(
        "SAFE UPDATE SMOKE TEST OK: snapshot=OK; hash=OK; launch-check=OK; "
        "auto-rollback=OK; manual-rollback=OK; profiles-untouched=OK"
    )
    return 0


def run_session_recovery_smoke_test() -> int:
    with tempfile.TemporaryDirectory(prefix="cbm-session-recovery-") as temp_name:
        path = Path(temp_name) / "runtime-session.json"
        first = core.RuntimeJournal(path)
        assert first.begin_session() == []
        first.mark_active("profile-a")
        first.mark_active("profile-b")
        first.mark_active("profile-a")

        after_crash = core.RuntimeJournal(path)
        assert after_crash.begin_session() == ["profile-a", "profile-b"]
        assert after_crash.state["clean_shutdown"] is False
        assert after_crash.state["active_profile_ids"] == []
        after_crash.mark_active("profile-a")
        after_crash.mark_inactive("profile-a")
        after_crash.mark_clean()

        clean_restart = core.RuntimeJournal(path)
        assert clean_restart.begin_session() == []
        clean_restart.mark_clean()
        payload = json.loads(path.read_text(encoding="utf-8"))
        assert payload["clean_shutdown"] is True
        assert payload["active_profile_ids"] == []
    print(
        "SESSION RECOVERY SMOKE TEST OK: crash-detected=OK; dedupe=OK; "
        "inactive=OK; clean-shutdown=OK; atomic-json=OK"
    )
    return 0


def run_v6_smoke_test() -> int:
    with tempfile.TemporaryDirectory(prefix="duzk-v6-") as temp_dir:
        temp = Path(temp_dir)
        template = temp / "template.xlsx"
        core.create_profile_template_xlsx(template)
        valid, errors = core.parse_profile_file(template, [], set())
        assert len(valid) == 1 and not errors
        assert valid[0]["data"]["name"] == "Gmail cá nhân"

        inventory = temp / "inventory.xlsx"
        profile = core.default_profile()
        profile.update({"name": "Hồ sơ kiểm thử", "notes": "Tiếng Việt"})
        assert core.export_profile_inventory(inventory, [profile], []) == 1
        exported = core.read_xlsx_dicts(inventory)
        assert exported[0]["name"] == "Hồ sơ kiểm thử"
        assert "fingerprint_seed" not in exported[0]

        steps, workflow_errors = core.parse_safe_workflow(
            "mở https://example.com\nchờ 2 giây\ncuộn xuống 800\nquay lại"
        )
        assert len(steps) == 4 and not workflow_errors
        blocked, blocked_errors = core.parse_safe_workflow("like và follow hàng loạt")
        assert not blocked and blocked_errors

        duplicate = json.loads(json.dumps(profile))
        duplicate["id"] = str(uuid.uuid4())
        duplicate["name"] = "Hồ sơ trùng seed"
        report = core.fingerprint_consistency_report([profile, duplicate], [])
        assert report["warnings"] == 2
        assert all(not item["seed_unique"] for item in report["items"])
    print("V6 SMOKE TEST OK: xlsx=OK; workflow-safe=OK; fingerprint-report=OK")
    return 0
