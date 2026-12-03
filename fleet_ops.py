"""Fleet write tools: change a fleet's OS image, move a device to another fleet.

Both are off unless FLIGHTCTL_MCP_ENABLE_WRITES=1, and both preview by default: without
apply=True they only say what would change. Each patch starts with a JSON-patch "test" of the
value that was read, so a change made by someone else in between is rejected, not overwritten.

Images are limited to FLIGHTCTL_MCP_ALLOWED_IMAGE_PREFIXES (comma-separated) when it's set, and
otherwise to the registry the fleet already uses.
"""

import os
import re
from typing import Any, Dict, List, Optional

from resource_queries import FlightControlError

IMAGE_PATH = "/spec/template/spec/os/image"
FLEET_LABEL = "fleet"
_IMAGE = re.compile(r"[a-z0-9][a-z0-9.\-]*(:[0-9]+)?(/[a-z0-9._\-]+)+(:[A-Za-z0-9._\-]+|@sha256:[0-9a-f]{64})")


def writes_enabled() -> bool:
    return os.environ.get("FLIGHTCTL_MCP_ENABLE_WRITES", "") == "1"


def _registry(image: str) -> str:
    return image.split("/", 1)[0]


def _check_image(new: str, current: Optional[str]) -> None:
    if not _IMAGE.fullmatch(new or ""):
        raise FlightControlError(
            f"'{new}' isn't a full image reference (registry/repository:tag or @sha256:digest)"
        )
    prefixes = [p.strip() for p in os.environ.get("FLIGHTCTL_MCP_ALLOWED_IMAGE_PREFIXES", "").split(",") if p.strip()]
    if prefixes:
        if not any(new.startswith(p) for p in prefixes):
            raise FlightControlError(f"Image '{new}' isn't under an allowed prefix: {', '.join(prefixes)}")
    elif current and _registry(new) != _registry(current):
        raise FlightControlError(
            f"Image '{new}' is in registry '{_registry(new)}', but the fleet uses '{_registry(current)}'. "
            "Set FLIGHTCTL_MCP_ALLOWED_IMAGE_PREFIXES on the server to allow other registries."
        )


def _fleet(client, name: str) -> Dict[str, Any]:
    f = client.get_fleet(name)
    if f is None:
        raise FlightControlError(f"No fleet named '{name}'")
    return f


def _fleet_image(f: Dict[str, Any]) -> Optional[str]:
    return (((f.get("spec") or {}).get("template") or {}).get("spec") or {}).get("os", {}).get("image")


def _alias(d: Dict[str, Any]) -> str:
    labels = d["metadata"].get("labels") or {}
    return labels.get("alias") or d["metadata"]["name"]


def set_fleet_os_image(client, fleet: str, image: str, apply: bool = False) -> Dict[str, Any]:
    f = _fleet(client, fleet)
    current = _fleet_image(f)
    _check_image(image, current)
    devices: List[str] = [_alias(d) for d in client.query_devices(label_selector=f"{FLEET_LABEL}={fleet}")]
    warnings = []
    policy = (((f.get("spec") or {}).get("template") or {}).get("spec") or {}).get("updatePolicy")
    if policy:
        warnings.append(
            f"This fleet has an updatePolicy ({policy}); devices download and apply only in its windows."
        )
    rollout = (f.get("spec") or {}).get("rolloutPolicy")
    seq = ((rollout or {}).get("deviceSelection") or {}).get("sequence") or []
    result = {
        "fleet": fleet,
        "current_image": current,
        "new_image": image,
        "devices": devices,
        "warnings": warnings,
        "rollout": (
            f"In batches of {', '.join(str(b.get('limit', 'all matching')) for b in seq)} device(s); each batch "
            f"starts only after {rollout.get('successThreshold') or '100%'} of the previous one updated successfully."
            if rollout else "All devices at once (the fleet has no rolloutPolicy)."
        ),
        "applied": False,
    }
    if image == current:
        result["message"] = f"Fleet {fleet} already targets {image}; nothing to do."
        return result
    if not apply:
        result["message"] = (
            f"Preview only. Applying moves {len(devices)} device(s) to {image} ({result['rollout']}): "
            "each downloads it, reboots into it, "
            "and greenboot rolls the device back if the new image's health checks fail. Call again with apply=true."
        )
        return result
    ops = [{"op": "test", "path": IMAGE_PATH, "value": current}, {"op": "replace", "path": IMAGE_PATH, "value": image}]
    client.patch_resource("fleets", fleet, ops)
    result["applied"] = True
    result["message"] = (
        f"Fleet {fleet} now targets {image}. Follow progress with microshift_upgrade_state; an OS update takes "
        "a few minutes per device (download, reboot, MicroShift start)."
    )
    return result


def assign_device_to_fleet(client, device: str, fleet: str, apply: bool = False) -> Dict[str, Any]:
    d = client.resolve_device(device)
    labels = d["metadata"].get("labels") or {}
    current_fleet = labels.get(FLEET_LABEL)
    f = _fleet(client, fleet)
    selector = ((f.get("spec") or {}).get("selector") or {}).get("matchLabels") or {}
    if selector != {FLEET_LABEL: fleet}:
        raise FlightControlError(
            f"Fleet {fleet}'s selector is {selector}, not '{FLEET_LABEL}={fleet}'; "
            "this tool only changes the fleet label."
        )
    booted = ((d.get("status") or {}).get("os") or {}).get("image")
    target = _fleet_image(f)
    current_fleet_obj = client.get_fleet(current_fleet) if current_fleet else None
    result = {
        "device": _alias(d),
        "name": d["metadata"]["name"],
        "current_fleet": current_fleet,
        "new_fleet": fleet,
        "booted_image": booted,
        "current_fleet_image": _fleet_image(current_fleet_obj) if current_fleet_obj else None,
        "target_image": target,
        "os_change": bool(target and target != booted),
        "applied": False,
    }
    if current_fleet == fleet:
        result["message"] = f"{result['device']} is already in fleet {fleet}; nothing to do."
        return result
    effect = (
        f"it will download {target} and reboot into it" if result["os_change"] else "its OS image stays the same"
    )
    if not apply:
        result["message"] = f"Preview only. Moving {result['device']} to fleet {fleet}: {effect}. Call again with apply=true."
        return result
    path = f"/metadata/labels/{FLEET_LABEL}"
    ops = [{"op": "test", "path": path, "value": current_fleet}, {"op": "replace", "path": path, "value": fleet}]
    if current_fleet is None:
        ops = [{"op": "add", "path": path, "value": fleet}]
    client.patch_resource("devices", d["metadata"]["name"], ops)
    result["applied"] = True
    result["message"] = f"{result['device']} moved to fleet {fleet}: {effect}."
    return result
