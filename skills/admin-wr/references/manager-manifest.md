# Administrator Manifest

The manager manifest is human-managed configuration that defines the administrator's roster, reporting timezone, and authorized storage boundaries.
This reference covers its location, required fields, reporting weeks, skipped weeks, and incomplete configuration.

## Resolve the Manifest Location

Setup saves the optional `--admin-data` directory as `ADMIN_DATA_DIR` in `.local-config`.
The manifest lives at `<directory>/manager-manifest.toml`, defaulting to the repository-local `.manager-manifest.toml`.

Setup creates a commented skeleton when absent and never guesses members or replaces an existing manifest.
For reads, use the `manager-manifest` path returned by `scripts/admin-paths`; a missing configured file falls back to the repository-local file.
An existing but invalid or incomplete configured manifest must be diagnosed rather than bypassed.

## Schema

```toml
schema = 1
storage_root = "/absolute/path/to/report-storage"
timezone = "Asia/Seoul"
skipped_weeks = ["2026-08-26"]

[[members]]
id = "member-a"
display_name = "구성원 가"
order = 10
required = true
search_roots = ["member-a"]
active_until = "2026-09-06"

[[members]]
id = "member-b"
display_name = "구성원 나"
order = 20
required = true
search_roots = ["member-b/current-period"]
active_from = "2026-09-W2"
```

These top-level fields are required:

| Field | Value or constraint |
| --- | --- |
| `schema` | Integer `1` |
| `storage_root` | Absolute directory containing all authorized member roots |
| `timezone` | IANA timezone used to interpret the target date and filesystem times |
| `members` | One or more member tables |

The optional top-level `skipped_weeks` is described in [Skipping Weeks](#skipping-weeks).

Every member requires these fields:

| Field | Value or constraint |
| --- | --- |
| `id` | Unique ASCII value matching `[A-Za-z0-9][A-Za-z0-9._-]*` |
| `display_name` | Nonempty value; the longest one sets the [cover's header height](rollup-workflow/formats.md#cumulative-cover-table) |
| `order` | Unique positive integer |
| `required` | Boolean |
| `search_roots` | One or more paths relative to `storage_root` |

Membership bounds and skipped weeks take week values in either of two forms:

- **Dates**: A `YYYY-MM-DD` string in the reporting timezone selects the Monday-to-Sunday week containing it.
- **Week labels**: A `YYYY-MM-Wn` string, such as `2026-12-W2`, selects the week with that label.
  A week belongs to the month containing its Thursday, as [automatic report values](../../../docs/report-workflow.md#automatic-values) describe, so `W5` exists only in some months.

Reject a date that does not exist and a label that no reporting week has.

## Joining and Leaving

Use one stable ID per person and keep their table when they leave.
Never reuse an ID for a replacement, even if the display name or folder matches.
Set either or both optional bounds as a [week value](#schema).
Omitting a bound leaves that end open, so existing members without bounds remain eligible every week.

- **`active_from`** sets the first reporting week, including the week containing that date or bearing that label.
- **`active_until`** sets the last reporting week, including the week containing that date or bearing that label.

Reject invalid values and an end before the start.
For each Monday-to-Sunday period, include a member if their range overlaps any day of that period.
In the example, member A reports through the week ending September 6 and member B starts the following week, `2026-09-W2`.
If someone leaves on Monday with no report due that week, set the end to the preceding Sunday.
Apply `required` only during membership.

## Skipping Weeks

List one [week value](#schema) for each Monday-to-Sunday week in which the administrator did not run the rollup.
Each value skips its entire week for every member, including members whose first week comes later.
Skip only weeks without an approved bundle, such as a lab break, and list each such week separately.
In the example, the week of August 24 to 30 was not run.
Put `skipped_weeks` above the first `[[members]]` table, because TOML assigns a later key to the preceding member.

A skipped week is not a missing submission or a gap in evidence.
Later covers of the same year show it as one `SKIPPED` row, and it requires no review.
A skipped target week cannot be built; remove its value first if that week must be bundled after all.

## Resolve the Target Roster

Use the target report date for the whole run, including a rebuild.
With Python 3.11 or newer, run the roster helper from the skill directory with the resolved manifest path and date.

```bash
scripts/admin-roster --manifest /absolute/path/to/manager-manifest.toml --date 2026-09-11
```

Require success before using its output.
It checks IDs, order, membership bounds, and skipped weeks and prints one tab-separated row per eligible member in display order.
Each row gives the ID, first week, and last week, with `-` for an open end.
Check the remaining fields and storage boundaries separately.

Without Python 3.11, resolve each date with the repository's `scripts/report-metadata.sh --date` and confirm each label against a date in its week.
Then apply the same inclusive week and skip rules.

If nobody is eligible, report the empty roster and stop before discovery or publication.
If the target week is skipped, the helper fails without output; report the skip and stop the same way.
Keep only eligible IDs for searches, plan entries, cover columns, and notifications.

## Authorized Search Roots

For every member, require paths relative to `storage_root` and reject `..` components.
Check directories only for members eligible for the target week.
For those members, reject missing directories, directory-symlink components, and paths whose physical resolution escapes the storage root.
Do not follow directory symlinks while searching.
The configured administrator output directory must not be inside a member search root.

Do not add filename patterns, expected internal week labels, or template requirements.
Narrow a member to a stable subdirectory such as `member-b/current-period` when that is the intended administrative boundary.
Multiple roots are allowed only when the administrator actually wants all of them searched.

## Incomplete Configuration

If `storage_root` or members are absent, explain which values are missing and stop before discovery.
If the administrator output directory is unset, discovery and a temporary draft remain possible.
In that case, rerun setup with an absolute `--admin-output` directory before final promotion.
