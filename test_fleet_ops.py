"""Tests for the fleet write tools (fleet_ops.py) and microshift_upgrade_state (microshift.py)."""

from unittest.mock import Mock, patch

import pytest
import requests

import fleet_ops
from fleet_ops import assign_device_to_fleet, set_fleet_os_image
from microshift import upgrade_state
from resource_queries import APIError, Configuration, FlightControlClient, FlightControlError

REG = "registry.lab.local:5000/microshift-fc"


def fleet(name, image, version="v3"):
    return {
        "metadata": {"name": name, "annotations": {"fleet-controller/templateVersion": version}},
        "spec": {
            "selector": {"matchLabels": {"fleet": name}},
            "template": {"spec": {"os": {"image": image}, "config": [{"name": "microshift-custom-info"}]}},
        },
    }


def device(name, alias, fleet_name, booted, desired=None, updated="UpToDate", summary="Online", custom=None,
           rendered="5", applied="5", updating=None):
    conds = []
    if updating:
        conds.append({"type": "Updating", "status": "True", "reason": updating[0], "message": updating[1]})
    return {
        "metadata": {
            "name": name,
            "labels": {"alias": alias, "fleet": fleet_name},
            "owner": f"Fleet/{fleet_name}",
            "annotations": {"device-controller/renderedVersion": rendered},
        },
        "spec": {"os": {"image": desired or booted}},
        "status": {
            "os": {"image": booted, "imageDigest": "sha256:abc"},
            "updated": {"status": updated, "info": updating[1] if updating else ""},
            "summary": {"status": summary},
            "config": {"renderedVersion": applied},
            "conditions": conds,
            "systemInfo": {"customInfo": custom or {}},
        },
    }


def client_with(fleets=(), devices=()):
    c = Mock()
    fl = {f["metadata"]["name"]: f for f in fleets}
    c.get_fleet.side_effect = lambda n: fl.get(n)
    c.resolve_device.side_effect = lambda n: next(
        d for d in devices if n in (d["metadata"]["name"], d["metadata"]["labels"]["alias"])
    )

    def qd(label_selector="", field_selector="", limit=1000):
        if label_selector.startswith("fleet="):
            want = label_selector.split("=", 1)[1]
            return [d for d in devices if d["metadata"]["labels"]["fleet"] == want]
        return list(devices)

    c.query_devices.side_effect = qd
    c.query_fleets.return_value = list(fleets)
    c.patch_resource.side_effect = lambda kind, name, ops: {"metadata": {"name": name}}
    return c


class TestSetFleetOsImage:
    def test_preview_by_default_changes_nothing(self):
        c = client_with([fleet("canary", f"{REG}:v2")], [device("eh5t", "ushift-3", "canary", f"{REG}:v2")])
        r = set_fleet_os_image(c, "canary", f"{REG}:v3")
        assert r["applied"] is False
        assert r["current_image"] == f"{REG}:v2"
        assert r["new_image"] == f"{REG}:v3"
        assert r["devices"] == ["ushift-3"]
        c.patch_resource.assert_not_called()

    def test_apply_patches_with_a_test_of_the_current_image(self):
        c = client_with([fleet("canary", f"{REG}:v2")], [device("eh5t", "ushift-3", "canary", f"{REG}:v2")])
        r = set_fleet_os_image(c, "canary", f"{REG}:v3", apply=True)
        assert r["applied"] is True
        c.patch_resource.assert_called_once_with(
            "fleets",
            "canary",
            [
                {"op": "test", "path": "/spec/template/spec/os/image", "value": f"{REG}:v2"},
                {"op": "replace", "path": "/spec/template/spec/os/image", "value": f"{REG}:v3"},
            ],
        )

    def test_unknown_fleet(self):
        with pytest.raises(FlightControlError, match="No fleet named 'nope'"):
            set_fleet_os_image(client_with(), "nope", f"{REG}:v3")

    def test_other_registry_is_refused(self):
        c = client_with([fleet("canary", f"{REG}:v2")])
        with pytest.raises(FlightControlError, match="registry"):
            set_fleet_os_image(c, "canary", "quay.io/evil/os:latest", apply=True)
        c.patch_resource.assert_not_called()

    def test_allowed_prefixes_from_env(self, monkeypatch):
        monkeypatch.setenv("FLIGHTCTL_MCP_ALLOWED_IMAGE_PREFIXES", "quay.io/good/, registry.lab.local:5000/")
        c = client_with([fleet("canary", f"{REG}:v2")])
        assert set_fleet_os_image(c, "canary", "quay.io/good/os:1")["new_image"] == "quay.io/good/os:1"
        with pytest.raises(FlightControlError, match="allowed"):
            set_fleet_os_image(c, "canary", "quay.io/evil/os:1")

    @pytest.mark.parametrize("bad", ["", " ", f"{REG}:v3 --x", f"{REG}", "registry.lab.local:5000/x:v1\n"])
    def test_malformed_image(self, bad):
        c = client_with([fleet("canary", f"{REG}:v2")])
        with pytest.raises(FlightControlError, match="image"):
            set_fleet_os_image(c, "canary", bad)

    def test_same_image_is_a_no_op(self):
        c = client_with([fleet("canary", f"{REG}:v2")])
        r = set_fleet_os_image(c, "canary", f"{REG}:v2", apply=True)
        assert r["applied"] is False
        assert "already" in r["message"]
        c.patch_resource.assert_not_called()

    def test_held_by_update_policy_is_reported(self):
        f = fleet("staged", f"{REG}:v2")
        f["spec"]["template"]["spec"]["updatePolicy"] = {"updateSchedule": {"at": "0 0 1 1 *"}}
        r = set_fleet_os_image(client_with([f]), "staged", f"{REG}:v3")
        assert "updatePolicy" in r["warnings"][0]


class TestAssignDeviceToFleet:
    def test_preview_shows_image_change(self):
        c = client_with(
            [fleet("lab", f"{REG}:v2"), fleet("canary", f"{REG}:ms422")],
            [device("o1top", "ushift-1", "lab", f"{REG}:v2")],
        )
        r = assign_device_to_fleet(c, "ushift-1", "canary")
        assert r["applied"] is False
        assert r["current_fleet"] == "lab"
        assert r["booted_image"] == f"{REG}:v2"
        assert r["target_image"] == f"{REG}:ms422"
        assert r["current_fleet_image"] == f"{REG}:v2"
        assert r["os_change"] is True
        c.patch_resource.assert_not_called()

    def test_apply_replaces_the_fleet_label(self):
        c = client_with(
            [fleet("lab", f"{REG}:v2"), fleet("canary", f"{REG}:v2")],
            [device("o1top", "ushift-1", "lab", f"{REG}:v2")],
        )
        r = assign_device_to_fleet(c, "ushift-1", "canary", apply=True)
        assert r["applied"] is True
        assert r["os_change"] is False
        c.patch_resource.assert_called_once_with(
            "devices",
            "o1top",
            [
                {"op": "test", "path": "/metadata/labels/fleet", "value": "lab"},
                {"op": "replace", "path": "/metadata/labels/fleet", "value": "canary"},
            ],
        )

    def test_unknown_fleet(self):
        c = client_with([fleet("lab", f"{REG}:v2")], [device("o1top", "ushift-1", "lab", f"{REG}:v2")])
        with pytest.raises(FlightControlError, match="No fleet named 'x'"):
            assign_device_to_fleet(c, "ushift-1", "x", apply=True)

    def test_fleet_selecting_on_other_labels_is_refused(self):
        f = fleet("odd", f"{REG}:v2")
        f["spec"]["selector"]["matchLabels"] = {"site": "a"}
        c = client_with([fleet("lab", f"{REG}:v2"), f], [device("o1top", "ushift-1", "lab", f"{REG}:v2")])
        with pytest.raises(FlightControlError, match="selector"):
            assign_device_to_fleet(c, "ushift-1", "odd")

    def test_already_in_fleet(self):
        c = client_with([fleet("lab", f"{REG}:v2")], [device("o1top", "ushift-1", "lab", f"{REG}:v2")])
        r = assign_device_to_fleet(c, "ushift-1", "lab", apply=True)
        assert r["applied"] is False
        c.patch_resource.assert_not_called()


class TestUpgradeState:
    def test_up_to_date(self):
        c = client_with([fleet("lab", f"{REG}:v2")], [device("o1top", "ushift-1", "lab", f"{REG}:v2",
                                                              custom={"microshift-version": "5.0.0",
                                                                      "microshift-health": "healthy",
                                                                      "os-staged": "none"})])
        r = upgrade_state(c)
        d = r["devices"][0]
        assert d["device"] == "ushift-1"
        assert d["phase"] == "up-to-date"
        assert d["booted_image"] == f"{REG}:v2"
        assert d["target_image"] == f"{REG}:v2"
        assert d["microshift_version"] == "5.0.0"
        assert r["fleets"]["lab"] == f"{REG}:v2"

    def test_updating_and_held(self):
        held = device("tpv9", "ushift-2", "staged", f"{REG}:v2", desired=f"{REG}:v3", updated="Updating",
                      rendered="10", applied="9", custom={"os-staged": "downloaded:microshift-fc:v3"},
                      updating=("ApplyingUpdate", "While Preparing: update policy failed: precondition not met"))
        r = upgrade_state(client_with([fleet("staged", f"{REG}:v3")], [held]))
        d = r["devices"][0]
        assert d["phase"] == "held-by-update-policy"
        assert d["update_reason"] == "ApplyingUpdate"
        assert d["os_staged"] == "downloaded:microshift-fc:v3"
        assert d["config_version"] == {"desired": "10", "applied": "9"}

    def test_held_while_message_shows_download_progress(self):
        d = device("tpv9", "ushift-2", "staged", f"{REG}:v2", desired=f"{REG}:v3", updated="Updating",
                   custom={"os-staged": "downloaded:microshift-fc:v3"}, updating=("ApplyingUpdate", "Downloading 1/1"))
        d["spec"]["updatePolicy"] = {"updateSchedule": {"at": "0 0 1 1 *"}}
        assert upgrade_state(client_with([fleet("staged", f"{REG}:v3")], [d]))["devices"][0]["phase"] == "held-by-update-policy"

    def test_rolled_back(self):
        rb = device("eh5t", "ushift-3", "canary", f"{REG}:v1", desired=f"{REG}:v2-broken", updated="OutOfDate",
                    updating=None, custom={"greenboot-last-fallback": "2026-11-30T11:33:56Z from:microshift-fc:v2-broken"})
        rb["status"]["updated"]["info"] = "Device could not be updated to the fleet's latest device spec: Failed"
        d = upgrade_state(client_with([fleet("canary", f"{REG}:v2-broken")], [rb]))["devices"][0]
        assert d["phase"] == "out-of-date"
        assert d["greenboot_last_fallback"].startswith("2026-11-30")

    def test_just_changed_target_is_pending(self):
        d = device("eh5t", "ushift-3", "canary", f"{REG}:v2", desired=f"{REG}:ms422", updated="OutOfDate")
        d["status"]["updated"]["info"] = "Device has not yet been scheduled for update to the fleet's latest spec."
        assert upgrade_state(client_with([fleet("canary", f"{REG}:ms422")], [d]))["devices"][0]["phase"] == "pending"

    def test_offline_device_says_last_known(self):
        off = device("eh5t", "ushift-3", "canary", f"{REG}:v2", summary="Unknown")
        d = upgrade_state(client_with([fleet("canary", f"{REG}:v2")], [off]))["devices"][0]
        assert d["reporting"] is False
        assert "last known" in d["freshness"]

    def test_fleet_filter(self):
        c = client_with([fleet("lab", f"{REG}:v2"), fleet("canary", f"{REG}:v2")],
                        [device("a", "ushift-1", "lab", f"{REG}:v2"), device("b", "ushift-3", "canary", f"{REG}:v2")])
        r = upgrade_state(c, fleet="canary")
        assert [d["device"] for d in r["devices"]] == ["ushift-3"]


class TestPatchResource:
    def make(self):
        cfg = Mock(spec=Configuration)
        cfg.api_base_url = "https://fc:3443"
        cfg.organization = "org1"
        cfg.get_ssl_verify.return_value = False
        c = FlightControlClient.__new__(FlightControlClient)
        c.config = cfg
        c.logger = Mock()
        c._get_access_token = Mock(return_value="tok")
        return c

    def test_sends_json_patch(self):
        c = self.make()
        resp = Mock(status_code=200)
        resp.json.return_value = {"ok": 1}
        with patch("resource_queries.requests.patch", return_value=resp) as p:
            assert c.patch_resource("fleets", "canary", [{"op": "test", "path": "/a", "value": 1}]) == {"ok": 1}
        args, kw = p.call_args
        assert args[0] == "https://fc:3443/api/v1/fleets/canary"
        assert kw["headers"]["Content-Type"] == "application/json-patch+json"
        assert kw["params"] == {"org_id": "org1"}

    def test_failed_test_op_is_a_conflict(self):
        c = self.make()
        resp = Mock(status_code=400, text='{"message":"failed to apply JSON patch: testing value ... test failed"}')
        resp.raise_for_status.side_effect = requests.exceptions.HTTPError()
        with patch("resource_queries.requests.patch", return_value=resp):
            with pytest.raises(APIError, match="changed since it was read"):
                c.patch_resource("fleets", "canary", [])

    def test_unknown_kind(self):
        with pytest.raises(ValueError):
            self.make().patch_resource("secrets", "x", [])


def test_writes_enabled_flag(monkeypatch):
    monkeypatch.delenv("FLIGHTCTL_MCP_ENABLE_WRITES", raising=False)
    assert fleet_ops.writes_enabled() is False
    monkeypatch.setenv("FLIGHTCTL_MCP_ENABLE_WRITES", "1")
    assert fleet_ops.writes_enabled() is True


def rollout_fleet(name, image, version, active=None, report=None):
    f = fleet(name, image, version)
    f["spec"]["rolloutPolicy"] = {
        "deviceSelection": {"strategy": "BatchSequence", "sequence": [{"limit": 1}, {"limit": 1}, {"limit": 1}]},
        "successThreshold": "100%",
        "defaultUpdateTimeout": "30m",
    }
    f["metadata"]["annotations"]["fleet-controller/rolloutApprovalMethod"] = "automatic"
    if report:
        f["metadata"]["annotations"]["fleet-controller/lastBatchCompletionReport"] = report
    f["status"] = {"conditions": []}
    if active:
        f["status"]["conditions"].append(
            {"type": "RolloutInProgress", "status": "True", "reason": "Active", "message": active}
        )
    return f


def at_template(d, version, selected=False):
    d["metadata"]["annotations"]["fleet-controller/templateVersion"] = version
    if selected:
        d["metadata"]["annotations"]["fleet-controller/selectedForRollout"] = ""
    return d


class TestRollout:
    OLD, NEW = "registry.lab.local:5000/microshift:v4.22", "registry.lab.local:5000/microshift:v5.0"

    def state(self):
        f = rollout_fleet("lab", self.NEW, "v8", active="Rolling out batch 2")
        done = at_template(device("d1", "ushift-1", "lab", self.NEW), "v8", selected=True)
        busy = at_template(
            device("d2", "ushift-2", "lab", self.OLD, desired=self.NEW, updated="Updating",
                   updating=("Preparing", "0/1 images complete")), "v8", selected=True)
        wait = at_template(
            device("d3", "ushift-3", "lab", self.OLD, updated="OutOfDate"), "v7")
        wait["status"]["updated"]["info"] = "Device has not yet been scheduled for update to the fleet's latest spec."
        return upgrade_state(client_with([f], [done, busy, wait]))

    def test_unreached_device_is_waiting_for_rollout(self):
        rows = {r["device"]: r for r in self.state()["devices"]}
        w = rows["ushift-3"]
        assert w["phase"] == "waiting-for-rollout"
        assert w["next_image"] == self.NEW and w["target_image"] == self.OLD
        assert w["selected_for_rollout"] is False
        assert rows["ushift-2"]["phase"] == "updating" and rows["ushift-2"]["selected_for_rollout"] is True
        assert rows["ushift-1"]["phase"] == "up-to-date"

    def test_rollout_summary(self):
        r = self.state()
        ro = r["rollouts"]["lab"]
        assert ro["in_progress"] is True and ro["status"] == "Rolling out batch 2"
        assert ro["devices_on_new_template"] == "1/3"
        assert "1, 1, 1" in ro["policy"] and "100%" in ro["policy"]
        assert r["fleets"]["lab"] == self.NEW
        assert [d["device"] for d in r["devices"]] == ["ushift-2", "ushift-3", "ushift-1"]

    def test_batch_report_is_parsed(self):
        f = rollout_fleet("lab", self.NEW, "v8", report='{"batchName": "batch 1", "successPercentage": 100}')
        ro = upgrade_state(client_with([f], []))["rollouts"]["lab"]
        assert ro["last_batch_report"]["successPercentage"] == 100
        assert ro["in_progress"] is False and ro["status"] == "no rollout in progress"

    def test_fleet_without_policy_has_no_rollout(self):
        d = at_template(device("d1", "ushift-1", "lab", self.OLD), "v6")
        r = upgrade_state(client_with([fleet("lab", self.NEW, "v7")], [d]))
        assert r["rollouts"] == {}
        assert r["devices"][0]["phase"] == "up-to-date"  # no policy: template lag is not reinterpreted
        assert "selected_for_rollout" not in r["devices"][0]


def test_set_image_preview_describes_rollout():
    f = rollout_fleet("lab", TestRollout.OLD, "v7")
    r = set_fleet_os_image(client_with([f], []), "lab", TestRollout.NEW)
    assert "batches of 1, 1, 1" in r["rollout"] and "batches of 1, 1, 1" in r["message"]
    assert not r["applied"]
    r = set_fleet_os_image(client_with([fleet("lab", TestRollout.OLD)], []), "lab", TestRollout.NEW)
    assert "at once" in r["rollout"]
