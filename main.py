import os
from typing import List, Dict, Any, Literal
from mcp.server.fastmcp import FastMCP
from resource_queries import FlightControlClient, Configuration, setup_logging
from cli import FlightctlCLI
from microshift import fleet_health, upgrade_state
import fleet_ops

# Initialize logging first (before any other components)
setup_logging()

mcp = FastMCP("mcp-server")

# Global variables for lazy initialization
_client = None
_cli = None


def get_client():
    """Get or create the FlightControlClient instance."""
    global _client
    if _client is None:
        config = Configuration()
        _client = FlightControlClient(config)
    return _client


def get_cli():
    """Get or create the FlightctlCLI instance."""
    global _cli
    if _cli is None:
        config = Configuration()
        _cli = FlightctlCLI(config.api_base_url)  # type: ignore
        _cli.download()
    return _cli


@mcp.tool()
async def query_devices(
    label_selector: str = "",
    field_selector: str = "",
    limit: int = 1000,
) -> List[Dict[str, Any]]:
    """
    Query Flight Control for devices using label and field selectors.

    Label Selectors:
        Label selectors filter resources based on metadata labels. They support:
        - '=': Exact match (e.g., "env=prod")
        - '!=': Not equal (e.g., "tier!=frontend")
        - 'in (...)': Value is in a list (e.g., "region in (us, eu)")

    Field Selectors:
        Field selectors filter based on resource attributes and support the following fields for Devices:
        - metadata.alias
        - metadata.creationTimestamp
        - metadata.name
        - metadata.nameOrAlias
        - metadata.owner
        - status.applicationsSummary.status
        - status.lastSeen
        - status.lifecycle.status
        - status.summary.status
        - status.updated.status

        Supported operators:
        - Existence:        <field>, !<field>
        - Equality:         =, ==, !=
        - Comparison:       >, >=, <, <=
        - Set-based:        in (...), notin (...)
        - Containment:      contains, notcontains

        Operator Support by Field Type:
        - **String**:     =, ==, !=, in, notin, contains, notcontains, exists, !exists
        - **Timestamp**:  =, ==, !=, >, >=, <, <=, in, notin, exists, !exists
        - **Number**:     =, ==, !=, >, >=, <, <=, in, notin, exists, !exists
        - **Boolean**:    =, ==, !=, in, notin, exists, !exists
        - **Array**:      contains, notcontains, in, notin, exists, !exists

    Args:
        label_selector (str): Label selector string, e.g., "location=lab"
        field_selector (str): Field selector string, e.g., "status.lifecycle.status=Active"
        limit (int): Maximum number of results to return. Pagination is automatic.

    Returns:
        List[Dict]: A list of full Device resource dictionaries in Flight Control API format.
        Each dictionary contains:
            - apiVersion (str): API version of the resource (e.g., "v1").
            - kind (str): Resource kind (e.g., "Device").
            - metadata (dict): Standard Kubernetes-style metadata, including:
                - name (str): Name of the device.
                - labels (dict): Key-value labels assigned to the device.
                - owner (str): Owning resource (e.g., "Fleet/core").
                - creationTimestamp (str): Creation time (RFC 3339).
                - annotations, generation, deletionTimestamp, etc.
            - spec (dict): Desired state configuration of the device, including:
                - applications, config, os, systemd, resources, updatePolicy, etc.
            - status (dict): Current state of the device as reported by the agent, including:
                - lastSeen (str): Timestamp of last heartbeat.
                - applicationsSummary.status (str)
                - lifecycle.status (str)
                - summary.status (str)
                - updated.status (str)
                - conditions, config, os, resources, systemInfo, etc.

    Raises:
        RuntimeError: If a network or HTTP error occurs while querying the MCP server.
    """
    return get_client().query_devices(label_selector=label_selector, field_selector=field_selector, limit=limit)


@mcp.tool()
async def query_fleets(label_selector: str = "", field_selector: str = "", limit: int = 1000) -> List[Dict[str, Any]]:
    """
    Query Flight Control for fleets using label and field selectors.

    Label Selectors:
        Label selectors filter resources based on metadata labels. They support:
        - '=': Exact match (e.g., "env=prod")
        - '!=': Not equal (e.g., "tier!=frontend")
        - 'in (...)': Value is in a list (e.g., "region in (us, eu)")

    Field Selectors:
        Field selectors filter based on resource attributes and support the following fields for Devices:
        - metadata.creationTimestamp
        - metadata.name
        - metadata.owner
        - spec.template.spec.os.image

        Supported operators:
        - Existence:        <field>, !<field>
        - Equality:         =, ==, !=
        - Comparison:       >, >=, <, <=
        - Set-based:        in (...), notin (...)
        - Containment:      contains, notcontains

        Operator Support by Field Type:
        - **String**:     =, ==, !=, in, notin, contains, notcontains, exists, !exists
        - **Timestamp**:  =, ==, !=, >, >=, <, <=, in, notin, exists, !exists
        - **Number**:     =, ==, !=, >, >=, <, <=, in, notin, exists, !exists
        - **Boolean**:    =, ==, !=, in, notin, exists, !exists
        - **Array**:      contains, notcontains, in, notin, exists, !exists

    Args:
        label_selector (str): Label selector string, e.g., "location=lab"
        field_selector (str): Field selector string, e.g., "status.lifecycle.status=Active"
        limit (int): Maximum number of results to return. Pagination is automatic.

    Returns:
        List[Dict]: A list of full Fleet resource dictionaries in Flight Control API format.
        Each dictionary contains:
            - apiVersion (str): API version of the resource (e.g., "v1").
            - kind (str): Resource kind (e.g., "Fleet").
            - metadata (dict): Standard Kubernetes-style metadata, including:
                - name (str): Name of the fleet.
                - labels (dict): Key-value labels for targeting devices.
                - owner (str): Owning resource in "kind/name" format.
                - creationTimestamp (str): When the fleet was created (RFC 3339).
                - annotations, generation, resourceVersion, etc.
            - spec (dict): Desired state of the fleet, including:
                - rolloutPolicy (dict): Configuration for device rollout behavior.
                - selector (dict): Label selector for identifying devices.
                - template (dict): Desired metadata and spec to apply to devices.
            - status (dict, optional): Reported status of the fleet, including:
                - conditions (list): Condition objects indicating current status.
                - devicesSummary (dict): Aggregated health/status of member devices.
                - rollout (dict): Current status of any ongoing rollout operation.

    Raises:
        RuntimeError: If a network or HTTP error occurs while querying the MCP server.
    """
    return get_client().query_fleets(label_selector=label_selector, field_selector=field_selector, limit=limit)


@mcp.tool()
async def query_events(field_selector: str = "", limit: int = 1000) -> List[Dict[str, Any]]:
    """
    Query Flight Control for events using field selectors.

    Field Selectors:
        Field selectors filter based on resource attributes and support the following fields for Devices:
        - actor
        - involvedObject.kind
        - involvedObject.name
        - metadata.creationTimestamp
        - metadata.name
        - metadata.owner
        - reason
        - type

        Supported operators:
        - Existence:        <field>, !<field>
        - Equality:         =, ==, !=
        - Comparison:       >, >=, <, <=
        - Set-based:        in (...), notin (...)
        - Containment:      contains, notcontains

        Operator Support by Field Type:
        - **String**:     =, ==, !=, in, notin, contains, notcontains, exists, !exists
        - **Timestamp**:  =, ==, !=, >, >=, <, <=, in, notin, exists, !exists
        - **Number**:     =, ==, !=, >, >=, <, <=, in, notin, exists, !exists
        - **Boolean**:    =, ==, !=, in, notin, exists, !exists
        - **Array**:      contains, notcontains, in, notin, exists, !exists

    Args:
        field_selector (str): Field selector string, e.g., "status.lifecycle.status=Active"
        limit (int): Maximum number of results to return. Pagination is automatic.

    Returns:
        List[Dict]: A list of Event resource dictionaries in Flight Control API format.
        Each dictionary contains:
            - apiVersion (str): API version of the event resource (e.g., "v1").
            - kind (str): Resource kind (always "Event").
            - metadata (dict): Standard metadata fields, including:
                - name (str): Unique name of the event.
                - creationTimestamp (str): Timestamp when the event occurred.
                - labels, annotations, etc.
            - involvedObject (dict): Reference to the resource this event is about:
                - kind (str): Resource kind (e.g., "Device", "Fleet", etc.).
                - name (str): Resource name.
            - actor (str): The entity that triggered the event (e.g., "user:alice", "service:syncer").
            - type (str): The event type ("Normal" or "Warning").
            - reason (str): Machine-readable reason for the event (e.g., "DeviceUpdated").
            - message (str): Human-readable message describing what happened.
            - source (dict): The component that generated the event (e.g., "fleet-controller").
            - details (dict, optional): Structured event-specific details based on the event reason/type.

    Raises:
        RuntimeError: If a network or HTTP error occurs while querying the MCP server.
    """
    return get_client().query_events(field_selector=field_selector, limit=limit)


@mcp.tool()
async def query_enrollment_requests(
    label_selector: str = "", field_selector: str = "", limit: int = 1000
) -> List[Dict[str, Any]]:
    """
    Query Flight Control for enrollment requests using label and field selectors.

    Label Selectors:
        Label selectors filter resources based on metadata labels. They support:
        - '=': Exact match (e.g., "env=prod")
        - '!=': Not equal (e.g., "tier!=frontend")
        - 'in (...)': Value is in a list (e.g., "region in (us, eu)")

    Field Selectors:
        Field selectors filter based on resource attributes and support the following fields for Devices:
        - metadata.creationTimestamp
        - metadata.name
        - metadata.owner
        - status.approval.approved
        - status.certificate

        Supported operators:
        - Existence:        <field>, !<field>
        - Equality:         =, ==, !=
        - Comparison:       >, >=, <, <=
        - Set-based:        in (...), notin (...)
        - Containment:      contains, notcontains

        Operator Support by Field Type:
        - **String**:     =, ==, !=, in, notin, contains, notcontains, exists, !exists
        - **Timestamp**:  =, ==, !=, >, >=, <, <=, in, notin, exists, !exists
        - **Number**:     =, ==, !=, >, >=, <, <=, in, notin, exists, !exists
        - **Boolean**:    =, ==, !=, in, notin, exists, !exists
        - **Array**:      contains, notcontains, in, notin, exists, !exists

    Args:
        label_selector (str): Label selector string, e.g., "location=lab"
        field_selector (str): Field selector string, e.g., "status.lifecycle.status=Active"
        limit (int): Maximum number of results to return. Pagination is automatic.

    Returns:
        List[Dict]: A list of EnrollmentRequest resource dictionaries in Flight Control API format.
        Each dictionary contains:
            - apiVersion (str): API version of the resource (e.g., "v1").
            - kind (str): Resource kind (e.g., "EnrollmentRequest").
            - metadata (dict): Standard resource metadata, including:
                - name (str): Unique name of the enrollment request.
                - creationTimestamp (str): When the request was submitted.
                - labels, annotations, etc.
            - spec (dict): Desired state of the enrollment request, including:
                - csr (str): PEM-encoded certificate signing request.
                - deviceStatus (dict, optional): Status info reported by the device.
                - labels (dict, optional): Labels to apply upon approval.
            - status (dict, optional): Current status of the request, including:
                - approval (dict): Approval status details (approved flag, approver, timestamp).
                - certificate (str, optional): Signed certificate if approved.
                - conditions (list): Lifecycle or validation conditions.

    Raises:
        RuntimeError: If a network or HTTP error occurs while querying the MCP server.
    """
    return get_client().query_enrollment_requests(
        label_selector=label_selector, field_selector=field_selector, limit=limit
    )


@mcp.tool()
async def query_repositories(
    label_selector: str = "", field_selector: str = "", limit: int = 1000
) -> List[Dict[str, Any]]:
    """
    Query Flight Control for repositories using label and field selectors.

    Label Selectors:
        Label selectors filter resources based on metadata labels. They support:
        - '=': Exact match (e.g., "env=prod")
        - '!=': Not equal (e.g., "tier!=frontend")
        - 'in (...)': Value is in a list (e.g., "region in (us, eu)")

    Field Selectors:
        Field selectors filter based on resource attributes and support the following fields for Devices:
        - metadata.creationTimestamp
        - metadata.name
        - metadata.owner
        - spec.type
        - spec.url

        Supported operators:
        - Existence:        <field>, !<field>
        - Equality:         =, ==, !=
        - Comparison:       >, >=, <, <=
        - Set-based:        in (...), notin (...)
        - Containment:      contains, notcontains

        Operator Support by Field Type:
        - **String**:     =, ==, !=, in, notin, contains, notcontains, exists, !exists
        - **Timestamp**:  =, ==, !=, >, >=, <, <=, in, notin, exists, !exists
        - **Number**:     =, ==, !=, >, >=, <, <=, in, notin, exists, !exists
        - **Boolean**:    =, ==, !=, in, notin, exists, !exists
        - **Array**:      contains, notcontains, in, notin, exists, !exists

    Args:
        label_selector (str): Label selector string, e.g., "location=lab"
        field_selector (str): Field selector string, e.g., "status.lifecycle.status=Active"
        limit (int): Maximum number of results to return. Pagination is automatic.

    Returns:
        List[Dict]: A list of Repository resource dictionaries in Flight Control API format.
        Each dictionary contains:
            - apiVersion (str): API version of the resource (e.g., "v1").
            - kind (str): Resource kind (e.g., "Repository").
            - metadata (dict): Standard Kubernetes-style metadata, including:
                - name (str): Repository name.
                - creationTimestamp (str): Time the repository was created.
                - labels, annotations, etc.
            - spec (dict): Type-specific specification for the repository. The structure depends on the repository type:
                - For `http` repositories: contains `type`, `url`, `httpConfig`, and optional `validationSuffix`.
                - For `ssh` repositories: contains `type`, `url`, and `sshConfig`.
                - For `generic` repositories: contains `type` and `url`.
            - status (dict, optional): Current state of the repository, including:
                - conditions (list): Condition entries indicating health, validation results, etc.

    Raises:
        RuntimeError: If a network or HTTP error occurs while querying the MCP server.
    """
    return get_client().query_repositories(label_selector=label_selector, field_selector=field_selector, limit=limit)


@mcp.tool()
async def query_resource_syncs(
    label_selector: str = "", field_selector: str = "", limit: int = 1000
) -> List[Dict[str, Any]]:
    """
    Query Flight Control for resource syncs using label and field selectors.

    Label Selectors:
        Label selectors filter resources based on metadata labels. They support:
        - '=': Exact match (e.g., "env=prod")
        - '!=': Not equal (e.g., "tier!=frontend")
        - 'in (...)': Value is in a list (e.g., "region in (us, eu)")

    Field Selectors:
        Field selectors filter based on resource attributes and support the following fields for Devices:
        - metadata.creationTimestamp
        - metadata.name
        - metadata.owner
        - spec.repository

        Supported operators:
        - Existence:        <field>, !<field>
        - Equality:         =, ==, !=
        - Comparison:       >, >=, <, <=
        - Set-based:        in (...), notin (...)
        - Containment:      contains, notcontains

        Operator Support by Field Type:
        - **String**:     =, ==, !=, in, notin, contains, notcontains, exists, !exists
        - **Timestamp**:  =, ==, !=, >, >=, <, <=, in, notin, exists, !exists
        - **Number**:     =, ==, !=, >, >=, <, <=, in, notin, exists, !exists
        - **Boolean**:    =, ==, !=, in, notin, exists, !exists
        - **Array**:      contains, notcontains, in, notin, exists, !exists

    Args:
        label_selector (str): Label selector string, e.g., "location=lab"
        field_selector (str): Field selector string, e.g., "status.lifecycle.status=Active"
        limit (int): Maximum number of results to return. Pagination is automatic.

    Returns:
        List[Dict]: A list of ResourceSync resource dictionaries in Flight Control API format.
        Each dictionary contains:
            - apiVersion (str): API version of the resource (e.g., "v1").
            - kind (str): Resource kind (e.g., "ResourceSync").
            - metadata (dict): Standard metadata including:
                - name (str): Name of the ResourceSync object.
                - creationTimestamp (str): When the sync request was created.
                - labels, annotations, etc.
            - spec (dict): Desired source of resource definitions to sync, including:
                - repository (str): Name of the repository to sync from.
                - path (str): Path to the file or directory in the repo.
                - targetRevision (str): Git revision (branch, tag, or commit).
            - status (dict, optional): Current sync state, including:
                - conditions (list): Current status conditions (e.g., success, failure).
                - observedCommit (str, optional): Git commit that was last synced.
                - observedGeneration (int, optional): Generation that was last processed.

    Raises:
        RuntimeError: If a network or HTTP error occurs while querying the MCP server.
    """
    return get_client().query_resource_syncs(label_selector=label_selector, field_selector=field_selector, limit=limit)


@mcp.tool()
async def run_command_on_device(device_name: str, command: str) -> str:
    """
    Runs a Linux shell command on a device through the Flight Control console and returns its output.

    The command runs as `sh -c '<command>'` (pipes and quotes work) through
    `flightctl console device/<name>`, which reaches the device over its agent's outbound
    connection to Flight Control - no direct network access to the device is needed.

    Args:
        device_name (str): The device's alias (e.g. "ushift-1") or its generated name.
        command (str): The shell command to run.

    The command runs as the `flightctl-console` user, which has passwordless sudo. Use sudo for
    anything privileged, for example:
    - `sudo oc get pods -A --kubeconfig /var/lib/microshift/resources/kubeadmin/kubeconfig`
    - `sudo journalctl -u microshift -n 50 --no-pager`
    - `sudo journalctl -u flightctl-agent -n 50 --no-pager`
    - `sudo bootc status`

    Returns:
        str: stdout on success. If the command exits non-zero or writes to stderr, the result is
        "exit code: N", then "--- stdout ---" and "--- stderr ---" sections. Each stream is capped
        at 64 KiB; the command times out after 60 s.

    If the device is offline, the tool says so instead of running anything; use query_devices for
    its last-known status.
    """
    return get_client().run_console_command(get_cli().cli_path, device_name, command)


@mcp.tool()
async def microshift_fleet_health(fleet: str = "", only_unhealthy: bool = False) -> Dict[str, Any]:
    """
    MicroShift health for every device, or one fleet, in one call. Use this first for any
    question about whether MicroShift is healthy, running or down across the fleet.

    Flight Control's own device status (status.summary.status) does NOT reflect MicroShift: a
    device with MicroShift stopped still shows "Online". This tool reads the MicroShift fields
    instead:
    - state / microshift_health: from status.systemInfo.customInfo.microshift-health, which the
      device's custom-info script fills from `microshift healthcheck` about every 60 s.
      Values: "healthy"; "starting:<n>s,<ns>/<name>,..." (MicroShift up < 10 min, workloads not
      ready yet); "degraded:<ns>/<name>,..." (workloads not ready); "down:service-<state>"
      (microshift.service isn't active). ",greenboot-check-failed" is appended when greenboot's
      MicroShift check failed on this boot. "no-data" means the device has no such script.
    - microshift_service: systemd state of microshift.service as reported by the agent.
    - microshift_version, greenboot_last_fallback, last_restore: other custom-info values.
    - reporting / freshness: if the device isn't reporting (status.summary.status=Unknown), all
      values are the last ones it sent before going silent; say so in the answer.

    Args:
        fleet (str): Only devices in this fleet (label fleet=<name>). Empty for all devices.
        only_unhealthy (bool): Only devices whose MicroShift isn't healthy, plus devices that
            aren't reporting. Filtered on the server with the label
            custominfo.flightctl.io/microshift-health, which Flight Control copies from custom info.

    Returns:
        Dict with "query" (what was asked of the server), "counts" per state, "not_reporting"
        (device names), and "devices" (problems first), each with its "sources" field paths.
    """
    return fleet_health(get_client(), fleet=fleet, only_unhealthy=only_unhealthy)



@mcp.tool()
async def microshift_upgrade_state(fleet: str = "") -> Dict[str, Any]:
    """
    OS image upgrade state for every device, or one fleet: the image each device has booted vs. the
    image its fleet targets, and where the update stands. Use it to follow an upgrade or a
    rollback after changing a fleet's image.

    Per device: "phase" is one of
    - "up-to-date": booted image == target image
    - "updating": the agent is downloading, staging or rebooting into the target
    - "held-by-update-policy": the fleet's updatePolicy window isn't open yet
    - "out-of-date": the device isn't on the target and isn't updating; usually a failed update
      that greenboot rolled back (see greenboot_last_fallback for when, from which image, and why)
    - "pending": the target changed but the agent hasn't reported progress yet
    - "waiting-for-rollout": the fleet rolls out in batches and hasn't reached this device yet; it
      still runs its old image (target_image) and gets next_image when its batch starts
    Also: booted_image/booted_digest, target_image, update_info (agent message), config_version
    (desired vs. applied rendered version), os_staged (an image downloaded but not applied),
    microshift_version and microshift_health (custom-info scripts), last_restore.
    If "reporting" is false, the values are the last ones the device sent; say so.

    MicroShift supports upgrades only: going back to an older MicroShift minor version after its
    data was migrated isn't supported, so a "downgrade" means greenboot's automatic rollback
    (which restores MicroShift's pre-upgrade backup) or changing images that carry the same
    MicroShift version.

    Args:
        fleet (str): Only devices in this fleet. Empty for all devices.

    Returns:
        Dict with "fleets" (name -> target image), "rollouts" (fleets with a rolloutPolicy: the
        policy in words, whether a rollout is in progress and which batch, devices on the new
        template, the last batch report), "counts" per phase, and "devices" (in-progress and
        problem devices first). A device moves on only after the previous batch succeeded, so
        when following a rollout, report it device by device.
    """
    return upgrade_state(get_client(), fleet=fleet)


if fleet_ops.writes_enabled():

    @mcp.tool()
    async def set_fleet_os_image(fleet: str, image: str, apply: bool = False) -> Dict[str, Any]:
        """
        CHANGES THE FLEET. Sets the OS image a fleet targets, which upgrades (or moves back) every device
        in it: each device downloads the image, reboots into it, and greenboot rolls it back
        automatically if the new image's health checks (including MicroShift's) fail.

        Always call first with apply=false (the default) and show the user the preview: current and
        new image, the devices affected, and any updatePolicy that delays it. Call with apply=true only
        after the user confirms. The fleet's other settings (config, systemd, policy) are kept.
        The change is rejected if the fleet's image changed since the preview.

        MicroShift can't go back to an older minor version once its data was upgraded; pointing a
        fleet at such an image makes MicroShift fail its health check and greenboot roll the
        device back to the newer image.

        Args:
            fleet (str): Fleet name, e.g. "canary".
            image (str): Full image reference, e.g. "registry.lab.local:5000/microshift-fc:v2".
                Must be in the fleet's current registry (or an allowed prefix set on the server).
            apply (bool): false = preview only; true = make the change.
        """
        return fleet_ops.set_fleet_os_image(get_client(), fleet, image, apply=apply)

    @mcp.tool()
    async def assign_device_to_fleet(device: str, fleet: str, apply: bool = False) -> Dict[str, Any]:
        """
        CHANGES THE DEVICE. Moves a device to another fleet by changing its "fleet" label, e.g. to
        upgrade one canary device before the rest. If the new fleet targets a different OS image, the
        device downloads it and reboots.

        Always call first with apply=false (the default) and show the user the preview (current and
        new fleet, the image each fleet targets, the booted image, whether the OS changes).
        target_image is the NEW fleet's image; current_fleet_image is the old fleet's. Call with apply=true only after
        the user confirms.

        Args:
            device (str): Device alias (e.g. "ushift-3") or generated name.
            fleet (str): Target fleet name; it must select devices by the label fleet=<name>.
            apply (bool): false = preview only; true = make the change.
        """
        return fleet_ops.assign_device_to_fleet(get_client(), device, fleet, apply=apply)

if __name__ == "__main__":
    # Get transport configuration from environment variables
    transport_env = os.environ.get("MCP_TRANSPORT", "stdio")

    # Validate transport type
    if transport_env not in ["stdio", "sse", "streamable-http"]:
        transport_env = "stdio"

    transport: Literal["stdio", "sse", "streamable-http"] = transport_env  # type: ignore

    # Run the server with appropriate transport
    if transport == "stdio":
        mcp.run(transport=transport)
    else:
        # For HTTP-based transports, FastMCP will use environment variables or defaults
        # Ensure the environment variables are set for FastMCP to pick up
        if "MCP_HOST" not in os.environ:
            os.environ["MCP_HOST"] = "127.0.0.1"
        if "MCP_PORT" not in os.environ:
            os.environ["MCP_PORT"] = "8000"
        if "MCP_PATH" not in os.environ:
            os.environ["MCP_PATH"] = "/mcp"

        # Run with HTTP transport
        mcp.run(transport=transport)
