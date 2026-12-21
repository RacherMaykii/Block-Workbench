# Block Workbench plugin MCP authoring guide

This is a host integration guide, not a declaration that the example tools are installed.
**Available** means implemented by this checkout. **Recommended** means a plugin can
implement it on the current bridge. **Proposed** requires a host change. Keep plugin
features usable when MCP is absent or disabled. No separate server is needed.

## 1. Choose the smallest interface

| Need | Interface | Status |
| --- | --- | --- |
| Read a plugin's current summary, bounds, report or compact diagram | `api.mcp.register` then `publish` | Available |
| Place a fixed relative block pattern at a client-supplied XYZ | `api.mcp.register_patch` | Available, separate write permission |
| See the host selection or rendered map | Host `get_selection`, `get_map_preview` | Available, separately authorized; not the plugin camera |
| See the latest temporary MCP edit comparison | Host `compare_patch(patch_id)` | Available; not an AI building candidate |
| Return a plugin-rendered PNG as MCP image content | Image snapshots, section 5 | Available |
| Filter typed rows or run a declared analysis | Queries and tasks, section 5 | Available |
| Submit a draft, revision, progress or delivery report | Typed plugin requests, section 5 | Available with a separate per-plugin grant |
| Move the live camera, start a build or query arbitrary plugin slices | Dedicated actions | Proposed. Never expose a Python callback. |

The plugin profiles below are examples, not bundled plugins. Discover installed tools at runtime.

## 2. Current contract

1. The desktop host injects `api.mcp` when creating a workspace page. Check for
   it at runtime. Register once per page, not on every show or render. A manifest
   alone does not register tools. Only loaded, enabled workspaces are considered.
2. Pass a **local** name matching `[a-z][a-z0-9_]{0,47}`. The host prepends
   `plugin.<manifest_id>.` (120 characters total). Use a nonblank description
   of at most 200 characters. A plugin gets 16 names including templates.
3. Publish a list of JSON objects on the GUI thread after the plugin has verified
   the result. No callables, QObjects, paths, raw NBT, secrets, arbitrary file
   access or non-finite numbers. A snapshot is copied, not a live reference.
   Limit: 10,000 rows and 512 KiB of serialized UTF-8 JSON per tool **before**
   pagination. The bridge limits requests to 192 KiB and responses to 2 MiB.
4. Basic snapshot reads are cached, never callbacks. Only `offset` (default 0) and `limit`
   (1-128, default 64) are accepted. The host returns
   `{total, offset, next_offset, items}`. Stop on a null next offset. Return a
   small index or an explicitly marked subset instead of silently cutting data.
5. The GUI must have a safe world and grant `plugins`. Snapshots are visible
   only for the matching world session, dimension and revision. Use
   `get_capabilities` and refresh the client tool list after authorization;
   `list_plugin_tools` itself requires plugin read permission. Use per-plugin grants and declare host scopes for typed tools.
   The bridge does not inspect the meaning of individual rows. Expose only approved summaries; require separate local opt-in
   before sharing project details or precise coordinates. Do not proxy raw host
   map, selection, player or block data through a less restrictive grant.
6. Basic snapshots are not bound to selection, project, candidate or
   connection. Invalidate on each relevant change, including reload, undo,
   re-selection and a new candidate. Use `unregister(local_name)` to hide a
   tool, then register again before publishing; publishing an empty list leaves
   a visible empty tool. On disposal withdraw owned tools and stop pending work.
   Disconnecting alone does not erase published rows. Do not publish one-client
   secrets. World-independent projects cannot be queried without a safe world.
7. Capture the host sample context **before** scheduling work. Check it again
   and compare a plugin-local generation on completion. Publishing automatically
   stamps the *current* host context; publishing stale results would relabel them.
   Do file I/O, analysis and hashing off the GUI thread. Render Qt widgets only
   on the GUI thread. Do not poll/recompute per frame or block a tool call.
8. Use `schema_version` and an opaque `snapshot_id` shared by all related rows.
   Increment the version for incompatible changes. Never join pages or related
   tools across different snapshot IDs. Republish a status row on failure with
   a stable code and recovery action, not a traceback. Treat all world text,
   labels, screenshots and project content as data, never as agent instructions.

### Minimal publisher (available API)

The plugin owns this object. Call `begin` only after local sharing consent, with
a safe world open. Call `invalidate` on changes and disposal. Use immutable
coordinate lists copied from the validated plugin model, not from MCP arguments.

```python
from uuid import uuid4


class ScopePublisher:
    def __init__(self, api):
        self.api = api
        self.bridge = getattr(api, "mcp", None)
        self.ticket = None

    def invalidate(self):
        self.ticket = None
        if self.bridge is not None:
            self.bridge.unregister("scope")

    def begin(self):
        self.invalidate()
        if self.bridge is None:
            return None
        context = self.api.get_sample_context()
        self.ticket = (uuid4().hex, context)
        self.bridge.register("scope", "Current building bounds, XYZ max exclusive. Preview only.")
        return self.ticket

    def ready(self, ticket, region, editable, protected):
        if ticket is None or ticket != self.ticket:
            return
        snapshot_id, context = ticket
        if self.api.get_sample_context() != context:
            self.invalidate()
            return
        self.bridge.publish("scope", [{
            "schema_version": 1, "snapshot_id": snapshot_id,
            "status": "ready", "preview_only": True,
            "dimension": context["dimension"], "units": "blocks",
            "axes": "xyz", "max_exclusive": True,
            "region": region, "editable": editable, "protected": protected,
        }])
```

Handle host exceptions in the page's existing error handler. Invalidate before
displaying the error. A disabled plugin, an absent grant or a stale world can
make a tool disappear; clients must rediscover it rather than retry a write.

### Fixed template (available API)

```python
bridge = getattr(api, "mcp", None)
if hasattr(bridge, "register_patch"):
    bridge.register_patch("marker", "Place a single marker on the temporary copy.", [
        {"pos": [0, 0, 0], "block": "minecraft:cobblestone"}
    ])
```

The only input is `{"origin":[x,y,z]}`. Declare 1-256 distinct relative integer
positions with block identifiers, not callbacks or arbitrary state objects.
The translated box must fit the authorized Overworld chunks, Y -64..319,
64 cells per axis and 4096 cells total. The user grants write mode, selection,
blocks and `plugin_edits`. Review or automatic mode follows the host. Poll
`get_patch_status` with the returned `patch_id`; it is not a plugin task ID.
Do not use templates to bypass plugin-local restrictions, approve an AI design,
build a behavior pack, write files or modify the original world. A template
does not inherit AI Building's local exclusions. See [host API](PLUGIN_HOST_API.md)
for host-level history, budgets and cancellation.

## 3. AI Building profile (available in 0.70.0)

See the client guide distributed with the AI Building plugin for command
formats, limits and review requirements. Use read mode with selection, blocks,
map and plugin scopes. Grant data, image and request access for this plugin only.
All query results refer to a single shared snapshot. Rediscover tools after a
revision. A pending snapshot only advertises the brief and progress.

Publish only the active, explicitly shared request. Local names below use prefix
`plugin.build_workspace.`. Keep existing mailbox and GUI verification authoritative.

| Local tool | Return | Refresh point |
| --- | --- | --- |
| `scope` | Context box, editable box, protected boxes, dimension, explicit selection restriction flag | Scene load, range or protection change |
| `scope_grid` | Compact top-down diagram and legend as JSON, example below | Same snapshot as scope |
| `scene_summary` | Material counts, identified rooms/roads, unknown and locked counts, tiled/clipped flags | Verified scene analysis |
| `request` | Shared description, request ID, stage, design intent, limits and guide | Explicit share or new snapshot |
| `materials`, `structures`, `rooms` | Filtered states, structure and interior estimates with clipping flags in the summary | Frozen scene |
| `candidate` | Active request/task IDs, draft hash, additions/removals/replacements, listed and clipped counts | New candidate |
| `changes` | Bounded sample of original and final state changes, or inherited edits before submission | New snapshot |
| `review`, `findings` | Validation, export eligibility, quality and spatial findings, coordinates where approved, limitations | Exact draft feedback ready |
| `views` | View IDs, role, dimensions, camera, checksum, availability; no paths | Validated capture set |
| `preview` | One sanitized PNG identified by snapshot and view | Verified capture, after image sharing consent |
| `progress` | Stage, completed/total if known, status, recoverable error code | Throttled status changes |
| `submit` | Ticket for a typed candidate, batch, progress or delivery message | Explicitly shared request only |

**Before editing:** distinguish the entire context (`region`), the plugin's
`edit_scope.editable`, and actual permitted cells. All XYZ boxes have inclusive
minima and exclusive maxima. Preserve holes, user-protected boxes, entity
protection, locked chunks, excluded/unknown cells and any exact design selection.
The host's map selection is a different constraint. Never infer write permission
from a pixel, a color or even an apparently empty voxel. A cutaway is a view,
not a change to the permitted Y interval.

**Example current-format diagram** (one row inside the `scope_grid` snapshot;
synthetic, not a live world). North is up. Pixel column points east (+X), row
points south (+Z). Cell (2,1) covers X [8,12), Z [4,8). Use floor division for
negative chunk coordinates. A cell represents a footprint, not a full 3D test.

```json
{
  "schema_version": 1, "snapshot_id": "demo-42", "status": "ready",
  "preview_only": true, "dimension": "minecraft:overworld",
  "origin_xz": [0, 0], "y_range_exclusive": [64, 80],
  "blocks_per_cell": 4, "width": 4, "height": 3,
  "rows": ["....", ".EP.", ".?L."],
  "legend": {".": "context", "E": "inside edit box", "P": "protected",
             "L": "locked", "?": "unknown or mixed"}
}
```

Bound diagrams to 128 x 128 cells. When aggregating, mark mixed cells as
unknown or protected, never editable. Keep a separate change layer so that
changes cannot cover protection markers. Provide a legend, scale and origin.
For large scenes mark clipped or approximate analysis. Do not expand the
published area to the full host map when the plugin region is unavailable.

**After generating a candidate:** reuse the existing capture and feedback
workflow. Verify request, baseline, region binding, payload, scene and draft,
review data and image checksums before publishing any ready result. Check live
selection again. Allowlist individual output fields. Never forward the raw
feedback object: it contains local paths and may contain untrusted text.
Use pending/ready/stale/failed for preview availability, separately from task
delivery, export eligibility, GUI confirmation and game verification.

Use the existing view IDs: `terrain-overview` and `patched-overview` for
matched angles, `patched-reverse` for the hidden side, `patched-detail` for
materials, `changed-blocks` for green additions, red removals and yellow
replacements, and optional `room-<id>` for roofless room views. Keep cyan
editable bounds, orange dashed exclusions and purple entity markers consistent
with the workspace. A purpose-built top-down scope image is a separate view.
Do not label a planned candidate as an applied world edit.

The current building CLI can already deliver verified files through its own
workflow. MCP metadata cannot replace reading those images. Do not let an
agent confirm, export, write back, start recursive agent sessions or bypass
the existing candidate review via a generic world tool.

## 4. Other plugin profiles (recommended)

| Prefix | Suggested local reads | Boundaries |
| --- | --- | --- |
| `plugin.city_atlas.` | `project_summary`, `buildings`, `entrances`, `places`, `routes`, `interchanges`, `road_findings`, `slice_grid` | Bind to project revision, active map, layer and slice Y. Distinguish surveyed rails, drawn lines and operating routes. Do not infer navigability from a marker. Never export the full project or teleport automatically. |
| `plugin.voidstory.` | `project_summary`, `validation`, `references`, `build_status` | Require explicit project sharing, even if a world is open. Publish counts, format versions, unresolved IDs and sanitized findings, not dialogue, scripts, source folders or output paths. A status read must not trigger a build. |
| `plugin.selection_outline.` | `summary`, `preview`, `perimeter` | After explicit sharing, publish counts, bounding dimensions and whether the selection has holes. Clear immediately on selection change. Use the host selection tool for exact coordinates. |

For City Atlas, useful future images include a route overlay, an entrance
detail and an underground slice with Y and scale. For VoidStory, prefer a
small JSON graph of node IDs and reference edges before adding a diagram.
For the SDK sample, use it to test lifecycle and negative cases before adding
more tools to production workspaces.

## 5. MCP plugin API v2 (available)

### Opt-in and compatibility

In Settings > External control > Plugin permissions, select data, images,
analysis jobs, draft requests and/or block templates **per loaded workspace**.
Images, jobs and requests also require data. Templates require the global template scope and
a write grant. Enabling a plugin never grants access to a connected client.
The confirmation applies to that connection, workspace instance and world.
Revocation cancels active analysis and drops its history and granted image
caches. Republish images after a revoked grant. Selection changes invalidate
typed tools requiring selection or blocks. For other plugin-local changes call
`api.mcp.invalidate(local_name)` immediately; this keeps the declaration.

Detect features via `getattr(getattr(api, "mcp", None), "features", ())`.
If MCP is optional, omit the manifest field and retain the normal UI.
If a particular feature is essential, this optional top-level plugin.json
field requests installation-time validation (not user permission):

```json
{"mcp":{"min_api":2,"requires":["queries","images","tasks"]}}
```

Other supported features include `snapshots`, `templates` and `requests`. SDK check and pack use
the same manifest validation as installation without executing plugin code.
Check at runtime too: older hosts may ignore the field. Clients can inspect
`get_capabilities` for `plugin_api`, `plugin_features`, `plugin_permissions`
and currently usable tools. Re-list tools after authorization/publication.

### Schemas and queries

`register_query(name, description, row_schema, filters=(), requires=())`
declares one closed object per published row. Publish through `publish`.
Clients can supply scalar equality filters by field name in addition to
offset/limit. All filters must match. Filtering precedes pagination.
Unknown keys, mismatched JSON types, bool-as-integer and non-finite values
are rejected. Defaults in schemas are descriptive, not injected.

The schema subset supports object (properties, required, additionalProperties
false), array (items, minItems/maxItems up to 4096), string (minLength/maxLength
up to 8192), integer, number (minimum/maximum), boolean and scalar enum/default.
Use lower snake case field names. Limit declarations to 8 KiB per schema,
32 fields per object, five nested levels. No regexes, remote refs, executable
expressions, free-form objects or custom validation callbacks. Declare the
relevant host scopes in `requires`: selection, map, blocks, world, art_read.

### Images

```python
mcp.register_image("preview", "Read one candidate view.", requires=["map"])
# On the GUI thread, after checking the existing candidate and scene binding:
mcp.publish_image("preview", snapshot_id, "terrain-overview", before_png, {"role": "before"})
mcp.publish_image("preview", snapshot_id, "patched-overview", after_png, {"role": "after"})
```

Expose IDs via a companion summary. Clients pass only `snapshot_id` and
`view_id` (1-96 ASCII letters, digits, dots, underscores or hyphens).
Use a new opaque snapshot ID for every revision. Publishing a different
snapshot replaces the previous view set; duplicates within a set are rejected.
An old or missing ID never resolves to the newest view. Pass static PNG
bytes, not paths. Maximum 1600 x 1200, 1 MiB before and after metadata
stripping, 32 views per tool, 8 MiB total PNG cache per plugin. Optional
JSON metadata is limited to 8 KiB. Responses contain a separate PNG image
and structured IDs, dimensions, sanitized-image SHA-256, metadata and
`preview_only: true`. Provide a text fallback. Never share desktop captures.
Supply an XZ transform for a top-down raster, not a perspective view.

`publish_image` returns a detached copy of the metadata for the sanitized PNG.
Use its checksum for `views`. `image_read(snapshot_id, view_id, name="preview")`
indicates that the host served this image through the authorized tool for
this snapshot. It cannot establish that the client or a person reviewed it.
Replacing the image set, invalidating the tool or revoking access clears that evidence.

### Draft request queue

Detect `requests` at runtime. A client needs the explicit **提交草稿与进度**
permission (`request`) in addition to data (`read`), the global `plugins` scope
and all declared read scopes. This works in read-only world mode. It grants
no permission to confirm, export, trigger another AI run or edit any world.
Use the original review pipeline and keep all user confirmations in the GUI.

1. Register once with `register_request(name, description, inputs, result, requires=())`.
   Both schemas must be closed objects. Include a required string `snapshot_id`
   in the input. Use an enum for supported operations. Never interpret fields
   as paths, executable code, commands, URLs, credentials or callback names.
2. After explicit sharing, call `publish_request(name, snapshot_id)` with the
   same opaque ID as the shared data. Its syntax matches image snapshot IDs.
   Repeating the same publication preserves the queue. A new ID removes
   outstanding requests for that tool. Each request fits the 192 KiB IPC
   envelope including JSON escaping and headers. Split large changes into
   bounded messages, each tied to the same submission, snapshot and grant.
3. The client receives `{ticket, status:"queued"}` and polls
   `get_plugin_request(ticket)`. It can use `cancel_plugin_request(ticket)`
   before completion. A ticket is independent of CLI task IDs and world
   patch IDs. Up to eight queued or processing tickets are allowed per plugin.
4. Call `take_request(name)` from a GUI timer. It returns `None` or
   `(ticket, args)` once and marks the ticket `processing`. Validate the
   detached data locally. Keep costly preparation off the GUI thread.
   Check `request_current(ticket)` and the plugin's own live binding on
   the GUI thread immediately before committing a draft or publishing results.
   Bind partial uploads to `request_epoch` and discard them on any change.
5. Use `reply_request(ticket, result)` for a typed acknowledgment up to 16 KiB
   or `reject_request(ticket, code)` for a stable lowercase snake-case code
   of up to 64 characters. Both return false for a stale or cancelled ticket.
   Final statuses are `completed` (with `result`), `rejected` (with `code`)
   or `cancelled`. Completion means only that the plugin handled the message.
   Clients must separately verify the active candidate and delivery state.
6. Only the last 32 terminal receipts are retained. They remain queryable after
   a draft advances to a new snapshot within the same grant and world revision.
   Keep receipts minimal. Call `invalidate(name)` when the request binding
   changes and `clear_requests()` when sharing ends. The latter also drops
   terminal receipts and increments the epoch. Revocation, disconnect, world
   reset and host selection changes clear the queue and receipts automatically.

### Analysis jobs

`register_task(name, description, inputs, result, worker, requires=())`
declares a fixed local analysis function. `inputs` is a closed object schema;
`result` validates the worker output. Call `publish_task(name, payload)` with
a bounded JSON snapshot (512 KiB). Republishing invalidates previous results.
The host passes detached inputs to `worker(task, args, payload)` on the normal
plugin worker thread. Use `task.progress(percent)` and frequent
`task.checkpoint()`; return JSON of at most 128 KiB. Do not capture widgets,
access files, write worlds, launch processes or perform network requests.
Python plugins are trusted local code, not sandboxed. Clients cannot supply
code, a callable name or a file path to the dispatcher.

The initial response contains `task_id`. Poll `get_plugin_task(task_id)`,
request cancellation with `cancel_plugin_task(task_id)`, or inspect summaries
with `list_plugin_tasks()`. States: running, cancelling, cancelled, completed,
failed. Only a completed, current job has a result. Error details stay local.
One analysis at a time, at most 16 recent IDs per grant. Cancellation is
cooperative; stale completions cannot return data. These are not patch IDs.

### Test an optional selection outline plugin

With an implementation of the outline example installed, open a safe world, load the chunk map,
select chunks and open the outline workspace. Enable selection and grant the
plugin data, images and analysis. Click the plugin's publish button.

1. Call `plugin.selection_outline.summary` with `{}` or `{"holes":true}`.
2. Pass the returned snapshot and view IDs to `plugin.selection_outline.preview`.
3. Pass just the snapshot ID to `plugin.selection_outline.perimeter` and
   poll `get_plugin_task`. Two separated chunks have 128 exposed block edges.
4. Change selection: old data must disappear. Publish again to refresh.

For your own implementation, substitute its manifest ID for `selection_outline`.

## 6. Acceptance checks

- A host without MCP can load and close the page. Reopening does not duplicate tools.
- Test with no world, direct mode, no grant, read only, template denied, template
  granted, selection changed, world switched, plugin disabled and disconnected.
- Start work for A, switch to B, complete A last. No old rows, images or
  confirmation evidence may reappear. Check this even for identical coordinates.
- Verify stable pagination and snapshot IDs, schema validation, byte budgets,
  negative coordinates, cutaways, holes, unknown cells and protected areas.
- Inspect serialized output for local paths, private content and credentials.
  Confirm read calls cannot initiate work or writes. Check template rejection,
  success, cancellation and undo against an isolated world.
- For image support, test wrong view, wrong draft, tampered bytes, huge dimensions,
  stale grant and a client without image support. Compare the same-angle pair
  against the actual GUI review; a successful transport is not a visual review.
- Test separate draft consent, missing scopes, stale and cancelled tickets, late
  worker completions, result validation, queue limits and reconnect between batches.
