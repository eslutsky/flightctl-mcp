"""Tests for the MicroShift tools (microshift.py)."""

from unittest.mock import Mock

import microshift
from microshift import HEALTH_LABEL, device_health, fleet_health, health_state


def dev(name, alias=None, fleet="lab", health=None, service=("active", "running"), summary="Online", **info):
    custom = dict(info)
    if health is not None:
        custom["microshift-health"] = health
    labels = {"fleet": fleet}
    if alias:
        labels["alias"] = alias
    status = {
        "summary": {"status": summary, "info": "x"},
        "updated": {"status": "UpToDate"},
        "systemInfo": {"customInfo": custom} if custom else {},
        "systemd": [],
    }
    if service:
        status["systemd"].append({"unit": "microshift.service", "activeState": service[0], "subState": service[1]})
    return {"metadata": {"name": name, "labels": labels}, "status": status}


class TestHealthState:
    def test_values(self):
        assert health_state("healthy") == "healthy"
        assert health_state("starting:120s,openshift-dns/dns-default") == "starting"
        assert health_state("degraded:openshift-ingress/router-default") == "degraded"
        assert health_state("down:service-inactive") == "down"
        assert health_state("down:service-inactive,greenboot-check-failed") == "down"
        assert health_state(None) == "no-data"
        assert health_state("something else") == "unknown"


class TestDeviceHealth:
    def test_online_healthy(self):
        d = device_health(dev("o1top", alias="ushift-1", health="healthy", **{"microshift-version": "5.0.0"}))
        assert d["device"] == "ushift-1"
        assert d["name"] == "o1top"
        assert d["fleet"] == "lab"
        assert d["state"] == "healthy"
        assert d["microshift_health"] == "healthy"
        assert d["microshift_version"] == "5.0.0"
        assert d["microshift_service"] == "active/running"
        assert d["reporting"] is True
        assert "last known" not in d["freshness"]

    def test_stopped_service_on_online_device(self):
        d = device_health(dev("o1top", health="down:service-inactive", service=("inactive", "dead")))
        assert d["state"] == "down"
        assert d["microshift_service"] == "inactive/dead"
        assert d["device_status"] == "Online"  # FC itself still says Online

    def test_offline_device_gives_last_known_value(self):
        d = device_health(dev("eh5t", alias="ushift-3", health="healthy", summary="Unknown"))
        assert d["reporting"] is False
        assert d["state"] == "healthy"
        assert "last known" in d["freshness"]

    def test_no_custom_info(self):
        d = device_health(dev("x", service=None))
        assert d["state"] == "no-data"
        assert d["microshift_health"] is None
        assert d["microshift_service"] is None

    def test_cites_sources(self):
        d = device_health(dev("x", health="healthy"))
        assert "status.systemInfo.customInfo.microshift-health" in d["sources"]["microshift_health"]
        assert "status.systemd" in d["sources"]["microshift_service"]


class TestFleetHealth:
    def test_all_devices_and_counts(self):
        client = Mock()
        client.query_devices.return_value = [
            dev("a", health="healthy"),
            dev("b", health="down:service-inactive"),
            dev("c", health="healthy", summary="Unknown"),
        ]
        r = fleet_health(client)
        client.query_devices.assert_called_once_with(label_selector="", field_selector="")
        assert r["counts"] == {"healthy": 2, "down": 1}
        assert r["not_reporting"] == ["c"]
        assert [d["name"] for d in r["devices"]] == ["b", "c", "a"]  # problems first

    def test_fleet_filter(self):
        client = Mock()
        client.query_devices.return_value = []
        fleet_health(client, fleet="canary")
        client.query_devices.assert_called_once_with(label_selector="fleet=canary", field_selector="")

    def test_only_unhealthy_uses_label_and_adds_offline_devices(self):
        client = Mock()
        down = dev("b", health="down:service-inactive")
        offline = dev("c", health="healthy", summary="Unknown")
        client.query_devices.side_effect = [[down], [offline, down]]
        r = fleet_health(client, fleet="lab", only_unhealthy=True)
        calls = client.query_devices.call_args_list
        assert calls[0].kwargs == {"label_selector": f"fleet=lab,{HEALTH_LABEL}!=healthy", "field_selector": ""}
        assert calls[1].kwargs == {"label_selector": "fleet=lab", "field_selector": "status.summary.status=Unknown"}
        assert [d["name"] for d in r["devices"]] == ["b", "c"]  # deduplicated
        assert "server-side" in r["query"]

    def test_label_name(self):
        assert microshift.HEALTH_LABEL == "custominfo.flightctl.io/microshift-health"
