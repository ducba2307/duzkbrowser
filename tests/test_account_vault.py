from __future__ import annotations

import unittest

import account_vault as av
import manager_core


# RFC 6238 Appendix B secret: ASCII "12345678901234567890" -> Base32
RFC6238_SHA1_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"


class TestAccountStatuses(unittest.TestCase):
    def test_account_statuses_tuple(self) -> None:
        self.assertEqual(
            av.ACCOUNT_STATUSES,
            ("Live", "Đang nuôi", "Checkpoint", "Hạn chế", "Die"),
        )


class TestTotpGenerator(unittest.TestCase):
    def test_normalize_totp_secret_strips_whitespace_hyphens_and_uppercases(self) -> None:
        self.assertEqual(
            av.normalize_totp_secret("jbsw y3dp-ehpk 3pxp"),
            "JBSWY3DPEHPK3PXP",
        )
        self.assertEqual(
            av.normalize_totp_secret("  gezd-gnbv\tgy3t\nqojq  "),
            "GEZDGNBVGY3TQOJQ",
        )
        # Unpadded valid Base32 (decodes to b"foo")
        self.assertEqual(av.normalize_totp_secret("mzxw6"), "MZXW6")
        # Padded valid Base32
        self.assertEqual(av.normalize_totp_secret("mzxw6==="), "MZXW6===")

    def test_normalize_totp_secret_rejects_empty_and_invalid_inputs(self) -> None:
        invalid_secrets = [
            "",
            "   ",
            "---  ---",
            "JBSWY3DP!",
            "0189ABCD",  # 0, 1, 8, 9 are invalid in Base32
            "A",  # invalid Base32 length
            "AB=CDEFG",  # '=' in middle
            "========",  # decodes to empty bytes
        ]
        for bad in invalid_secrets:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    av.normalize_totp_secret(bad)

        with self.assertRaises(ValueError):
            av.normalize_totp_secret(None)  # type: ignore[arg-type]

    def test_rfc6238_sha1_test_vectors(self) -> None:
        # RFC 6238 Appendix B SHA-1 reference vectors (8 digits and 6 digits)
        vectors = [
            (59, "94287082", "287082", 1),
            (1111111109, "07081804", "081804", 1),
            (1111111111, "14050471", "050471", 29),
            (1234567890, "89005924", "005924", 30),
            (2000000000, "69279037", "279037", 10),
            (20000000000, "65353130", "353130", 10),
        ]
        spaced_secret = "gezd gnbv-gy3t qojq-gezd gnbv-gy3t qojq"
        for ts, expected_8, expected_6, expected_rem in vectors:
            with self.subTest(ts=ts):
                otp8, rem8 = av.generate_totp(RFC6238_SHA1_SECRET, for_time=ts, digits=8)
                self.assertEqual(otp8, expected_8)
                self.assertEqual(rem8, expected_rem)

                otp6, rem6 = av.generate_totp(spaced_secret, for_time=ts, digits=6)
                self.assertEqual(otp6, expected_6)
                self.assertEqual(rem6, expected_rem)

    def test_seconds_remaining_boundaries(self) -> None:
        _, rem0 = av.generate_totp(RFC6238_SHA1_SECRET, for_time=0)
        _, rem1 = av.generate_totp(RFC6238_SHA1_SECRET, for_time=1)
        _, rem29 = av.generate_totp(RFC6238_SHA1_SECRET, for_time=29.9)
        _, rem30 = av.generate_totp(RFC6238_SHA1_SECRET, for_time=30.0)
        self.assertEqual(rem0, 30)
        self.assertEqual(rem1, 29)
        self.assertEqual(rem29, 1)
        self.assertEqual(rem30, 30)

    def test_live_totp_and_validation_errors(self) -> None:
        code, remaining = av.generate_totp("jbsw y3dp ehpk 3pxp")
        self.assertEqual(len(code), 6)
        self.assertTrue(code.isdigit())
        self.assertGreaterEqual(remaining, 1)
        self.assertLessEqual(remaining, 30)

        with self.assertRaises(ValueError):
            av.generate_totp("", for_time=100)
        with self.assertRaises(ValueError):
            av.generate_totp("INVALID_0189", for_time=100)
        with self.assertRaises(ValueError):
            av.generate_totp(RFC6238_SHA1_SECRET, for_time=-1)
        with self.assertRaises(ValueError):
            av.generate_totp(RFC6238_SHA1_SECRET, for_time=100, step=0)
        with self.assertRaises(ValueError):
            av.generate_totp(RFC6238_SHA1_SECRET, for_time=100, digits=11)


class TestAccountFieldHelpers(unittest.TestCase):
    def test_apply_and_read_passthrough_when_no_crypto_fn(self) -> None:
        profile: dict = {"name": "FB Clone 01"}
        fields = {
            "account_username": "  fb_creator_01 ",
            "account_email": " creator01@example.com ",
            "account_password": "P@ssword!123",
            "account_2fa_secret": " jbsw y3dp ehpk 3pxp ",
            "account_recovery_email": " rec@example.com ",
            "account_status": " Đang nuôi ",
            "channel_url": " https://facebook.com/creator01 ",
            "last_warmed_at": " 2026-11-30T10:00:00 ",
        }
        updated = av.apply_account_fields(profile, fields)
        self.assertIs(updated, profile)
        self.assertEqual(profile["account_username"], "fb_creator_01")
        self.assertEqual(profile["account_email"], "creator01@example.com")
        self.assertEqual(profile["account_password"], "P@ssword!123")
        self.assertEqual(profile["account_2fa_secret"], "jbsw y3dp ehpk 3pxp")
        self.assertEqual(profile["account_recovery_email"], "rec@example.com")
        self.assertEqual(profile["account_status"], "Đang nuôi")
        self.assertEqual(profile["channel_url"], "https://facebook.com/creator01")
        self.assertEqual(profile["last_warmed_at"], "2026-11-30T10:00:00")

        secrets = av.read_account_secrets(profile)
        self.assertEqual(
            secrets,
            {
                "account_password": "P@ssword!123",
                "account_2fa_secret": "jbsw y3dp ehpk 3pxp",
            },
        )

    def test_encryption_injection_and_no_double_encryption(self) -> None:
        calls: list[str] = []

        def fake_encrypt(val: str) -> str:
            calls.append(val)
            return f"enc:{val}"

        def fake_decrypt(val: str) -> str:
            return val[4:] if val.startswith("enc:") else val

        profile: dict = {}
        av.apply_account_fields(
            profile,
            {
                "account_username": "tiktok_shop",
                "account_password": "my-password",
                "account_2fa_secret": "JBSWY3DPEHPK3PXP",
                "account_status": "Live",
            },
            encrypt_fn=fake_encrypt,
        )
        self.assertEqual(calls, ["my-password", "JBSWY3DPEHPK3PXP"])
        self.assertEqual(profile["account_password"], "enc:my-password")
        self.assertEqual(profile["account_2fa_secret"], "enc:JBSWY3DPEHPK3PXP")

        # Updating non-secret field must NOT re-encrypt existing secrets
        calls.clear()
        av.apply_account_fields(
            profile,
            {"account_status": "Checkpoint"},
            encrypt_fn=fake_encrypt,
        )
        self.assertEqual(calls, [])
        self.assertEqual(profile["account_password"], "enc:my-password")

        # Passing already-encrypted prefixed values must NOT double-encrypt
        av.apply_account_fields(
            profile,
            {
                "account_password": "enc:my-password",
                "account_2fa_secret": "enc:JBSWY3DPEHPK3PXP",
            },
            encrypt_fn=fake_encrypt,
        )
        self.assertEqual(calls, [])
        self.assertEqual(profile["account_password"], "enc:my-password")

        # Empty secrets must NOT invoke encrypt_fn or decrypt_fn
        empty_profile: dict = {}
        av.apply_account_fields(
            empty_profile,
            {"account_password": "", "account_2fa_secret": ""},
            encrypt_fn=fake_encrypt,
        )
        self.assertEqual(calls, [])
        self.assertEqual(
            av.read_account_secrets(empty_profile, decrypt_fn=lambda v: 1 / 0),  # type: ignore[arg-type,return-value]
            {"account_password": "", "account_2fa_secret": ""},
        )

        # Decryption returns original values
        decrypted = av.read_account_secrets(profile, decrypt_fn=fake_decrypt)
        self.assertEqual(decrypted["account_password"], "my-password")
        self.assertEqual(decrypted["account_2fa_secret"], "JBSWY3DPEHPK3PXP")

    def test_integration_with_manager_core_protect_unprotect(self) -> None:
        profile: dict = {}
        av.apply_account_fields(
            profile,
            {
                "account_username": "yt_studio",
                "account_password": "SuperSecret!@#",
                "account_2fa_secret": "GEZDGNBVGY3TQOJQ",
                "account_status": "Live",
            },
            encrypt_fn=manager_core.protect_secret,
        )
        self.assertNotEqual(profile["account_password"], "SuperSecret!@#")
        self.assertNotEqual(profile["account_2fa_secret"], "GEZDGNBVGY3TQOJQ")

        # Re-applying the already-DPAPI-protected fields should not double-encrypt
        saved_pw = profile["account_password"]
        saved_2fa = profile["account_2fa_secret"]
        av.apply_account_fields(
            profile,
            {
                "account_password": saved_pw,
                "account_2fa_secret": saved_2fa,
            },
            encrypt_fn=manager_core.protect_secret,
        )
        self.assertEqual(profile["account_password"], saved_pw)
        self.assertEqual(profile["account_2fa_secret"], saved_2fa)

        secrets = av.read_account_secrets(
            profile,
            decrypt_fn=manager_core.unprotect_secret,
        )
        self.assertEqual(secrets["account_password"], "SuperSecret!@#")
        self.assertEqual(secrets["account_2fa_secret"], "GEZDGNBVGY3TQOJQ")

    def test_mask_secret_and_extract_account_summary(self) -> None:
        self.assertEqual(av.mask_secret(""), "")
        self.assertEqual(av.mask_secret("abc"), "***")
        self.assertEqual(av.mask_secret("1234"), "****")
        self.assertEqual(av.mask_secret("secret"), "s****t")
        long_masked = av.mask_secret("JBSWY3DPEHPK3PXP")
        self.assertTrue(long_masked.startswith("JB"))
        self.assertTrue(long_masked.endswith("XP"))
        self.assertIn("*", long_masked)
        self.assertNotIn("Y3DP", long_masked)

        profile = {
            "account_username": "aff_master",
            "account_email": "aff@example.com",
            "account_password": "enc:raw_password_leak_check",
            "account_2fa_secret": "enc:raw_2fa_leak_check",
            "account_recovery_email": "backup@example.com",
            "account_status": "Live",
            "channel_url": "https://www.tiktok.com/@aff_master",
            "last_warmed_at": "2026-11-30T09:30:00",
        }
        summary = av.extract_account_summary(profile)
        self.assertEqual(summary["account_username"], "aff_master")
        self.assertEqual(summary["account_email"], "aff@example.com")
        self.assertEqual(summary["account_recovery_email"], "backup@example.com")
        self.assertEqual(summary["account_status"], "Live")
        self.assertEqual(summary["channel_url"], "https://www.tiktok.com/@aff_master")
        self.assertEqual(summary["last_warmed_at"], "2026-11-30T09:30:00")
        self.assertTrue(summary["has_password"])
        self.assertTrue(summary["has_2fa"])
        self.assertNotIn("account_password", summary)
        self.assertNotIn("account_2fa_secret", summary)
        self.assertNotIn("raw_password_leak_check", repr(summary))
        self.assertNotIn("raw_2fa_leak_check", repr(summary))

        empty_summary = av.extract_account_summary({})
        self.assertFalse(empty_summary["has_password"])
        self.assertFalse(empty_summary["has_2fa"])
        self.assertEqual(empty_summary["account_status"], "")

    def test_otpauth_uri_and_bundle_parsing_and_team_totp_tolerance(self) -> None:
        import team_core

        uri = f"otpauth://totp/Facebook:creator%40demo.com?secret={RFC6238_SHA1_SECRET}&issuer=Facebook&digits=6&period=30"
        parsed = av.parse_otpauth_uri(uri)
        self.assertEqual(parsed["secret"], RFC6238_SHA1_SECRET)
        self.assertEqual(parsed["issuer"], "Facebook")
        self.assertEqual(av.normalize_totp_secret(uri), RFC6238_SHA1_SECRET)

        otp, _ = av.generate_totp(uri, for_time=1234567890)
        self.assertEqual(otp, "005924")

        with self.assertRaises(ValueError):
            av.normalize_totp_secret("otpauth://hotp/Demo?secret=JBSWY3DPEHPK3PXP")
        with self.assertRaises(ValueError):
            av.normalize_totp_secret("otpauth://totp/Demo?issuer=FB")

        bundle = av.parse_account_bundle("1000123456789|MyPass!99|jbsw y3dp-ehpk 3pxp|backup@mail.com")
        self.assertEqual(bundle["account_username"], "1000123456789")
        self.assertEqual(bundle["account_password"], "MyPass!99")
        self.assertEqual(bundle["account_2fa_secret"], "JBSWY3DPEHPK3PXP")
        self.assertEqual(bundle["account_recovery_email"], "backup@mail.com")

        uri_bundle = av.parse_account_bundle(uri)
        self.assertEqual(uri_bundle["account_email"], "creator@demo.com")
        self.assertEqual(uri_bundle["account_2fa_secret"], RFC6238_SHA1_SECRET)

        raw = team_core._decode_totp_secret("jbsw y3dp-ehpk 3pxp")
        self.assertGreater(len(raw), 0)


if __name__ == "__main__":
    unittest.main()
