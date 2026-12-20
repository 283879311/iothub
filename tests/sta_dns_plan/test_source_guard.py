#!/usr/bin/env python3
"""Verify main/wifi.c applies the static config from the caller's snapshot.

Regression guard for the M2-02 review finding: the static helper used to
re-read the global s_config, so an LKG restore (which calls
app_wifi_apply_cfg(&lkg_copy)) would re-apply the failed candidate instead
of the LKG snapshot.  The helper must read cfg->static_* only.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "main" / "wifi.c"
text = SRC.read_text(encoding="utf-8")
PLAN = (ROOT / "main" / "sta_dns_plan.c").read_text(encoding="utf-8")


def body_of(anchor: str, last: bool = False) -> str:
    start = text.rindex(anchor) if last else text.index(anchor)
    end = text.index("\n}", start)
    return text[start:end]


helper = body_of("static esp_err_t app_configure_sta_static_ip("
                 "const app_wifi_apply_cfg_t *cfg,\n", last=True)
builder = body_of("static void app_wifi_build_cfg_from_config("
                  "app_wifi_apply_cfg_t *out)", last=True)

checks = {
    "HELPER_TAKES_CFG":
        "const app_wifi_apply_cfg_t *cfg" in helper,
    "HELPER_READS_SNAPSHOT":
        all(f"cfg->static_{f}" in helper for f in
            ("ip", "gw", "mask", "dns1", "dns2")),
    "HELPER_NO_GLOBAL_CONFIG":
        "s_config.sta_static_" not in helper
        and "app_config_lock" not in helper,
    "CALL_PASSES_CFG":
        "app_configure_sta_static_ip(cfg, &stage)" in text,
    "LKG_RESTORE_USES_SNAPSHOT":
        "app_wifi_apply_cfg(&lkg_copy, &stage)" in text,
    "BUILDER_COPIES_DNS":
        "out->static_dns1" in builder and "out->static_dns2" in builder,
    # 2026-12-13 regression: IDF rejects esp_netif_set_dns_info(ANY)
    "NO_ANY_DNS_CLEAR":
        "STA_DNS_ACTION_CLEAR" not in text
        and "STA_DNS_ACTION_CLEAR" not in PLAN
        and "dhcpc_dns_clear" not in text
        and "clear static dns" not in text,
    "EMPTY_IS_SKIP":
        "STA_DNS_ACTION_SKIP" in PLAN,
}

failed = 0
for name, ok in checks.items():
    print(f"{name}={'PASS' if ok else 'FAIL'}")
    if not ok:
        failed += 1
print(f"RESULT: {'PASS' if failed == 0 else 'FAIL'} ({failed} failures)")
raise SystemExit(0 if failed == 0 else 1)
