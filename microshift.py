"""MicroShift views over Flight Control device status.

The data comes from the device's custom-info scripts (status.systemInfo.customInfo), which
flightctl-agent re-runs about every 60 s, and from the systemd units the fleet watches
(status.systemd). Flight Control also copies each custom-info value into a device label
`custominfo.flightctl.io/<key>` (with ':' and '@' turned into '-'), so the server can filter on it.

Flight Control's own device status (status.summary) doesn't change when MicroShift stops; it
only covers system resources and applications deployed through Flight Control.
"""

from typing import Any, Dict, List, Optional

HEALTH_KEY = "microshift-health"
HEALTH_LABEL = f"custominfo.flightctl.io/{HEALTH_KEY}"
_STATES = ("healthy", "starting", "degraded", "down")
# Problems first when listing
_ORDER = {"down": 0, "degraded": 1, "unknown": 2, "no-data": 3, "starting": 4, "healthy": 5}


def health_state(value: Optional[str]) -> str:
    """The first word of a microshift-health value: healthy, starting, degraded or down."""
    if value is None:
        return "no-data"
    word = value.split(":", 1)[0].split(",", 1)[0]
    return word if word in _STATES else "unknown"


def _unit(status: Dict[str, Any], name: str) -> Optional[str]:
    for u in status.get("systemd") or []:
        if u.get("unit") == name:
            return f"{u.get('activeState')}/{u.get('subState')}"
    return None


def device_health(device: Dict[str, Any]) -> Dict[str, Any]:
    meta = device.get("metadata", {})
    labels = meta.get("labels") or {}
    status = device.get("status") or {}
    custom = (status.get("systemInfo") or {}).get("customInfo") or {}
    summary = (status.get("summary") or {}).get("status")
    value = custom.get(HEALTH_KEY)
    reporting = summary not in (None, "Unknown")
    return {
        "device": labels.get("alias") or meta.get("name"),
        "name": meta.get("name"),
        "fleet": labels.get("fleet"),
        "state": health_state(value),
        "microshift_health": value,
        "microshift_version": custom.get("microshift-version"),
        "microshift_service": _unit(status, "microshift.service"),
        "greenboot_last_fallback": custom.get("greenboot-last-fallback"),
        "last_restore": custom.get("microshift-last-restore"),
        "device_status": summary,
        "update_status": (status.get("updated") or {}).get("status"),
        "reporting": reporting,
        "freshness": (
            "live: the agent re-collects custom info about every 60 s"
            if reporting
            else "last known value: the device isn't reporting (status.summary.status=Unknown), "
            "so this is what it sent before it went silent"
        ),
        "sources": {
            "microshift_health": f"status.systemInfo.customInfo.{HEALTH_KEY} (script microshift-health, "
            "runs `microshift healthcheck`)",
            "microshift_service": "status.systemd[unit=microshift.service]",
            "device_status": "status.summary.status (Flight Control's own status; ignores MicroShift)",
        },
    }


def _join(*selectors: str) -> str:
    return ",".join(s for s in selectors if s)


def fleet_health(client, fleet: str = "", only_unhealthy: bool = False) -> Dict[str, Any]:
    fleet_sel = f"fleet={fleet}" if fleet else ""
    if only_unhealthy:
        bad = client.query_devices(label_selector=_join(fleet_sel, f"{HEALTH_LABEL}!=healthy"), field_selector="")
        # A silent device's last value may still say healthy; include it, its health is unknown now.
        silent = client.query_devices(label_selector=fleet_sel, field_selector="status.summary.status=Unknown")
        seen, devices = set(), []
        for d in bad + silent:
            if d["metadata"]["name"] not in seen:
                seen.add(d["metadata"]["name"])
                devices.append(d)
        query = (
            f"server-side: label {HEALTH_LABEL}!=healthy (also matches devices without the label), "
            "plus devices with status.summary.status=Unknown"
        )
    else:
        devices = client.query_devices(label_selector=fleet_sel, field_selector="")
        query = "all devices" + (f" in fleet {fleet}" if fleet else "")

    rows: List[Dict[str, Any]] = [device_health(d) for d in devices]
    rows.sort(key=lambda r: (_ORDER.get(r["state"], 2), r["reporting"], r["device"] or ""))
    counts: Dict[str, int] = {}
    for r in rows:
        counts[r["state"]] = counts.get(r["state"], 0) + 1
    return {
        "query": query,
        "counts": counts,
        "not_reporting": [r["name"] for r in rows if not r["reporting"]],
        "devices": rows,
    }
