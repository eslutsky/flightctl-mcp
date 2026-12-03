"""MicroShift views over Flight Control device status.

The data comes from the device's custom-info scripts (status.systemInfo.customInfo), which
flightctl-agent re-runs about every 60 s, and from the systemd units the fleet watches
(status.systemd). Flight Control also copies each custom-info value into a device label
`custominfo.flightctl.io/<key>` (with ':' and '@' turned into '-'), so the server can filter on it.

Flight Control's own device status (status.summary) doesn't change when MicroShift stops; it
only covers system resources and applications deployed through Flight Control.
"""

import json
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


def _phase(status: Dict[str, Any], booted: Optional[str], target: Optional[str], held: bool = False) -> str:
    updated = (status.get("updated") or {}).get("status")
    if held and updated == "Updating":
        return "held-by-update-policy"
    for c in status.get("conditions") or []:
        if c.get("type") == "Updating" and c.get("status") == "True":
            if "update policy" in (c.get("message") or ""):
                return "held-by-update-policy"
            return "updating"
    if updated == "Updating":
        return "updating"
    if updated == "OutOfDate":
        info = (status.get("updated") or {}).get("info") or ""
        # Right after the target changes, the agent hasn't picked it up yet ("... has not yet been
        # scheduled for update"); a failed or rolled-back update says "could not be updated ... Failed".
        if target and booted and target != booted and "could not be updated" not in info and "Failed" not in info:
            return "pending"
        return "out-of-date"
    if target and booted and target != booted:
        return "pending"
    if updated == "UpToDate":
        return "up-to-date"
    return (updated or "unknown").lower()


def device_upgrade_state(device: Dict[str, Any]) -> Dict[str, Any]:
    meta = device.get("metadata", {})
    labels = meta.get("labels") or {}
    status = device.get("status") or {}
    custom = (status.get("systemInfo") or {}).get("customInfo") or {}
    booted = (status.get("os") or {}).get("image")
    target = ((device.get("spec") or {}).get("os") or {}).get("image")
    updating = next((c for c in status.get("conditions") or [] if c.get("type") == "Updating"), {})
    summary = (status.get("summary") or {}).get("status")
    reporting = summary not in (None, "Unknown")
    return {
        "device": labels.get("alias") or meta.get("name"),
        "name": meta.get("name"),
        "fleet": labels.get("fleet"),
        # The agent's message alternates (download progress in the download window, "update policy"
        # otherwise); an update schedule plus an already-downloaded target means it's waiting.
        "phase": _phase(
            status,
            booted,
            target,
            held=bool(((device.get("spec") or {}).get("updatePolicy") or {}).get("updateSchedule"))
            and (custom.get("os-staged") or "").startswith("downloaded:"),
        ),
        "booted_image": booted,
        "booted_digest": (status.get("os") or {}).get("imageDigest"),
        "target_image": target,
        "update_status": (status.get("updated") or {}).get("status"),
        "update_info": (status.get("updated") or {}).get("info") or None,
        "update_reason": updating.get("reason") if updating.get("status") == "True" else None,
        "config_version": {
            "desired": (meta.get("annotations") or {}).get("device-controller/renderedVersion"),
            "applied": (status.get("config") or {}).get("renderedVersion"),
        },
        "os_staged": custom.get("os-staged"),
        "microshift_version": custom.get("microshift-version"),
        "microshift_health": custom.get(HEALTH_KEY),
        "greenboot_last_fallback": custom.get("greenboot-last-fallback"),
        "last_restore": custom.get("microshift-last-restore"),
        "device_status": summary,
        "reporting": reporting,
        "freshness": (
            "live" if reporting
            else "last known value: the device isn't reporting (status.summary.status=Unknown)"
        ),
        "sources": {
            "booted_image": "status.os.image",
            "target_image": "spec.os.image (rendered from the fleet template)",
            "phase": "status.updated.status + status.conditions[type=Updating]",
            "os_staged / microshift_*": "status.systemInfo.customInfo",
        },
    }


_PHASE_ORDER = {
    "updating": 0, "pending": 1, "waiting-for-rollout": 2, "out-of-date": 3, "held-by-update-policy": 4,
    "up-to-date": 9,
}
TEMPLATE_VERSION = "fleet-controller/templateVersion"


def _fleet_image(f: Dict[str, Any]) -> Optional[str]:
    return (((f.get("spec") or {}).get("template") or {}).get("spec") or {}).get("os", {}).get("image")


def _rollout(f: Dict[str, Any], members: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Summary of a fleet's rolloutPolicy and of the rollout in progress, if the fleet has a policy."""
    policy = (f.get("spec") or {}).get("rolloutPolicy")
    if not policy:
        return None
    ann = (f.get("metadata") or {}).get("annotations") or {}
    seq = (policy.get("deviceSelection") or {}).get("sequence") or []
    sizes = ", ".join(str(b.get("limit", "all matching")) for b in seq) or "all devices at once"
    threshold = policy.get("successThreshold") or "100%"
    active = next(
        (c for c in (f.get("status") or {}).get("conditions") or [] if c.get("type") == "RolloutInProgress"), {}
    )
    version = ann.get(TEMPLATE_VERSION)
    done = [m for m in members if m["template_version"]["device"] == version and m["phase"] == "up-to-date"]
    report = ann.get("fleet-controller/lastBatchCompletionReport")
    try:
        report = json.loads(report) if report else None
    except ValueError:
        pass
    return {
        "policy": (
            f"Batches of {sizes} device(s), in order. A batch starts only after {threshold} of the previous "
            f"batch updated successfully; otherwise the rollout stops. "
            f"Update timeout per device: {policy.get('defaultUpdateTimeout') or 'default'}."
        ),
        "in_progress": active.get("status") == "True",
        "status": active.get("message") or active.get("reason") or "no rollout in progress",
        "approval": ann.get("fleet-controller/rolloutApprovalMethod"),
        "devices_on_new_template": f"{len(done)}/{len(members)}",
        "last_batch_report": report,
        "sources": {
            "status": "status.conditions[type=RolloutInProgress]",
            "approval": "metadata.annotations fleet-controller/rolloutApprovalMethod",
        },
    }


def upgrade_state(client, fleet: str = "") -> Dict[str, Any]:
    devices = client.query_devices(label_selector=f"fleet={fleet}" if fleet else "", field_selector="")
    fleet_objs = {f["metadata"]["name"]: f for f in client.query_fleets() if not fleet or f["metadata"]["name"] == fleet}
    rows = []
    for d in devices:
        r = device_upgrade_state(d)
        f = fleet_objs.get(r["fleet"]) or {}
        fleet_version = ((f.get("metadata") or {}).get("annotations") or {}).get(TEMPLATE_VERSION)
        dev_ann = d.get("metadata", {}).get("annotations") or {}
        r["template_version"] = {"device": dev_ann.get(TEMPLATE_VERSION), "fleet": fleet_version}
        if (f.get("spec") or {}).get("rolloutPolicy"):
            r["selected_for_rollout"] = "fleet-controller/selectedForRollout" in dev_ann
            # A device the rollout hasn't reached yet still has the old template, so it looks up to date.
            if (
                fleet_version and r["template_version"]["device"] != fleet_version
                and r["phase"] in ("up-to-date", "out-of-date", "pending")
            ):
                r["phase"] = "waiting-for-rollout"
                r["next_image"] = _fleet_image(f)
                r["note"] = (
                    "Not selected by the fleet's rollout yet; it keeps its current image until its batch starts, "
                    "then updates to next_image."
                )
        rows.append(r)
    rows.sort(key=lambda r: (_PHASE_ORDER.get(r["phase"], 5), r["device"] or ""))
    fleets = {name: _fleet_image(f) for name, f in fleet_objs.items()}
    rollouts = {}
    for name, f in fleet_objs.items():
        ro = _rollout(f, [r for r in rows if r["fleet"] == name])
        if ro:
            rollouts[name] = ro
    counts: Dict[str, int] = {}
    for r in rows:
        counts[r["phase"]] = counts.get(r["phase"], 0) + 1
    return {"fleets": fleets, "rollouts": rollouts, "counts": counts, "devices": rows}
