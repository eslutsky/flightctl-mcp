# flightctl-mcp: Flight Control 1.4 and MicroShift tools

This fork ([`eslutsky/flightctl-mcp`](https://github.com/eslutsky/flightctl-mcp), branch
[`microshift-tools`](https://github.com/eslutsky/flightctl-mcp/tree/microshift-tools)) builds on
upstream [`flightctl/flightctl-mcp`](https://github.com/flightctl/flightctl-mcp) at
[`3fbced9`](https://github.com/flightctl/flightctl-mcp/commit/3fbced9856d659d7df87ee1e943a42a1f96ee4a2).
It does three things:

1. **Works with Flight Control 1.4.** Upstream couldn't log in to a 1.4 server, and
   `run_command_on_device` overwrote the user's own `flightctl login`.
2. **Answers MicroShift questions.** Two read tools report MicroShift health and version per device
   and follow an OS update through a fleet's rollout.
3. **Changes a fleet, with guard rails.** Two opt-in write tools change a fleet's OS image or move a
   device to another fleet. They preview by default and are off unless you turn them on.

With these changes an AI client can check a MicroShift fleet, upgrade it, and follow the rollout
device by device, all through the Flight Control API.

All changes: [compare with upstream](https://github.com/flightctl/flightctl-mcp/compare/main...eslutsky:flightctl-mcp:microshift-tools).

## Tools

| Tool | Kind | What it does |
|---|---|---|
| `query_devices`, `query_fleets`, `query_events`, `query_enrollment_requests`, `query_repositories`, `query_resource_syncs` | read (upstream) | List Flight Control resources, with label and field selectors |
| `run_command_on_device` | device command (upstream, reworked) | Runs a shell command on a device through `flightctl console` |
| `microshift_fleet_health` | read (new) | MicroShift health, version, service state, last greenboot fallback and last restore, per device |
| `microshift_upgrade_state` | read (new) | Booted vs. target image and an update phase per device, plus the fleet's rollout progress |
| `set_fleet_os_image` | write (new, opt-in) | Points a fleet at a new OS image, which updates its devices |
| `assign_device_to_fleet` | write (new, opt-in) | Moves a device to another fleet by changing its `fleet` label |

## 1. Flight Control 1.4 compatibility

| Change | Why | Commit |
|---|---|---|
| Reads the 1.4 `client.yaml`: `service.certificate-authority-data`, `organization`, and the embedded auth provider (`issuer`, `clientId`, `clientSecret`, `ca-file`), plus the refresh token and the CLI's cached access token. The old layout still works. | `flightctl login` 1.4 writes a different file, so upstream found no server or token | [`48ffb83`](https://github.com/eslutsky/flightctl-mcp/commit/48ffb83) |
| Finds the token endpoint with OIDC discovery (`{issuer}/.well-known/openid-configuration`), with the Keycloak URL as a fallback. Starts from the CLI's cached access token, keeps the rotated refresh token, and if the refresh token is rejected, re-reads `client.yaml` once before failing with a clear hint. | Flight Control 1.4's default login is its built-in PAM issuer, not Keycloak | [`9219e37`](https://github.com/eslutsky/flightctl-mcp/commit/9219e37) |
| A failed discovery is no longer cached; the next call tries again. | A timeout while the server was starting stuck the process on the wrong URL until restart | [`3275999`](https://github.com/eslutsky/flightctl-mcp/commit/3275999) |
| Sends `org_id` on API calls; adds `get_device` and device lookup by alias (`ushift-1`). | Needed for organizations in 1.4; lets users name devices the way they see them | [`e678ff0`](https://github.com/eslutsky/flightctl-mcp/commit/e678ff0) |
| `run_command_on_device` logs in to its own CLI config dir (`~/.config/flightctl-mcp`, or `FLIGHTCTL_MCP_CONSOLE_DIR`) with a credentials file instead of a token on the command line. It runs `flightctl console device/<name> --notty -- sh -c <cmd>`, accepts aliases, refuses offline devices, returns the exit code with stdout and stderr, caps output at 64 KiB, and times out after 60 s. `cli.py` no longer writes to stdout. | Upstream ran `flightctl login --token`, which overwrote `~/.config/flightctl` and put the token in the process list. Anything written to stdout corrupts the stdio MCP transport. | [`c3b7aa1`](https://github.com/eslutsky/flightctl-mcp/commit/c3b7aa1) |
| Pins `mcp<2`. | `mcp` 2.x removed `mcp.server.fastmcp`, so a fresh install failed at startup | [`e497fa5`](https://github.com/eslutsky/flightctl-mcp/commit/e497fa5) |
| Child processes get `stdin=/dev/null`. The console logs in before every command, with a uniquely named 0600 credentials file that is always deleted. Token responses are checked. Device names `.`, `..` and empty are rejected. | Stops the MCP stream from leaking into a device shell. Several server processes, one per client session, share the console config, so a cached login can go stale. | [`59d8121`](https://github.com/eslutsky/flightctl-mcp/commit/59d8121) |
| Docs and `.gitignore`. | | [`fe5c42c`](https://github.com/eslutsky/flightctl-mcp/commit/fe5c42c), [`dbeb8a4`](https://github.com/eslutsky/flightctl-mcp/commit/dbeb8a4) |

## 2. MicroShift read tools ([`microshift.py`](microshift.py))

### `microshift_fleet_health(fleet="", only_unhealthy=False)`

Added in [`feb0daa`](https://github.com/eslutsky/flightctl-mcp/commit/feb0daa).

Flight Control's device status doesn't reflect MicroShift: with `microshift.service` stopped, the
device stays `Online` and no event is raised. This tool reads the MicroShift data instead:

- `status.systemInfo.customInfo`, filled in by a custom-info script on the device that runs
  `microshift healthcheck` about every 60 s: `microshift-health`, `microshift-version`,
  `greenboot-last-fallback`, `microshift-last-restore`
- `status.systemd` for `microshift.service`

Devices that stopped reporting (`summary.status=Unknown`) are marked, and their values are labelled
as last known. `only_unhealthy` filters on the server with the label
`custominfo.flightctl.io/microshift-health`, which Flight Control copies from custom info. It also
includes devices that aren't reporting, because their last value may still say healthy.

### `microshift_upgrade_state(fleet="")`

Added in [`7934adc`](https://github.com/eslutsky/flightctl-mcp/commit/7934adc), then refined.

Per device: booted image, target image, an update phase, the agent's message, config versions, the
staged image and the MicroShift custom-info values. The phases:

| Phase | Meaning |
|---|---|
| `up-to-date` | Booted image is the target |
| `updating` | The agent is downloading or applying the update |
| `held-by-update-policy` | The fleet's update schedule is holding the device |
| `pending` | A new target the agent hasn't picked up yet ([`04ae952`](https://github.com/eslutsky/flightctl-mcp/commit/04ae952)) |
| `out-of-date` | The device is on another image and isn't updating |
| `waiting-for-rollout` | The fleet's rollout hasn't reached this device yet ([`d8b9c6c`](https://github.com/eslutsky/flightctl-mcp/commit/d8b9c6c)) |

- [`b6d8a5c`](https://github.com/eslutsky/flightctl-mcp/commit/b6d8a5c): a device whose agent shows
  download progress is reported as updating, not held.
- [`d8b9c6c`](https://github.com/eslutsky/flightctl-mcp/commit/d8b9c6c): follows batched rollouts.
  A fleet with a `rolloutPolicy` updates devices batch by batch. Devices the rollout hasn't reached
  keep the old template, so they used to look up to date. They are now `waiting-for-rollout`, with
  the image they will get (`next_image`) and whether the rollout selected them. The result also has
  a `rollouts` section: the policy in words, the "Rolling out batch N" status, the devices already
  on the new template, and the last batch report.

## 3. Opt-in fleet write tools ([`fleet_ops.py`](fleet_ops.py))

Added in [`7934adc`](https://github.com/eslutsky/flightctl-mcp/commit/7934adc).

- **`set_fleet_os_image(fleet, image, apply=False)`** changes the fleet template's OS image. Every
  device in the fleet downloads it and reboots into it, following the fleet's rollout and update
  policies. If the new image fails its health checks, including MicroShift's, greenboot rolls the
  device back. The preview shows the current and new image, the devices affected, any update policy
  that delays it, and how the rollout will run ([`d8b9c6c`](https://github.com/eslutsky/flightctl-mcp/commit/d8b9c6c)).
- **`assign_device_to_fleet(device, fleet, apply=False)`** changes a device's `fleet` label, for
  example to update one canary device first. The preview shows the current and new fleet, the image
  each one targets, the booted image, and whether the OS will change
  ([`e4c98b4`](https://github.com/eslutsky/flightctl-mcp/commit/e4c98b4)).

Guard rails:

- **Off by default.** The tools are registered only when `FLIGHTCTL_MCP_ENABLE_WRITES=1`.
- **Preview first.** `apply=False` (the default) only reports what would change. The tool
  descriptions tell the model to show the preview and wait for the user before calling with
  `apply=True`.
- **No lost updates.** Each change is a JSON patch that starts with a `test` of the value read for
  the preview, so a fleet or device that changed in between is rejected.
- **Allowed images only.** An image must start with a prefix in
  `FLIGHTCTL_MCP_ALLOWED_IMAGE_PREFIXES` (comma-separated), or else be in the fleet's current
  registry.
- **Other settings are kept.** Only the image or the label changes; config, systemd and policies
  stay as they are.

## Configuration

| Variable | Default | Used for |
|---|---|---|
| `FLIGHTCTL_MCP_ENABLE_WRITES` | unset | `1` registers the write tools |
| `FLIGHTCTL_MCP_ALLOWED_IMAGE_PREFIXES` | unset (the fleet's current registry) | Images the write tools accept |
| `FLIGHTCTL_MCP_CONSOLE_DIR` | `~/.config/flightctl-mcp` | Private CLI config for `run_command_on_device` |
| `MCP_TRANSPORT` | `stdio` | `stdio`, `sse` or `streamable-http` |

Authentication comes from the `client.yaml` that `flightctl login` writes, as upstream.

## Tests

```bash
python -m pytest -q test_fc14_compat.py test_fleet_ops.py test_microshift_tools.py test_flightctl_mcp.py
# 113 passed, 2 skipped
```

- [`test_fc14_compat.py`](test_fc14_compat.py): `client.yaml` layouts, OIDC discovery, token
  refresh, the console wrapper.
- [`test_microshift_tools.py`](test_microshift_tools.py): health states, update phases, rollouts.
- [`test_fleet_ops.py`](test_fleet_ops.py): previews, the JSON-patch test, the image allow-list,
  the opt-in switch.

The read tools and the write tools were also checked against a live Flight Control 1.4.1 server
with three MicroShift devices, including a full 4.22 → 5.0 rollout in batches of one.
