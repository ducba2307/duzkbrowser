"""Real-device Config Pool, Brand Spoofing, Mobile Presets & Uniqueness Checker."""

from __future__ import annotations

import random
from typing import Any


BRAND_CHOICES: tuple[str, ...] = ("", "Chrome", "Edge", "Opera", "Brave")
DEVICE_MODES: tuple[str, ...] = ("desktop", "mobile_ios", "mobile_android")

DEFAULT_BRAND_VERSIONS: dict[str, str] = {
    "Chrome": "146.0.7680.177",
    "Edge": "146.0.3856.62",
    "Opera": "131.0.5920.41",
    "Brave": "1.90.146",
}

REAL_DEVICE_CONFIGS: list[dict[str, Any]] = [
    # --- Windows Desktop ---
    {
        "id": "win11-rtx3060-1080p",
        "label": "Win 11 • RTX 3060 • 12C / 16GB • 1920x1080",
        "persona": "windows",
        "device_mode": "desktop",
        "fp_brand": "Chrome",
        "fp_brand_version": "146.0.7680.177",
        "fp_platform_version": "15.0.0",
        "fp_gpu_vendor": "Google Inc. (NVIDIA)",
        "fp_gpu_renderer": "ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "fp_hardware_concurrency": "12",
        "fp_device_memory": "16",
        "fp_screen_width": "1920",
        "fp_screen_height": "1080",
    },
    {
        "id": "win11-rtx4060-1440p",
        "label": "Win 11 • RTX 4060 • 16C / 32GB • 2560x1440",
        "persona": "windows",
        "device_mode": "desktop",
        "fp_brand": "Chrome",
        "fp_brand_version": "146.0.7680.177",
        "fp_platform_version": "15.0.0",
        "fp_gpu_vendor": "Google Inc. (NVIDIA)",
        "fp_gpu_renderer": "ANGLE (NVIDIA, NVIDIA GeForce RTX 4060 Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "fp_hardware_concurrency": "16",
        "fp_device_memory": "32",
        "fp_screen_width": "2560",
        "fp_screen_height": "1440",
    },
    {
        "id": "win11-irisxe-1080p-edge",
        "label": "Win 11 (Edge) • Intel Iris Xe • 8C / 16GB • 1920x1080",
        "persona": "windows",
        "device_mode": "desktop",
        "fp_brand": "Edge",
        "fp_brand_version": "146.0.3856.62",
        "fp_platform_version": "15.0.0",
        "fp_gpu_vendor": "Google Inc. (Intel)",
        "fp_gpu_renderer": "ANGLE (Intel, Intel(R) Iris(R) Xe Graphics Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "fp_hardware_concurrency": "8",
        "fp_device_memory": "16",
        "fp_screen_width": "1920",
        "fp_screen_height": "1080",
    },
    {
        "id": "win10-uhd630-1080p",
        "label": "Win 10 • Intel UHD 630 • 8C / 8GB • 1920x1080",
        "persona": "windows",
        "device_mode": "desktop",
        "fp_brand": "Chrome",
        "fp_brand_version": "146.0.7680.177",
        "fp_platform_version": "10.0.0",
        "fp_gpu_vendor": "Google Inc. (Intel)",
        "fp_gpu_renderer": "ANGLE (Intel, Intel(R) UHD Graphics 630 Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "fp_hardware_concurrency": "8",
        "fp_device_memory": "8",
        "fp_screen_width": "1920",
        "fp_screen_height": "1080",
    },
    {
        "id": "win11-rx6600-1080p-brave",
        "label": "Win 11 (Brave) • AMD RX 6600 • 12C / 16GB • 1920x1080",
        "persona": "windows",
        "device_mode": "desktop",
        "fp_brand": "Brave",
        "fp_brand_version": "1.90.146",
        "fp_platform_version": "15.0.0",
        "fp_gpu_vendor": "Google Inc. (AMD)",
        "fp_gpu_renderer": "ANGLE (AMD, AMD Radeon RX 6600 Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "fp_hardware_concurrency": "12",
        "fp_device_memory": "16",
        "fp_screen_width": "1920",
        "fp_screen_height": "1080",
    },
    {
        "id": "win10-gtx1660-1366p-opera",
        "label": "Win 10 (Opera) • GTX 1660 • 6C / 8GB • 1366x768",
        "persona": "windows",
        "device_mode": "desktop",
        "fp_brand": "Opera",
        "fp_brand_version": "131.0.5920.41",
        "fp_platform_version": "10.0.0",
        "fp_gpu_vendor": "Google Inc. (NVIDIA)",
        "fp_gpu_renderer": "ANGLE (NVIDIA, NVIDIA GeForce GTX 1660 SUPER Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "fp_hardware_concurrency": "6",
        "fp_device_memory": "8",
        "fp_screen_width": "1366",
        "fp_screen_height": "768",
    },
    # --- macOS Desktop ---
    {
        "id": "mac-m2-1440",
        "label": "macOS 14 • Apple M2 • 8C / 16GB • 1440x900",
        "persona": "macos",
        "device_mode": "desktop",
        "fp_brand": "Chrome",
        "fp_brand_version": "146.0.7680.177",
        "fp_platform_version": "14.5.0",
        "fp_gpu_vendor": "Google Inc. (Apple)",
        "fp_gpu_renderer": "ANGLE (Apple, ANGLE Metal Renderer: Apple M2, Unspecified Version)",
        "fp_hardware_concurrency": "8",
        "fp_device_memory": "16",
        "fp_screen_width": "1440",
        "fp_screen_height": "900",
    },
    {
        "id": "mac-m3pro-1728",
        "label": "macOS 15 • Apple M3 Pro • 12C / 16GB • 1728x1117",
        "persona": "macos",
        "device_mode": "desktop",
        "fp_brand": "Chrome",
        "fp_brand_version": "146.0.7680.177",
        "fp_platform_version": "15.1.0",
        "fp_gpu_vendor": "Google Inc. (Apple)",
        "fp_gpu_renderer": "ANGLE (Apple, ANGLE Metal Renderer: Apple M3 Pro, Unspecified Version)",
        "fp_hardware_concurrency": "12",
        "fp_device_memory": "16",
        "fp_screen_width": "1728",
        "fp_screen_height": "1117",
    },
    # --- Mobile iOS ---
    {
        "id": "ios-iphone15pro",
        "label": "Mobile iOS • iPhone 15 Pro • 393x852",
        "persona": "macos",
        "device_mode": "mobile_ios",
        "fp_brand": "Chrome",
        "fp_brand_version": "146.0.7680.177",
        "fp_platform_version": "17.5",
        "fp_gpu_vendor": "Apple Inc.",
        "fp_gpu_renderer": "Apple GPU",
        "fp_hardware_concurrency": "6",
        "fp_device_memory": "8",
        "fp_screen_width": "393",
        "fp_screen_height": "852",
        "viewport": {"width": 393, "height": 852},
        "device_scale_factor": 3.0,
        "is_mobile": True,
        "has_touch": True,
        "user_agent": (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) "
            "AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/146.0.7680.177 Mobile/15E148 Safari/604.1"
        ),
    },
    {
        "id": "ios-iphone16promax",
        "label": "Mobile iOS • iPhone 16 Pro Max • 440x956",
        "persona": "macos",
        "device_mode": "mobile_ios",
        "fp_brand": "Chrome",
        "fp_brand_version": "146.0.7680.177",
        "fp_platform_version": "18.1",
        "fp_gpu_vendor": "Apple Inc.",
        "fp_gpu_renderer": "Apple GPU",
        "fp_hardware_concurrency": "6",
        "fp_device_memory": "8",
        "fp_screen_width": "440",
        "fp_screen_height": "956",
        "viewport": {"width": 440, "height": 956},
        "device_scale_factor": 3.0,
        "is_mobile": True,
        "has_touch": True,
        "user_agent": (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) "
            "AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/146.0.7680.177 Mobile/15E148 Safari/604.1"
        ),
    },
    # --- Mobile Android ---
    {
        "id": "android-s24",
        "label": "Mobile Android • Samsung Galaxy S24 • 360x780",
        "persona": "windows",
        "device_mode": "mobile_android",
        "fp_brand": "Chrome",
        "fp_brand_version": "146.0.7680.177",
        "fp_platform_version": "14.0.0",
        "fp_gpu_vendor": "Qualcomm",
        "fp_gpu_renderer": "Adreno (TM) 750",
        "fp_hardware_concurrency": "8",
        "fp_device_memory": "8",
        "fp_screen_width": "360",
        "fp_screen_height": "780",
        "viewport": {"width": 360, "height": 780},
        "device_scale_factor": 3.0,
        "is_mobile": True,
        "has_touch": True,
        "user_agent": (
            "Mozilla/5.0 (Linux; Android 14; SM-S921B) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/146.0.7680.177 Mobile Safari/537.36"
        ),
    },
    {
        "id": "android-pixel8",
        "label": "Mobile Android • Google Pixel 8 • 412x915",
        "persona": "windows",
        "device_mode": "mobile_android",
        "fp_brand": "Chrome",
        "fp_brand_version": "146.0.7680.177",
        "fp_platform_version": "14.0.0",
        "fp_gpu_vendor": "ARM",
        "fp_gpu_renderer": "Mali-G715",
        "fp_hardware_concurrency": "8",
        "fp_device_memory": "8",
        "fp_screen_width": "412",
        "fp_screen_height": "915",
        "viewport": {"width": 412, "height": 915},
        "device_scale_factor": 2.625,
        "is_mobile": True,
        "has_touch": True,
        "user_agent": (
            "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/146.0.7680.177 Mobile Safari/537.36"
        ),
    },
]


def list_device_presets(
    *,
    device_mode: str | None = None,
    persona: str | None = None,
) -> list[dict[str, Any]]:
    """Return real-device preset dicts filtered optionally by device_mode and persona."""
    mode_norm = str(device_mode or "").strip().lower()
    persona_norm = str(persona or "").strip().lower()
    items: list[dict[str, Any]] = []
    for cfg in REAL_DEVICE_CONFIGS:
        if mode_norm and cfg.get("device_mode") != mode_norm:
            continue
        if persona_norm and cfg.get("persona") != persona_norm:
            continue
        items.append(dict(cfg))
    return items


def get_device_preset(preset_id: str) -> dict[str, Any] | None:
    """Return a copy of the preset matching *preset_id*, or None."""
    target = str(preset_id or "").strip()
    if not target:
        return None
    for cfg in REAL_DEVICE_CONFIGS:
        if cfg.get("id") == target:
            return dict(cfg)
    return None


def pick_smart_device_config(
    *,
    persona: str = "windows",
    device_mode: str = "desktop",
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """Select a coherent real-device fingerprint configuration."""
    generator = rng or random
    mode_norm = str(device_mode or "desktop").strip().lower()
    persona_norm = str(persona or "windows").strip().lower()

    if mode_norm in ("mobile_ios", "mobile_android"):
        candidates = list_device_presets(device_mode=mode_norm)
    else:
        candidates = list_device_presets(device_mode="desktop", persona=persona_norm)
        if not candidates:
            candidates = list_device_presets(device_mode="desktop")
    return dict(generator.choice(candidates))


def get_mobile_context_kwargs(profile: dict[str, Any]) -> dict[str, Any]:
    """Return Playwright launch_persistent_context kwargs for mobile_ios/mobile_android profiles."""
    mode = str(profile.get("device_mode") or "desktop").strip().lower()
    if mode not in ("mobile_ios", "mobile_android"):
        return {}
    preset = get_device_preset(str(profile.get("mobile_preset") or ""))
    if not preset or preset.get("device_mode") != mode:
        candidates = list_device_presets(device_mode=mode)
        preset = candidates[0] if candidates else None
    if not preset:
        return {}
    width = int(profile.get("fp_screen_width") or preset["viewport"]["width"])
    height = int(profile.get("fp_screen_height") or preset["viewport"]["height"])
    return {
        "viewport": {"width": width, "height": height},
        "device_scale_factor": float(preset.get("device_scale_factor", 3.0)),
        "is_mobile": True,
        "has_touch": True,
        "user_agent": str(preset.get("user_agent") or ""),
    }


def _to_int(val: Any) -> int | None:
    if val in (None, "", 0, "0"):
        return None
    try:
        num = int(str(val).strip())
        return num if num > 0 else None
    except (TypeError, ValueError):
        return None


def check_profile_uniqueness(
    profile: dict[str, Any],
    all_profiles: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Evaluate fingerprint coherence and uniqueness ('Too Unique' / mismatch risk)."""
    warnings: list[str] = []
    persona = str(profile.get("persona") or "windows").strip().lower()
    device_mode = str(profile.get("device_mode") or "desktop").strip().lower()
    gpu_vendor = str(profile.get("fp_gpu_vendor") or "").lower()
    gpu_renderer = str(profile.get("fp_gpu_renderer") or "").lower()
    brand = str(profile.get("fp_brand") or "").strip()
    cores = _to_int(profile.get("fp_hardware_concurrency"))
    ram = _to_int(profile.get("fp_device_memory"))
    width = _to_int(profile.get("fp_screen_width"))
    height = _to_int(profile.get("fp_screen_height"))

    if device_mode == "desktop":
        if persona == "macos" and any(k in gpu_renderer or k in gpu_vendor for k in ("nvidia", "direct3d", "d3d11", "radeon")):
            warnings.append("Persona macOS nhưng GPU là Direct3D/NVIDIA/AMD Windows (rủi ro Too Unique).")
        if persona == "windows" and ("apple" in gpu_renderer or "apple" in gpu_vendor or "metal" in gpu_renderer):
            warnings.append("Persona Windows nhưng GPU lại là Apple Metal.")

    if cores is not None and ram is not None:
        if cores <= 2 and ram >= 32:
            warnings.append(f"Cấu hình lệch thực tế: {cores} CPU cores nhưng {ram}GB RAM.")
        elif cores >= 16 and ram <= 4:
            warnings.append(f"Cấu hình lệch thực tế: {cores} CPU cores nhưng chỉ {ram}GB RAM.")

    if device_mode in ("mobile_ios", "mobile_android"):
        if width is not None and width >= 1024:
            warnings.append(f"Chế độ Mobile nhưng Screen Width = {width}px quá lớn.")
        if brand in ("Edge", "Opera", "Brave"):
            warnings.append(f"Chế độ Mobile với Brand {brand} ít phổ biến hơn Chrome/Safari.")

    if width is not None and height is not None and device_mode == "desktop":
        if width < 800 or height < 600:
            warnings.append(f"Màn hình Desktop {width}x{height} quá nhỏ, dễ gây bất thường.")

    if persona == "macos" and brand == "Edge":
        # Possible, though uncommon unless intentional
        pass

    # Check exact hardware+screen+brand fingerprint duplication across other profiles
    if all_profiles:
        sig = (
            persona,
            device_mode,
            brand,
            gpu_renderer,
            cores,
            ram,
            width,
            height,
        )
        # Only warn if user explicitly customized hardware (not all-default empty)
        if any((brand, gpu_renderer, cores, ram, width, height)):
            pid = profile.get("id")
            dupes = [
                other
                for other in all_profiles
                if other.get("id") != pid
                and (
                    str(other.get("persona") or "windows").strip().lower(),
                    str(other.get("device_mode") or "desktop").strip().lower(),
                    str(other.get("fp_brand") or "").strip(),
                    str(other.get("fp_gpu_renderer") or "").lower(),
                    _to_int(other.get("fp_hardware_concurrency")),
                    _to_int(other.get("fp_device_memory")),
                    _to_int(other.get("fp_screen_width")),
                    _to_int(other.get("fp_screen_height")),
                )
                == sig
            ]
            if dupes:
                warnings.append(
                    f"Cấu hình phần cứng/màn hình trùng hoàn toàn với {len(dupes)} hồ sơ khác (nên dùng Smart Random)."
                )

    score = max(0, 100 - len(warnings) * 25)
    return {
        "status": "warning" if warnings else "ok",
        "score": score,
        "warnings": warnings,
    }
