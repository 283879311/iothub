"""Pure host-testable policy for BLE-420MS Pilot-2 / Formal."""

TOL_MIN_PPS = 95.0
TOL_MAX_PPS = 105.0
OPERATOR_END_REASON = 0x213


def window_pps(sent, elapsed_s):
    if sent <= 0 or elapsed_s <= 0:
        return 0.0
    return sent / elapsed_s


def window_ok(sent, elapsed_s, tol_min=TOL_MIN_PPS, tol_max=TOL_MAX_PPS):
    pps = window_pps(sent, elapsed_s)
    return tol_min <= pps <= tol_max


def all_windows_ok(windows):
    return bool(windows) and all(window_ok(w["sent"], w["elapsed_s"]) for w in windows)


def commands_may_start(windows):
    """The 600-command phase may start only after a valid load window."""
    return all_windows_ok(windows)


def classify_disconnect(expected_operator_end, gen_match, event_seen, reason):
    if not event_seen:
        return "EVIDENCE_INCOMPLETE"
    if not expected_operator_end:
        return "ABNORMAL"
    if not gen_match:
        return "ABNORMAL"
    if reason != OPERATOR_END_REASON:
        return "ABNORMAL"
    return "NORMAL_OPERATOR_END"


def wifi_status(flags):
    """flags: dict with sta_connected/sta_has_ip/internet_verified/mqtt_connected.
    None means the state could not be established."""
    if any(flags.get(k) is None for k in
           ("sta_connected", "sta_has_ip", "internet_verified", "mqtt_connected")):
        return "UNKNOWN"
    if not all(bool(flags.get(k)) for k in
               ("sta_connected", "sta_has_ip", "internet_verified", "mqtt_connected")):
        return "INVALID"
    return "OK"


def nearest_rank(sorted_vals, p):
    n = len(sorted_vals)
    if n == 0:
        return None
    idx = max(0, min(n - 1, int((p * n) + 0.999999) - 1))
    return sorted_vals[idx]


def p99_limit_ms(p99_ms):
    return max(100, int(((1.5 * p99_ms) + 9.999) // 10) * 10)


REQUIRED_MANIFEST_FIELDS = (
    "design_sha256",
    "design_v1_1_sha256",
    "device_id",
    "build_sha",
    "host_bluez_sha256",
    "ap_ssid_sha256",
    "load_windows",
    "load_min_pps",
    "load_max_pps",
    "load_ok",
    "commands_target",
    "commands_completed",
    "commands_success",
    "timeouts",
    "unexpected_errors",
    "policy",
    "update_requested",
    "conn_update_count",
    "ll_timeout_count",
    "wifi_status",
    "disconnect_reason",
    "disconnect_classification",
    "evidence_complete",
    "p99_ms",
    "p99_limit_ms",
    "serial_sha256",
    "ping_sha256",
    "script_sha256",
    "manifest_sha256",
)


def missing_manifest_fields(manifest, required=REQUIRED_MANIFEST_FIELDS):
    return [k for k in required if k not in manifest]


def manifest_hashes_match(manifest, actual):
    for key in ("serial_sha256", "ping_sha256", "script_sha256"):
        if manifest.get(key) != actual.get(key):
            return False
    return True


def pilot_verdict(*, load_ok, wifi_state, commands_completed, commands_success,
                  timeouts, unexpected_errors, policy_ok, update_requested,
                  conn_update_count, ll_timeout_count, disconnect_class,
                  evidence_complete, manifest_ok, p99_ms, p99_limit):
    if not load_ok:
        return "FAIL", "load_window"
    if wifi_state == "UNKNOWN":
        return "STOP", "wifi_unknown"
    if wifi_state != "OK":
        return "STOP", "wifi_invalid"
    if commands_completed != 600:
        return "FAIL", "commands_incomplete"
    if commands_success != 600 or timeouts != 0 or unexpected_errors != 0:
        return "FAIL", "command_errors"
    if not policy_ok:
        return "FAIL", "policy_not_comparable"
    if update_requested != 0:
        return "FAIL", "update_requested"
    if conn_update_count != 0:
        return "FAIL", "conn_update_event"
    if ll_timeout_count != 0:
        return "FAIL", "ll_timeout"
    if disconnect_class != "NORMAL_OPERATOR_END":
        return "FAIL", disconnect_class.lower()
    if not evidence_complete:
        return "FAIL", "evidence_incomplete"
    if not manifest_ok:
        return "FAIL", "manifest_invalid"
    if p99_ms is None or p99_limit is None or p99_ms > p99_limit:
        return "FAIL", "p99_exceeded"
    return "PASS", "pilot_valid"
