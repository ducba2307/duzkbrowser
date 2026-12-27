"""Real-device Config Pool, Procedural Matrix Synthesizer, Brand Spoofing & Uniqueness Checker."""

from __future__ import annotations

import random
from typing import Any


BRAND_CHOICES: tuple[str, ...] = ("", "Chrome", "Edge", "Opera", "Brave")
DEVICE_MODES: tuple[str, ...] = ("desktop", "mobile_ios", "mobile_android")
COLOR_SCHEME_CHOICES: tuple[str, ...] = ("auto", "light", "dark")
WEBRTC_POLICY_CHOICES: tuple[str, ...] = (
    "default",
    "default_public_interface_only",
    "disable_non_proxied_udp",
)
DPR_CHOICES: tuple[str, ...] = ("", "1", "1.25", "1.5", "1.75", "2", "2.5", "3")
HUMANIZE_MODES: tuple[str, ...] = ("default", "careful")

DEFAULT_BRAND_VERSIONS: dict[str, str] = {
    "Chrome": "146.0.7680.177",
    "Edge": "146.0.3856.62",
    "Opera": "131.0.5920.41",
    "Brave": "1.90.146",
}

STORAGE_QUOTA_CHOICES: tuple[int, ...] = (
    8_192,
    12_288,
    16_384,
    20_480,
    24_576,
    32_768,
    40_960,
    49_152,
    65_536,
    81_920,
    98_304,
    131_072,
    163_840,
    196_608,
    262_144,
    327_680,
)

REAL_DEVICE_CONFIGS: list[dict[str, Any]] = [
    # --- Windows 10 / 11 Desktop (20 Presets) ---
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
        "fp_dpr": "1",
        "fp_taskbar_height": "48",
        "fp_storage_quota": "131072",
        "fp_color_scheme": "auto",
        "fp_webrtc_policy": "default_public_interface_only",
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
        "fp_dpr": "1.25",
        "fp_taskbar_height": "48",
        "fp_storage_quota": "196608",
        "fp_color_scheme": "dark",
        "fp_webrtc_policy": "default_public_interface_only",
    },
    {
        "id": "win11-rtx4070-4k",
        "label": "Win 11 • RTX 4070 Ti • 20C / 32GB • 3840x2160",
        "persona": "windows",
        "device_mode": "desktop",
        "fp_brand": "Chrome",
        "fp_brand_version": "146.0.7680.177",
        "fp_platform_version": "15.0.0",
        "fp_gpu_vendor": "Google Inc. (NVIDIA)",
        "fp_gpu_renderer": "ANGLE (NVIDIA, NVIDIA GeForce RTX 4070 Ti Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "fp_hardware_concurrency": "20",
        "fp_device_memory": "32",
        "fp_screen_width": "3840",
        "fp_screen_height": "2160",
        "fp_dpr": "2",
        "fp_taskbar_height": "52",
        "fp_storage_quota": "262144",
        "fp_color_scheme": "dark",
        "fp_webrtc_policy": "default_public_interface_only",
    },
    {
        "id": "win11-rtx3070-1080p-edge",
        "label": "Win 11 (Edge) • RTX 3070 • 16C / 16GB • 1920x1080",
        "persona": "windows",
        "device_mode": "desktop",
        "fp_brand": "Edge",
        "fp_brand_version": "146.0.3856.62",
        "fp_platform_version": "15.0.0",
        "fp_gpu_vendor": "Google Inc. (NVIDIA)",
        "fp_gpu_renderer": "ANGLE (NVIDIA, NVIDIA GeForce RTX 3070 Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "fp_hardware_concurrency": "16",
        "fp_device_memory": "16",
        "fp_screen_width": "1920",
        "fp_screen_height": "1080",
        "fp_dpr": "1",
        "fp_taskbar_height": "48",
        "fp_storage_quota": "163840",
        "fp_color_scheme": "light",
        "fp_webrtc_policy": "default_public_interface_only",
    },
    {
        "id": "win11-rtx3050-laptop",
        "label": "Win 11 Laptop • RTX 3050 • 12C / 16GB • 1920x1080 (1.25x)",
        "persona": "windows",
        "device_mode": "desktop",
        "fp_brand": "Chrome",
        "fp_brand_version": "146.0.7680.177",
        "fp_platform_version": "14.0.0",
        "fp_gpu_vendor": "Google Inc. (NVIDIA)",
        "fp_gpu_renderer": "ANGLE (NVIDIA, NVIDIA GeForce RTX 3050 Laptop GPU Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "fp_hardware_concurrency": "12",
        "fp_device_memory": "16",
        "fp_screen_width": "1920",
        "fp_screen_height": "1080",
        "fp_dpr": "1.25",
        "fp_taskbar_height": "44",
        "fp_storage_quota": "98304",
        "fp_color_scheme": "auto",
        "fp_webrtc_policy": "default_public_interface_only",
    },
    {
        "id": "win11-rtx4060-laptop-1600p",
        "label": "Win 11 Creator • RTX 4060 Laptop • 16C / 32GB • 2560x1600",
        "persona": "windows",
        "device_mode": "desktop",
        "fp_brand": "Chrome",
        "fp_brand_version": "146.0.7680.177",
        "fp_platform_version": "15.0.0",
        "fp_gpu_vendor": "Google Inc. (NVIDIA)",
        "fp_gpu_renderer": "ANGLE (NVIDIA, NVIDIA GeForce RTX 4060 Laptop GPU Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "fp_hardware_concurrency": "16",
        "fp_device_memory": "32",
        "fp_screen_width": "2560",
        "fp_screen_height": "1600",
        "fp_dpr": "1.5",
        "fp_taskbar_height": "48",
        "fp_storage_quota": "196608",
        "fp_color_scheme": "dark",
        "fp_webrtc_policy": "disable_non_proxied_udp",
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
        "fp_dpr": "1.25",
        "fp_taskbar_height": "48",
        "fp_storage_quota": "81920",
        "fp_color_scheme": "light",
        "fp_webrtc_policy": "default_public_interface_only",
    },
    {
        "id": "win11-irisxe-surface-1504p",
        "label": "Win 11 Surface • Intel Iris Xe • 12C / 16GB • 2256x1504",
        "persona": "windows",
        "device_mode": "desktop",
        "fp_brand": "Edge",
        "fp_brand_version": "146.0.3856.62",
        "fp_platform_version": "15.0.0",
        "fp_gpu_vendor": "Google Inc. (Intel)",
        "fp_gpu_renderer": "ANGLE (Intel, Intel(R) Iris(R) Xe Graphics Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "fp_hardware_concurrency": "12",
        "fp_device_memory": "16",
        "fp_screen_width": "2256",
        "fp_screen_height": "1504",
        "fp_dpr": "1.5",
        "fp_taskbar_height": "48",
        "fp_storage_quota": "98304",
        "fp_color_scheme": "auto",
        "fp_webrtc_policy": "default_public_interface_only",
    },
    {
        "id": "win11-uhd770-1080p",
        "label": "Win 11 Office • Intel UHD 770 • 16C / 16GB • 1920x1080",
        "persona": "windows",
        "device_mode": "desktop",
        "fp_brand": "Chrome",
        "fp_brand_version": "146.0.7680.177",
        "fp_platform_version": "15.0.0",
        "fp_gpu_vendor": "Google Inc. (Intel)",
        "fp_gpu_renderer": "ANGLE (Intel, Intel(R) UHD Graphics 770 Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "fp_hardware_concurrency": "16",
        "fp_device_memory": "16",
        "fp_screen_width": "1920",
        "fp_screen_height": "1080",
        "fp_dpr": "1",
        "fp_taskbar_height": "48",
        "fp_storage_quota": "65536",
        "fp_color_scheme": "light",
        "fp_webrtc_policy": "default",
    },
    {
        "id": "win11-arca750-1440p-brave",
        "label": "Win 11 (Brave) • Intel Arc A750 • 16C / 32GB • 2560x1440",
        "persona": "windows",
        "device_mode": "desktop",
        "fp_brand": "Brave",
        "fp_brand_version": "1.90.146",
        "fp_platform_version": "15.0.0",
        "fp_gpu_vendor": "Google Inc. (Intel)",
        "fp_gpu_renderer": "ANGLE (Intel, Intel(R) Arc(TM) A750 Graphics Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "fp_hardware_concurrency": "16",
        "fp_device_memory": "32",
        "fp_screen_width": "2560",
        "fp_screen_height": "1440",
        "fp_dpr": "1",
        "fp_taskbar_height": "48",
        "fp_storage_quota": "163840",
        "fp_color_scheme": "dark",
        "fp_webrtc_policy": "disable_non_proxied_udp",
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
        "fp_dpr": "1",
        "fp_taskbar_height": "40",
        "fp_storage_quota": "49152",
        "fp_color_scheme": "light",
        "fp_webrtc_policy": "default_public_interface_only",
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
        "fp_dpr": "1",
        "fp_taskbar_height": "48",
        "fp_storage_quota": "131072",
        "fp_color_scheme": "dark",
        "fp_webrtc_policy": "disable_non_proxied_udp",
    },
    {
        "id": "win11-rx7600-1440p",
        "label": "Win 11 • AMD RX 7600 • 16C / 32GB • 2560x1440",
        "persona": "windows",
        "device_mode": "desktop",
        "fp_brand": "Chrome",
        "fp_brand_version": "146.0.7680.177",
        "fp_platform_version": "15.0.0",
        "fp_gpu_vendor": "Google Inc. (AMD)",
        "fp_gpu_renderer": "ANGLE (AMD, AMD Radeon RX 7600 Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "fp_hardware_concurrency": "16",
        "fp_device_memory": "32",
        "fp_screen_width": "2560",
        "fp_screen_height": "1440",
        "fp_dpr": "1",
        "fp_taskbar_height": "48",
        "fp_storage_quota": "196608",
        "fp_color_scheme": "auto",
        "fp_webrtc_policy": "default_public_interface_only",
    },
    {
        "id": "win11-rx7800xt-ultrawide",
        "label": "Win 11 • AMD RX 7800 XT • 16C / 32GB • 3440x1440",
        "persona": "windows",
        "device_mode": "desktop",
        "fp_brand": "Chrome",
        "fp_brand_version": "146.0.7680.177",
        "fp_platform_version": "15.0.0",
        "fp_gpu_vendor": "Google Inc. (AMD)",
        "fp_gpu_renderer": "ANGLE (AMD, AMD Radeon RX 7800 XT Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "fp_hardware_concurrency": "16",
        "fp_device_memory": "32",
        "fp_screen_width": "3440",
        "fp_screen_height": "1440",
        "fp_dpr": "1",
        "fp_taskbar_height": "48",
        "fp_storage_quota": "327680",
        "fp_color_scheme": "dark",
        "fp_webrtc_policy": "default_public_interface_only",
    },
    {
        "id": "win11-radeon780m-1200p",
        "label": "Win 11 Laptop • Radeon 780M • 16C / 16GB • 1920x1200",
        "persona": "windows",
        "device_mode": "desktop",
        "fp_brand": "Chrome",
        "fp_brand_version": "146.0.7680.177",
        "fp_platform_version": "15.0.0",
        "fp_gpu_vendor": "Google Inc. (AMD)",
        "fp_gpu_renderer": "ANGLE (AMD, AMD Radeon 780M Graphics Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "fp_hardware_concurrency": "16",
        "fp_device_memory": "16",
        "fp_screen_width": "1920",
        "fp_screen_height": "1200",
        "fp_dpr": "1.25",
        "fp_taskbar_height": "48",
        "fp_storage_quota": "98304",
        "fp_color_scheme": "auto",
        "fp_webrtc_policy": "default_public_interface_only",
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
        "fp_dpr": "1",
        "fp_taskbar_height": "40",
        "fp_storage_quota": "32768",
        "fp_color_scheme": "light",
        "fp_webrtc_policy": "default_public_interface_only",
    },
    {
        "id": "win10-gtx1650-1080p",
        "label": "Win 10 • GTX 1650 • 8C / 16GB • 1920x1080",
        "persona": "windows",
        "device_mode": "desktop",
        "fp_brand": "Chrome",
        "fp_brand_version": "146.0.7680.177",
        "fp_platform_version": "10.0.0",
        "fp_gpu_vendor": "Google Inc. (NVIDIA)",
        "fp_gpu_renderer": "ANGLE (NVIDIA, NVIDIA GeForce GTX 1650 Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "fp_hardware_concurrency": "8",
        "fp_device_memory": "16",
        "fp_screen_width": "1920",
        "fp_screen_height": "1080",
        "fp_dpr": "1",
        "fp_taskbar_height": "40",
        "fp_storage_quota": "65536",
        "fp_color_scheme": "dark",
        "fp_webrtc_policy": "default_public_interface_only",
    },
    {
        "id": "win10-rtx2060-900p",
        "label": "Win 10 • RTX 2060 • 12C / 16GB • 1600x900",
        "persona": "windows",
        "device_mode": "desktop",
        "fp_brand": "Chrome",
        "fp_brand_version": "146.0.7680.177",
        "fp_platform_version": "10.0.0",
        "fp_gpu_vendor": "Google Inc. (NVIDIA)",
        "fp_gpu_renderer": "ANGLE (NVIDIA, NVIDIA GeForce RTX 2060 Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "fp_hardware_concurrency": "12",
        "fp_device_memory": "16",
        "fp_screen_width": "1600",
        "fp_screen_height": "900",
        "fp_dpr": "1",
        "fp_taskbar_height": "36",
        "fp_storage_quota": "81920",
        "fp_color_scheme": "auto",
        "fp_webrtc_policy": "default",
    },
    {
        "id": "win10-rx580-1080p-edge",
        "label": "Win 10 (Edge) • AMD RX 580 • 8C / 16GB • 1920x1080",
        "persona": "windows",
        "device_mode": "desktop",
        "fp_brand": "Edge",
        "fp_brand_version": "146.0.3856.62",
        "fp_platform_version": "10.0.0",
        "fp_gpu_vendor": "Google Inc. (AMD)",
        "fp_gpu_renderer": "ANGLE (AMD, Radeon RX 580 Series Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "fp_hardware_concurrency": "8",
        "fp_device_memory": "16",
        "fp_screen_width": "1920",
        "fp_screen_height": "1080",
        "fp_dpr": "1",
        "fp_taskbar_height": "40",
        "fp_storage_quota": "40960",
        "fp_color_scheme": "light",
        "fp_webrtc_policy": "default_public_interface_only",
    },
    {
        "id": "win10-mx450-laptop-1080p",
        "label": "Win 10 Laptop • GeForce MX450 • 8C / 8GB • 1920x1080",
        "persona": "windows",
        "device_mode": "desktop",
        "fp_brand": "Chrome",
        "fp_brand_version": "146.0.7680.177",
        "fp_platform_version": "10.0.0",
        "fp_gpu_vendor": "Google Inc. (NVIDIA)",
        "fp_gpu_renderer": "ANGLE (NVIDIA, NVIDIA GeForce MX450 Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "fp_hardware_concurrency": "8",
        "fp_device_memory": "8",
        "fp_screen_width": "1920",
        "fp_screen_height": "1080",
        "fp_dpr": "1.25",
        "fp_taskbar_height": "40",
        "fp_storage_quota": "32768",
        "fp_color_scheme": "auto",
        "fp_webrtc_policy": "default_public_interface_only",
    },
    # --- macOS Desktop (6 Presets) ---
    {
        "id": "mac-m1-1440",
        "label": "macOS 14 • Apple M1 • 8C / 8GB • 1440x900",
        "persona": "macos",
        "device_mode": "desktop",
        "fp_brand": "Chrome",
        "fp_brand_version": "146.0.7680.177",
        "fp_platform_version": "14.6.1",
        "fp_gpu_vendor": "Google Inc. (Apple)",
        "fp_gpu_renderer": "ANGLE (Apple, ANGLE Metal Renderer: Apple M1, Unspecified Version)",
        "fp_hardware_concurrency": "8",
        "fp_device_memory": "8",
        "fp_screen_width": "1440",
        "fp_screen_height": "900",
        "fp_dpr": "2",
        "fp_storage_quota": "49152",
        "fp_color_scheme": "auto",
        "fp_webrtc_policy": "default_public_interface_only",
    },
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
        "fp_dpr": "2",
        "fp_storage_quota": "81920",
        "fp_color_scheme": "light",
        "fp_webrtc_policy": "default_public_interface_only",
    },
    {
        "id": "mac-m2pro-1512",
        "label": "macOS 15 • Apple M2 Pro • 10C / 16GB • 1512x982",
        "persona": "macos",
        "device_mode": "desktop",
        "fp_brand": "Chrome",
        "fp_brand_version": "146.0.7680.177",
        "fp_platform_version": "15.2.0",
        "fp_gpu_vendor": "Google Inc. (Apple)",
        "fp_gpu_renderer": "ANGLE (Apple, ANGLE Metal Renderer: Apple M2 Pro, Unspecified Version)",
        "fp_hardware_concurrency": "10",
        "fp_device_memory": "16",
        "fp_screen_width": "1512",
        "fp_screen_height": "982",
        "fp_dpr": "2",
        "fp_storage_quota": "131072",
        "fp_color_scheme": "dark",
        "fp_webrtc_policy": "default_public_interface_only",
    },
    {
        "id": "mac-m3-1680-brave",
        "label": "macOS 15 (Brave) • Apple M3 • 8C / 16GB • 1680x1050",
        "persona": "macos",
        "device_mode": "desktop",
        "fp_brand": "Brave",
        "fp_brand_version": "1.90.146",
        "fp_platform_version": "15.1.0",
        "fp_gpu_vendor": "Google Inc. (Apple)",
        "fp_gpu_renderer": "ANGLE (Apple, ANGLE Metal Renderer: Apple M3, Unspecified Version)",
        "fp_hardware_concurrency": "8",
        "fp_device_memory": "16",
        "fp_screen_width": "1680",
        "fp_screen_height": "1050",
        "fp_dpr": "2",
        "fp_storage_quota": "98304",
        "fp_color_scheme": "dark",
        "fp_webrtc_policy": "disable_non_proxied_udp",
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
        "fp_dpr": "2",
        "fp_storage_quota": "163840",
        "fp_color_scheme": "auto",
        "fp_webrtc_policy": "default_public_interface_only",
    },
    {
        "id": "mac-m4pro-1800",
        "label": "macOS 15 • Apple M4 Pro • 14C / 24GB • 1800x1169",
        "persona": "macos",
        "device_mode": "desktop",
        "fp_brand": "Chrome",
        "fp_brand_version": "146.0.7680.177",
        "fp_platform_version": "15.3.1",
        "fp_gpu_vendor": "Google Inc. (Apple)",
        "fp_gpu_renderer": "ANGLE (Apple, ANGLE Metal Renderer: Apple M4 Pro, Unspecified Version)",
        "fp_hardware_concurrency": "14",
        "fp_device_memory": "24",
        "fp_screen_width": "1800",
        "fp_screen_height": "1169",
        "fp_dpr": "2",
        "fp_storage_quota": "262144",
        "fp_color_scheme": "dark",
        "fp_webrtc_policy": "default_public_interface_only",
    },
    # --- Linux Desktop (4 Presets) ---
    {
        "id": "linux-mesa-rtx3060-1080p",
        "label": "Linux • RTX 3060 (OpenGL) • 12C / 16GB • 1920x1080",
        "persona": "linux",
        "device_mode": "desktop",
        "fp_brand": "Chrome",
        "fp_brand_version": "146.0.7680.177",
        "fp_platform_version": "6.8.0",
        "fp_gpu_vendor": "Google Inc. (NVIDIA Corporation)",
        "fp_gpu_renderer": "ANGLE (NVIDIA Corporation, NVIDIA GeForce RTX 3060/PCIe/SSE2, OpenGL 4.5.0)",
        "fp_hardware_concurrency": "12",
        "fp_device_memory": "16",
        "fp_screen_width": "1920",
        "fp_screen_height": "1080",
        "fp_dpr": "1",
        "fp_storage_quota": "98304",
        "fp_color_scheme": "dark",
        "fp_webrtc_policy": "disable_non_proxied_udp",
    },
    {
        "id": "linux-mesa-irisxe-1080p",
        "label": "Linux • Mesa Intel Xe (ThinkPad) • 8C / 16GB • 1920x1080",
        "persona": "linux",
        "device_mode": "desktop",
        "fp_brand": "Chrome",
        "fp_brand_version": "146.0.7680.177",
        "fp_platform_version": "6.11.0",
        "fp_gpu_vendor": "Google Inc. (Intel)",
        "fp_gpu_renderer": "ANGLE (Intel, Mesa Intel(R) Xe Graphics (TGL GT2), OpenGL 4.6)",
        "fp_hardware_concurrency": "8",
        "fp_device_memory": "16",
        "fp_screen_width": "1920",
        "fp_screen_height": "1080",
        "fp_dpr": "1",
        "fp_storage_quota": "65536",
        "fp_color_scheme": "dark",
        "fp_webrtc_policy": "default_public_interface_only",
    },
    {
        "id": "linux-amd-rx6700-1440p-brave",
        "label": "Linux (Brave) • AMD Radeon RX 6700 XT • 16C / 32GB • 2560x1440",
        "persona": "linux",
        "device_mode": "desktop",
        "fp_brand": "Brave",
        "fp_brand_version": "1.90.146",
        "fp_platform_version": "6.8.0",
        "fp_gpu_vendor": "Google Inc. (AMD)",
        "fp_gpu_renderer": "ANGLE (AMD, AMD Radeon RX 6700 XT (radeonsi navi22 LLVM 18.1), OpenGL 4.6)",
        "fp_hardware_concurrency": "16",
        "fp_device_memory": "32",
        "fp_screen_width": "2560",
        "fp_screen_height": "1440",
        "fp_dpr": "1",
        "fp_storage_quota": "196608",
        "fp_color_scheme": "dark",
        "fp_webrtc_policy": "disable_non_proxied_udp",
    },
    {
        "id": "linux-uhd630-1600p",
        "label": "Linux • Mesa Intel UHD 630 • 8C / 8GB • 1600x900",
        "persona": "linux",
        "device_mode": "desktop",
        "fp_brand": "Chrome",
        "fp_brand_version": "146.0.7680.177",
        "fp_platform_version": "6.6.0",
        "fp_gpu_vendor": "Google Inc. (Intel)",
        "fp_gpu_renderer": "ANGLE (Intel, Mesa Intel(R) UHD Graphics 630 (CFL GT2), OpenGL 4.6)",
        "fp_hardware_concurrency": "8",
        "fp_device_memory": "8",
        "fp_screen_width": "1600",
        "fp_screen_height": "900",
        "fp_dpr": "1",
        "fp_storage_quota": "40960",
        "fp_color_scheme": "light",
        "fp_webrtc_policy": "default_public_interface_only",
    },
    # --- Mobile iOS (4 Presets) ---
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
        "fp_dpr": "3",
        "fp_storage_quota": "32768",
        "fp_color_scheme": "auto",
        "fp_webrtc_policy": "default_public_interface_only",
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
        "fp_dpr": "3",
        "fp_storage_quota": "65536",
        "fp_color_scheme": "dark",
        "fp_webrtc_policy": "default_public_interface_only",
        "viewport": {"width": 440, "height": 956},
        "device_scale_factor": 3.0,
        "is_mobile": True,
        "has_touch": True,
        "user_agent": (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) "
            "AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/146.0.7680.177 Mobile/15E148 Safari/604.1"
        ),
    },
    {
        "id": "ios-iphone14-390x844",
        "label": "Mobile iOS • iPhone 14 • 390x844",
        "persona": "macos",
        "device_mode": "mobile_ios",
        "fp_brand": "Chrome",
        "fp_brand_version": "146.0.7680.177",
        "fp_platform_version": "17.4",
        "fp_gpu_vendor": "Apple Inc.",
        "fp_gpu_renderer": "Apple GPU",
        "fp_hardware_concurrency": "6",
        "fp_device_memory": "6",
        "fp_screen_width": "390",
        "fp_screen_height": "844",
        "fp_dpr": "3",
        "fp_storage_quota": "24576",
        "fp_color_scheme": "light",
        "fp_webrtc_policy": "default_public_interface_only",
        "viewport": {"width": 390, "height": 844},
        "device_scale_factor": 3.0,
        "is_mobile": True,
        "has_touch": True,
        "user_agent": (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) "
            "AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/146.0.7680.177 Mobile/15E148 Safari/604.1"
        ),
    },
    {
        "id": "ios-iphone15plus-430x932",
        "label": "Mobile iOS • iPhone 15 Plus • 430x932",
        "persona": "macos",
        "device_mode": "mobile_ios",
        "fp_brand": "Chrome",
        "fp_brand_version": "146.0.7680.177",
        "fp_platform_version": "17.6",
        "fp_gpu_vendor": "Apple Inc.",
        "fp_gpu_renderer": "Apple GPU",
        "fp_hardware_concurrency": "6",
        "fp_device_memory": "6",
        "fp_screen_width": "430",
        "fp_screen_height": "932",
        "fp_dpr": "3",
        "fp_storage_quota": "49152",
        "fp_color_scheme": "auto",
        "fp_webrtc_policy": "default_public_interface_only",
        "viewport": {"width": 430, "height": 932},
        "device_scale_factor": 3.0,
        "is_mobile": True,
        "has_touch": True,
        "user_agent": (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 17_6 like Mac OS X) "
            "AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/146.0.7680.177 Mobile/15E148 Safari/604.1"
        ),
    },
    # --- Mobile Android (4 Presets) ---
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
        "fp_dpr": "3",
        "fp_storage_quota": "49152",
        "fp_color_scheme": "auto",
        "fp_webrtc_policy": "default_public_interface_only",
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
        "fp_dpr": "2.625",
        "fp_storage_quota": "32768",
        "fp_color_scheme": "dark",
        "fp_webrtc_policy": "default_public_interface_only",
        "viewport": {"width": 412, "height": 915},
        "device_scale_factor": 2.625,
        "is_mobile": True,
        "has_touch": True,
        "user_agent": (
            "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/146.0.7680.177 Mobile Safari/537.36"
        ),
    },
    {
        "id": "android-s23ultra",
        "label": "Mobile Android • Galaxy S23 Ultra • 384x854",
        "persona": "windows",
        "device_mode": "mobile_android",
        "fp_brand": "Chrome",
        "fp_brand_version": "146.0.7680.177",
        "fp_platform_version": "14.0.0",
        "fp_gpu_vendor": "Qualcomm",
        "fp_gpu_renderer": "Adreno (TM) 740",
        "fp_hardware_concurrency": "8",
        "fp_device_memory": "12",
        "fp_screen_width": "384",
        "fp_screen_height": "854",
        "fp_dpr": "3",
        "fp_storage_quota": "81920",
        "fp_color_scheme": "dark",
        "fp_webrtc_policy": "default_public_interface_only",
        "viewport": {"width": 384, "height": 854},
        "device_scale_factor": 3.0,
        "is_mobile": True,
        "has_touch": True,
        "user_agent": (
            "Mozilla/5.0 (Linux; Android 14; SM-S918B) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/146.0.7680.177 Mobile Safari/537.36"
        ),
    },
    {
        "id": "android-pixel9pro",
        "label": "Mobile Android • Google Pixel 9 Pro • 412x915",
        "persona": "windows",
        "device_mode": "mobile_android",
        "fp_brand": "Chrome",
        "fp_brand_version": "146.0.7680.177",
        "fp_platform_version": "15.0.0",
        "fp_gpu_vendor": "ARM",
        "fp_gpu_renderer": "Mali-G715-Immortalis MC7",
        "fp_hardware_concurrency": "8",
        "fp_device_memory": "16",
        "fp_screen_width": "412",
        "fp_screen_height": "915",
        "fp_dpr": "2.625",
        "fp_storage_quota": "65536",
        "fp_color_scheme": "auto",
        "fp_webrtc_policy": "default_public_interface_only",
        "viewport": {"width": 412, "height": 915},
        "device_scale_factor": 2.625,
        "is_mobile": True,
        "has_touch": True,
        "user_agent": (
            "Mozilla/5.0 (Linux; Android 15; Pixel 9 Pro) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/146.0.7680.177 Mobile Safari/537.36"
        ),
    },
]

_ACCEPT_LANG_POOLS: dict[str, tuple[str, ...]] = {
    "vi": (
        "vi-VN,vi,en-US,en",
        "vi-VN,vi,en",
        "vi,en-US,en",
        "vi-VN,vi",
        "vi-VN,vi,en-GB,en",
        "en-US,en,vi-VN,vi",
        "vi,en,en-US",
        "vi-VN,vi,fr-FR,en-US,en",
    ),
    "en": (
        "en-US,en",
        "en-US,en,en-GB",
        "en-GB,en,en-US",
        "en-US,en,es",
    ),
}

_VN_CITY_COORDS: tuple[tuple[float, float], ...] = (
    (21.0285, 105.8542),  # Ha Noi
    (10.8231, 106.6297),  # Ho Chi Minh
    (16.0544, 108.2022),  # Da Nang
    (20.8449, 106.6881),  # Hai Phong
    (10.0452, 105.7469),  # Can Tho
    (10.9574, 106.8427),  # Bien Hoa
    (12.2388, 109.1967),  # Nha Trang
    (16.4637, 107.5909),  # Hue
    (10.9804, 106.6519),  # Binh Duong
    (21.1861, 106.0763),  # Bac Ninh
    (10.3460, 107.0843),  # Vung Tau
    (18.6796, 105.6813),  # Vinh
)

# Coherent hardware matrix pools for collision-free procedural synthesis across 100+ profiles
_SYNTH_DESKTOP_POOLS: dict[str, dict[str, Any]] = {
    "windows": {
        "brands": ("Chrome", "Chrome", "Edge"),
        "platform_versions": ("19.0.0", "15.0.0", "14.0.0", "13.0.0", "10.0.0"),
        "gpus": (
            ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce GTX 1060 6GB Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce GTX 1650 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce GTX 1660 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce GTX 1660 SUPER Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce GTX 1660 Ti Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 2060 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 2060 SUPER Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 2070 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 2070 SUPER Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 2080 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 3050 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 3050 Laptop GPU Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 Laptop GPU Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 Ti Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 3070 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 3070 Ti Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 3080 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 4050 Laptop GPU Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 4060 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 4060 Laptop GPU Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 4060 Ti Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 4070 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 4070 SUPER Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 4070 Ti SUPER Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce RTX 4080 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) UHD Graphics 620 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) UHD Graphics 630 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) UHD Graphics 730 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) UHD Graphics 750 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) UHD Graphics 770 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) Iris(R) Xe Graphics Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) Arc(TM) A580 Graphics Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) Arc(TM) A750 Graphics Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) Arc(TM) A770 Graphics Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) Arc(TM) Graphics Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (AMD)", "ANGLE (AMD, AMD Radeon(TM) RX 580 Series Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (AMD)", "ANGLE (AMD, AMD Radeon RX 5700 XT Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (AMD)", "ANGLE (AMD, AMD Radeon RX 6600 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (AMD)", "ANGLE (AMD, AMD Radeon RX 6600 XT Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (AMD)", "ANGLE (AMD, AMD Radeon RX 6650 XT Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (AMD)", "ANGLE (AMD, AMD Radeon RX 6700 XT Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (AMD)", "ANGLE (AMD, AMD Radeon RX 6800 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (AMD)", "ANGLE (AMD, AMD Radeon RX 7600 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (AMD)", "ANGLE (AMD, AMD Radeon RX 7700 XT Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (AMD)", "ANGLE (AMD, AMD Radeon RX 7800 XT Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (AMD)", "ANGLE (AMD, AMD Radeon 680M Graphics Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (AMD)", "ANGLE (AMD, AMD Radeon 780M Graphics Direct3D11 vs_5_0 ps_5_0, D3D11)"),
            ("Google Inc. (AMD)", "ANGLE (AMD, AMD Radeon(TM) Graphics Direct3D11 vs_5_0 ps_5_0, D3D11)"),
        ),
        "compute": (
            ("4", "8"), ("6", "8"), ("6", "16"), ("8", "8"), ("8", "16"),
            ("10", "16"), ("12", "16"), ("12", "32"), ("14", "16"), ("14", "32"),
            ("16", "16"), ("16", "32"), ("20", "32"), ("24", "32"),
        ),
        "displays": (
            ("1366", "768", "1"),
            ("1440", "900", "1"),
            ("1536", "864", "1"),
            ("1600", "900", "1"),
            ("1680", "1050", "1"),
            ("1920", "1080", "1"),
            ("1920", "1080", "1.25"),
            ("1920", "1200", "1"),
            ("2048", "1152", "1"),
            ("2256", "1504", "1.5"),
            ("2560", "1080", "1"),
            ("2560", "1440", "1"),
            ("2560", "1440", "1.25"),
            ("2560", "1600", "1"),
            ("2880", "1800", "1.5"),
            ("3440", "1440", "1"),
            ("3840", "2160", "1.5"),
        ),
        "taskbars_win11": ("44", "48", "52"),
        "taskbars_win10": ("36", "40", "44"),
    },
    "macos": {
        "brands": ("Chrome", "Brave", "Edge", "Opera"),
        "platform_versions": ("14.5.0", "14.6.1", "15.1.0", "15.2.0", "15.3.1"),
        "gpus": (
            ("Google Inc. (Apple)", "ANGLE (Apple, ANGLE Metal Renderer: Apple M1, Unspecified Version)"),
            ("Google Inc. (Apple)", "ANGLE (Apple, ANGLE Metal Renderer: Apple M1 Pro, Unspecified Version)"),
            ("Google Inc. (Apple)", "ANGLE (Apple, ANGLE Metal Renderer: Apple M2, Unspecified Version)"),
            ("Google Inc. (Apple)", "ANGLE (Apple, ANGLE Metal Renderer: Apple M2 Pro, Unspecified Version)"),
            ("Google Inc. (Apple)", "ANGLE (Apple, ANGLE Metal Renderer: Apple M3, Unspecified Version)"),
            ("Google Inc. (Apple)", "ANGLE (Apple, ANGLE Metal Renderer: Apple M3 Pro, Unspecified Version)"),
            ("Google Inc. (Apple)", "ANGLE (Apple, ANGLE Metal Renderer: Apple M4, Unspecified Version)"),
            ("Google Inc. (Apple)", "ANGLE (Apple, ANGLE Metal Renderer: Apple M4 Pro, Unspecified Version)"),
        ),
        "compute": (("8", "8"), ("8", "16"), ("10", "16"), ("12", "16"), ("12", "32"), ("14", "24"), ("16", "32")),
        "displays": (
            ("1440", "900", "2"),
            ("1470", "956", "2"),
            ("1512", "982", "2"),
            ("1680", "1050", "2"),
            ("1728", "1117", "2"),
            ("1800", "1169", "2"),
            ("1920", "1080", "1"),
            ("2560", "1440", "2"),
        ),
    },
    "linux": {
        "brands": ("Chrome", "Brave", "Opera"),
        "platform_versions": ("6.1.0", "6.6.0", "6.8.0", "6.11.0", "6.12.0"),
        "gpus": (
            ("Google Inc. (NVIDIA Corporation)", "ANGLE (NVIDIA Corporation, NVIDIA GeForce RTX 3060/PCIe/SSE2, OpenGL 4.5.0)"),
            ("Google Inc. (NVIDIA Corporation)", "ANGLE (NVIDIA Corporation, NVIDIA GeForce RTX 4060/PCIe/SSE2, OpenGL 4.6.0)"),
            ("Google Inc. (Intel)", "ANGLE (Intel, Mesa Intel(R) Xe Graphics (TGL GT2), OpenGL 4.6)"),
            ("Google Inc. (Intel)", "ANGLE (Intel, Mesa Intel(R) UHD Graphics 630 (CFL GT2), OpenGL 4.6)"),
            ("Google Inc. (AMD)", "ANGLE (AMD, AMD Radeon RX 6700 XT (radeonsi navi22 LLVM 18.1), OpenGL 4.6)"),
            ("Google Inc. (AMD)", "ANGLE (AMD, AMD Radeon RX 7600 (radeonsi navi33 LLVM 18.1), OpenGL 4.6)"),
        ),
        "compute": (("4", "8"), ("8", "8"), ("8", "16"), ("12", "16"), ("16", "32")),
        "displays": (
            ("1600", "900", "1"),
            ("1920", "1080", "1"),
            ("1920", "1200", "1"),
            ("2560", "1440", "1"),
            ("2560", "1600", "1.25"),
        ),
    },
}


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


def _to_int(val: Any) -> int | None:
    if val in (None, "", 0, "0"):
        return None
    try:
        num = int(str(val).strip())
        return num if num > 0 else None
    except (TypeError, ValueError):
        return None


def _to_float(val: Any) -> float | None:
    if val in (None, "", 0, "0", "0.0"):
        return None
    try:
        num = float(str(val).strip())
        return num if num > 0 else None
    except (TypeError, ValueError):
        return None


def profile_hardware_signature(profile: dict[str, Any]) -> tuple[Any, ...]:
    """Return canonical tuple identifying a profile's core hardware + screen + brand shape."""
    return (
        str(profile.get("persona") or "windows").strip().lower(),
        str(profile.get("device_mode") or "desktop").strip().lower(),
        str(profile.get("fp_brand") or "").strip(),
        str(profile.get("fp_gpu_renderer") or "").lower(),
        _to_int(profile.get("fp_hardware_concurrency")),
        _to_int(profile.get("fp_device_memory")),
        _to_int(profile.get("fp_screen_width")),
        _to_int(profile.get("fp_screen_height")),
    )


def has_configured_hardware(profile: dict[str, Any]) -> bool:
    """Return True if the profile explicitly specifies any hardware, screen, or brand override."""
    return any(
        (
            str(profile.get("fp_brand") or "").strip(),
            str(profile.get("fp_gpu_renderer") or "").strip(),
            _to_int(profile.get("fp_hardware_concurrency")),
            _to_int(profile.get("fp_device_memory")),
            _to_int(profile.get("fp_screen_width")),
            _to_int(profile.get("fp_screen_height")),
        )
    )


def _enrich_desktop_params(
    cfg: dict[str, Any],
    *,
    persona_norm: str,
    generator: random.Random,
) -> dict[str, Any]:
    """Fill coherent extended runtime parameters (DPR, taskbar, quota, color_scheme, webrtc, humanize)."""
    pool = _SYNTH_DESKTOP_POOLS.get(persona_norm, _SYNTH_DESKTOP_POOLS["windows"])
    out = dict(cfg)
    if not str(out.get("fp_storage_quota") or "").strip():
        out["fp_storage_quota"] = str(generator.choice(STORAGE_QUOTA_CHOICES))
    if not str(out.get("fp_dpr") or "").strip():
        width = _to_int(out.get("fp_screen_width")) or 1920
        if persona_norm == "macos":
            out["fp_dpr"] = "2" if width <= 1800 or width >= 2560 else "1"
        elif width >= 3840:
            out["fp_dpr"] = generator.choice(("1.5", "2"))
        else:
            out["fp_dpr"] = "1"
    if persona_norm == "windows" and not str(out.get("fp_taskbar_height") or "").strip():
        ver = str(out.get("fp_platform_version") or "15.0.0")
        major = int(ver.split(".")[0]) if ver.split(".")[0].isdigit() else 15
        bars = pool["taskbars_win11"] if major >= 13 else pool["taskbars_win10"]
        out["fp_taskbar_height"] = generator.choice(bars)
    elif persona_norm != "windows":
        out["fp_taskbar_height"] = ""
    if str(out.get("fp_color_scheme") or "").strip() in ("", "auto"):
        out["fp_color_scheme"] = generator.choice(("auto", "light", "dark"))
    if not str(out.get("fp_webrtc_policy") or "").strip() or str(out.get("fp_webrtc_policy") or "").strip() == "default":
        out["fp_webrtc_policy"] = generator.choice(
            ("default_public_interface_only", "default_public_interface_only", "disable_non_proxied_udp")
        )
    if not str(out.get("humanize_mode") or "").strip():
        out["humanize_mode"] = generator.choice(HUMANIZE_MODES)
    if not str(out.get("fp_accept_lang") or "").strip():
        loc = str(out.get("locale") or "vi-VN").strip().lower()
        lang_bucket = "en" if loc.startswith("en") else "vi"
        out["fp_accept_lang"] = generator.choice(_ACCEPT_LANG_POOLS[lang_bucket])
    if not str(out.get("fp_location") or "").strip():
        tz = str(out.get("timezone") or "Asia/Ho_Chi_Minh").strip()
        if tz in ("Asia/Ho_Chi_Minh", "Asia/Saigon", ""):
            base_lat, base_lon = generator.choice(_VN_CITY_COORDS)
            lat = base_lat + generator.uniform(-0.035, 0.035)
            lon = base_lon + generator.uniform(-0.035, 0.035)
            out["fp_location"] = f"{lat:.4f},{lon:.4f}"
    out["fp_noise"] = True
    return out


def synthesize_device_config(
    *,
    persona: str = "windows",
    device_mode: str = "desktop",
    avoid_signatures: set[tuple[Any, ...]] | None = None,
    avoid_gpus: set[str] | None = None,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """Generate a coherent hardware configuration, avoiding collisions with *avoid_signatures* and *avoid_gpus*."""
    generator = rng or random
    mode_norm = str(device_mode or "desktop").strip().lower()
    persona_norm = str(persona or "windows").strip().lower()
    if persona_norm not in _SYNTH_DESKTOP_POOLS:
        persona_norm = "windows"
    taken = avoid_signatures or set()
    taken_gpus = {g.lower() for g in (avoid_gpus or set()) if g}

    if mode_norm in ("mobile_ios", "mobile_android"):
        candidates = list_device_presets(device_mode=mode_norm)
        generator.shuffle(candidates)
        for cand in candidates:
            if profile_hardware_signature(cand) not in taken:
                return _enrich_desktop_params(cand, persona_norm=cand["persona"], generator=generator)
        chosen = dict(candidates[0])
        chosen["fp_storage_quota"] = str(generator.choice(STORAGE_QUOTA_CHOICES))
        chosen["fp_color_scheme"] = generator.choice(("auto", "light", "dark"))
        chosen["fp_webrtc_policy"] = generator.choice(("default_public_interface_only", "disable_non_proxied_udp"))
        chosen["humanize_mode"] = generator.choice(HUMANIZE_MODES)
        return chosen

    pool = _SYNTH_DESKTOP_POOLS[persona_norm]
    # Prefer unused GPU models first for maximum visual/WebGL diversity across sibling profiles
    unused_gpus = [pair for pair in pool["gpus"] if pair[1].lower() not in taken_gpus]
    if unused_gpus:
        for _ in range(120):
            brand = generator.choice(pool["brands"])
            plat_ver = generator.choice(pool["platform_versions"])
            gpu_vendor, gpu_renderer = generator.choice(unused_gpus)
            cores, ram = generator.choice(pool["compute"])
            width, height, dpr = generator.choice(pool["displays"])
            cand = {
                "id": f"synth-{persona_norm}-{brand.lower()}-{width}x{height}-{cores}c",
                "label": f"{persona_norm.title()} ({brand}) • {cores}C/{ram}GB • {width}x{height}",
                "persona": persona_norm,
                "device_mode": "desktop",
                "fp_brand": brand,
                "fp_brand_version": DEFAULT_BRAND_VERSIONS.get(brand, ""),
                "fp_platform_version": plat_ver,
                "fp_gpu_vendor": gpu_vendor,
                "fp_gpu_renderer": gpu_renderer,
                "fp_hardware_concurrency": cores,
                "fp_device_memory": ram,
                "fp_screen_width": width,
                "fp_screen_height": height,
                "fp_dpr": dpr,
            }
            if profile_hardware_signature(cand) not in taken:
                return _enrich_desktop_params(cand, persona_norm=persona_norm, generator=generator)

    # Next try unused verified real-device presets for maximum realism
    presets = list_device_presets(device_mode="desktop", persona=persona_norm)
    generator.shuffle(presets)
    for preset in presets:
        if profile_hardware_signature(preset) not in taken and preset.get("fp_gpu_renderer", "").lower() not in taken_gpus:
            return _enrich_desktop_params(preset, persona_norm=persona_norm, generator=generator)
    for preset in presets:
        if profile_hardware_signature(preset) not in taken:
            return _enrich_desktop_params(preset, persona_norm=persona_norm, generator=generator)

    # Otherwise synthesize coherent combinatorial hardware from verified pools
    for _ in range(180):
        brand = generator.choice(pool["brands"])
        plat_ver = generator.choice(pool["platform_versions"])
        gpu_vendor, gpu_renderer = generator.choice(pool["gpus"])
        cores, ram = generator.choice(pool["compute"])
        width, height, dpr = generator.choice(pool["displays"])
        cand = {
            "id": f"synth-{persona_norm}-{brand.lower()}-{width}x{height}-{cores}c",
            "label": f"{persona_norm.title()} ({brand}) • {cores}C/{ram}GB • {width}x{height}",
            "persona": persona_norm,
            "device_mode": "desktop",
            "fp_brand": brand,
            "fp_brand_version": DEFAULT_BRAND_VERSIONS.get(brand, ""),
            "fp_platform_version": plat_ver,
            "fp_gpu_vendor": gpu_vendor,
            "fp_gpu_renderer": gpu_renderer,
            "fp_hardware_concurrency": cores,
            "fp_device_memory": ram,
            "fp_screen_width": width,
            "fp_screen_height": height,
            "fp_dpr": dpr,
        }
        if profile_hardware_signature(cand) not in taken:
            return _enrich_desktop_params(cand, persona_norm=persona_norm, generator=generator)

    # Exhaustive fallback if thousands of profiles requested
    fallback = dict(generator.choice(presets or list_device_presets(device_mode="desktop")))
    return _enrich_desktop_params(fallback, persona_norm=persona_norm, generator=generator)


def pick_smart_device_config(
    *,
    persona: str = "windows",
    device_mode: str = "desktop",
    avoid_signatures: set[tuple[Any, ...]] | None = None,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """Select or synthesize a coherent real-device fingerprint configuration."""
    return synthesize_device_config(
        persona=persona,
        device_mode=device_mode,
        avoid_signatures=avoid_signatures,
        rng=rng,
    )


_EXTENDED_FP_FIELDS: tuple[str, ...] = (
    "persona",
    "device_mode",
    "fp_brand",
    "fp_brand_version",
    "fp_platform_version",
    "fp_gpu_vendor",
    "fp_gpu_renderer",
    "fp_hardware_concurrency",
    "fp_device_memory",
    "fp_screen_width",
    "fp_screen_height",
    "fp_dpr",
    "fp_taskbar_height",
    "fp_storage_quota",
    "fp_color_scheme",
    "fp_webrtc_policy",
    "fp_accept_lang",
    "fp_location",
    "humanize_mode",
    "fp_noise",
)


def diversify_profiles_hardware(
    profiles: list[dict[str, Any]],
    *,
    force_duplicates: bool = True,
    force_all: bool = False,
    include_params: bool = True,
    preserve_persona: bool = False,
    target_ids: set[str] | None = None,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """Assign unique real-device configurations across profiles without touching seeds or cookies.

    By default (`force_duplicates=True, force_all=False`), keeps existing unique configured profiles,
    fills unconfigured profiles, and repairs colliding sibling profiles cleanly.
    """
    generator = rng or random
    claimed: set[tuple[Any, ...]] = set()
    claimed_gpus: set[str] = set()
    if not force_all:
        for prof in profiles:
            if has_configured_hardware(prof):
                claimed.add(profile_hardware_signature(prof))
                gpu = str(prof.get("fp_gpu_renderer") or "").strip().lower()
                if gpu:
                    claimed_gpus.add(gpu)
    elif target_ids is not None:
        for prof in profiles:
            if prof.get("id") not in target_ids and has_configured_hardware(prof):
                claimed.add(profile_hardware_signature(prof))
                gpu = str(prof.get("fp_gpu_renderer") or "").strip().lower()
                if gpu:
                    claimed_gpus.add(gpu)

    updated_ids: list[str] = []
    repaired_duplicates = 0
    filled_missing = 0
    seen_unique: set[tuple[Any, ...]] = set()
    persona_cycle = ("windows", "windows", "windows", "macos", "linux")

    for idx, prof in enumerate(profiles):
        pid = str(prof.get("id") or "")
        in_scope = target_ids is None or pid in target_ids
        configured = has_configured_hardware(prof)
        sig = profile_hardware_signature(prof) if configured else None
        if not in_scope:
            if sig is not None:
                seen_unique.add(sig)
            continue
        is_duplicate = bool(configured and sig in seen_unique)
        needs_refresh = force_all or (not configured) or (force_duplicates and is_duplicate)

        if not needs_refresh:
            assert sig is not None
            seen_unique.add(sig)
            if include_params:
                p_norm = str(prof.get("persona") or "windows").strip().lower()
                enriched = _enrich_desktop_params(prof, persona_norm=p_norm, generator=generator)
                changed = False
                for key in (
                    "fp_dpr",
                    "fp_taskbar_height",
                    "fp_storage_quota",
                    "fp_color_scheme",
                    "fp_webrtc_policy",
                    "fp_accept_lang",
                    "fp_location",
                    "humanize_mode",
                ):
                    if not str(prof.get(key) or "").strip() and enriched.get(key):
                        prof[key] = enriched[key]
                        changed = True
                if prof.get("fp_noise") is not True:
                    prof["fp_noise"] = True
                    changed = True
                if changed:
                    updated_ids.append(str(prof.get("id") or ""))
            continue

        target_mode = str(prof.get("device_mode") or "desktop").strip().lower()
        existing_persona = str(prof.get("persona") or "").strip().lower()
        if force_all and target_mode == "desktop" and not preserve_persona:
            target_persona = persona_cycle[idx % len(persona_cycle)]
        elif existing_persona in _SYNTH_DESKTOP_POOLS:
            target_persona = existing_persona
        else:
            target_persona = "windows"

        chosen = synthesize_device_config(
            persona=target_persona,
            device_mode=target_mode,
            avoid_signatures=claimed,
            avoid_gpus=claimed_gpus,
            rng=generator,
        )
        new_sig = profile_hardware_signature(chosen)
        claimed.add(new_sig)
        seen_unique.add(new_sig)
        new_gpu = str(chosen.get("fp_gpu_renderer") or "").strip().lower()
        if new_gpu:
            claimed_gpus.add(new_gpu)

        for key in _EXTENDED_FP_FIELDS:
            if not include_params and key in (
                "fp_dpr",
                "fp_taskbar_height",
                "fp_storage_quota",
                "fp_color_scheme",
                "fp_webrtc_policy",
                "fp_accept_lang",
                "fp_location",
                "humanize_mode",
            ):
                continue
            if key in chosen:
                prof[key] = chosen[key]

        if chosen.get("device_mode") in ("mobile_ios", "mobile_android") and chosen.get("id"):
            prof["mobile_preset"] = chosen["id"]
        else:
            prof["mobile_preset"] = ""

        if not configured:
            filled_missing += 1
        elif is_duplicate:
            repaired_duplicates += 1
        updated_ids.append(str(prof.get("id") or ""))

    return {
        "updated": len(updated_ids),
        "filled_missing": filled_missing,
        "repaired_duplicates": repaired_duplicates,
        "updated_ids": updated_ids,
        "total": len(profiles),
    }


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
    explicit_dpr = _to_float(profile.get("fp_dpr"))
    return {
        "viewport": {"width": width, "height": height},
        "device_scale_factor": explicit_dpr if explicit_dpr is not None else float(preset.get("device_scale_factor", 3.0)),
        "is_mobile": True,
        "has_touch": True,
        "user_agent": str(preset.get("user_agent") or ""),
    }


def get_runtime_context_kwargs(profile: dict[str, Any]) -> dict[str, Any]:
    """Return Playwright persistent context kwargs merging mobile geometry and color scheme."""
    kwargs = get_mobile_context_kwargs(profile)
    scheme = str(profile.get("fp_color_scheme") or "").strip().lower()
    if scheme in ("light", "dark", "no-preference"):
        kwargs["color_scheme"] = scheme
    return kwargs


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
        if persona == "linux" and any(k in gpu_renderer or k in gpu_vendor for k in ("direct3d", "d3d11", "apple", "metal")):
            warnings.append("Persona Linux nhưng GPU lại là Direct3D Windows hoặc Apple Metal.")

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
        elif width < height:
            warnings.append(f"Màn hình Desktop {width}x{height} bị xoay dọc (Width < Height).")

    if width is not None and height is not None and device_mode in ("mobile_ios", "mobile_android"):
        if width > height:
            warnings.append(f"Màn hình Mobile {width}x{height} đang xoay ngang (Width > Height).")

    dpr = _to_float(profile.get("fp_dpr"))
    if dpr is not None and device_mode == "desktop" and (dpr < 0.75 or dpr > 3.0):
        warnings.append(f"Tỷ lệ DPR Desktop = {dpr:g} nằm ngoài dải phổ biến (0.75 - 3.0).")

    raw_taskbar = profile.get("fp_taskbar_height")
    if raw_taskbar not in (None, "", "auto") and persona != "windows":
        warnings.append(f"Persona '{persona}' không dùng cấu hình chiều cao Taskbar Windows.")
    elif raw_taskbar not in (None, "", "auto"):
        tb = _to_int(raw_taskbar)
        if raw_taskbar not in (0, "0") and tb is None:
            warnings.append(f"Chiều cao Taskbar '{raw_taskbar}' không hợp lệ.")
        elif tb is not None and tb > 96:
            warnings.append(f"Chiều cao Taskbar = {tb}px bất thường (>96px).")

    raw_quota = profile.get("fp_storage_quota")
    if raw_quota not in (None, "", 0, "0"):
        quota = _to_int(raw_quota)
        if quota is None or quota < 1_024 or quota > 2_097_152:
            warnings.append(f"Storage Quota '{raw_quota}' MB nằm ngoài ngưỡng SSD thực tế (1GB - 2TB).")

    # Check exact hardware+screen+brand fingerprint duplication across other profiles
    if all_profiles and has_configured_hardware(profile):
        sig = profile_hardware_signature(profile)
        pid = profile.get("id")
        dupes = [
            other
            for other in all_profiles
            if other.get("id") != pid and profile_hardware_signature(other) == sig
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
