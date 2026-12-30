# Report Numbers

This reference describes how builds number reports, what a new year needs, and how to correct a number.
The report number says which report of the author's this is, so a week without a report takes no number.

Builds record the number per reporting week in `.wr-serials.tsv` inside the configured output directory, and the Bash and Windows builds share that file.

## How a Build Chooses the Number

Without `--serial`, the recorded weeks decide the number:

| This week in the record | Latest recorded week | Number |
| --- | --- | --- |
| Recorded | &mdash; | The recorded number, so a rebuild or a translation keeps it |
| Not recorded | An earlier week of the same year | One more than that week's number |
| Not recorded | A week of an earlier year | Asked for |
| Not recorded | A later week | Asked for, because its place in the sequence is unknown |
| Not recorded | None, since the record is empty or absent | Asked for |

When a number is asked for, the build stops before compiling, and the next build needs `--serial`.
A `--serial` value always takes precedence and replaces the number recorded for that week.
The build prints the basis of its choice after the number.

Only a successful build into the configured output directory records its number.
With `--here`, a build reads the record without changing it.
Until a build into the output directory records a number, every `--here` build therefore needs `--serial`.

## Start a New Year

The first report of a year asks for its number once.
If reports of each year go to a separate directory, first [change the output directory](../setup.md#change-the-setup).
Then pass `--serial 1` to start over, or the next number to continue the sequence.
The first days of January can still belong to the last week of the old year, and a report for that week belongs in the old sequence.

## Correct the Record

Pass the right number with `--serial` and that week's `--date`, or edit the line in `.wr-serials.tsv`.
Later weeks keep their recorded numbers.
Each line holds the week label, the number and the report name, separated by tabs:

```text
2026-12-W4	14	W14
2026-12-W5	15	W15
```

These cases need attention:

- **Unsent report**: Remove its line if the report was built but will not be submitted, so that its number becomes free.
- **Unreadable line**: A build stops and names a line that it cannot read, instead of guessing.
- **Rebuilt without its date**: Without `--date`, a rebuilt older report counts as this week's report.
  Rebuild it with its `--date`, and remove this week's line if this week has no report of its own.
- **Several computers**: Give one author's computers the same output directory; separate directories hold separate records.
- **Several authors**: Give each author a separate output directory, because a record holds one number per week.
