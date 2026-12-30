#!/usr/bin/env bash

# Report numbers recorded per reporting week in the configured output directory.
# Each line of the record holds a week label, that week's report number, and the
# report name, separated by tabs. People may correct a line by hand, so anything
# unreadable stops the build instead of being skipped. windows/wr/core.py reads
# and writes the same file.
REPORT_SERIAL_RECORD_NAME=.wr-serials.tsv

# Read the record without changing it.
# Arguments: record path, week label, report name.
# Sets RECORDED_SERIAL and RECORDED_NAME to the week's number and name, LAST_SERIAL_WEEK and LAST_SERIAL to
# the latest recorded week, and SAME_NAME_WEEK and SAME_NAME_SERIAL to the latest
# other week with the same report name. Each stays empty without a match.
read_report_serials() {
    local record=$1
    local target_week=$2
    local report_name=$3
    local line
    local rest
    local week
    local serial
    local name
    local line_number=0
    local seen=" "

    RECORDED_SERIAL=""
    RECORDED_NAME=""
    LAST_SERIAL_WEEK=""
    LAST_SERIAL=""
    SAME_NAME_WEEK=""
    SAME_NAME_SERIAL=""

    if [[ ! -e $record && ! -L $record ]]; then
        return 0
    elif [[ -L $record || ! -f $record || ! -r $record ]]; then
        # Replacing a link would leave its target behind without notice.
        echo "Report number record is not a readable regular file: $record" >&2
        return 2
    fi

    while IFS= read -r line || [[ -n $line ]]; do
        line_number=$((line_number + 1))
        if [[ $line_number -eq 1 ]]; then
            line=${line#$'\xef\xbb\xbf'}
        fi
        line=${line%$'\r'}
        if [[ -z $line || $line == \#* ]]; then
            continue
        fi
        week=${line%%$'\t'*}
        rest=${line#"$week"}
        rest=${rest#$'\t'}
        serial=${rest%%$'\t'*}
        name=${rest#"$serial"}
        name=${name#$'\t'}
        if [[ ! $week =~ ^[0-9]{4}-(0[1-9]|1[0-2])-W[1-5]$ ||
              ! $serial =~ ^[1-9][0-9]*$ ]]; then
            echo "Invalid report number record, line $line_number: $record" >&2
            echo "Expected a week such as 2026-12-W4, a positive number, and a name, separated by tabs." >&2
            return 2
        elif [[ $seen == *" $week "* ]]; then
            echo "Report number record lists $week more than once, line $line_number: $record" >&2
            return 2
        fi
        seen="$seen$week "

        if [[ $week == "$target_week" ]]; then
            RECORDED_SERIAL=$serial
            RECORDED_NAME=$name
        elif [[ $name == "$report_name" &&
                ( -z $SAME_NAME_WEEK || $week > $SAME_NAME_WEEK ) ]]; then
            SAME_NAME_WEEK=$week
            SAME_NAME_SERIAL=$serial
        fi
        if [[ -z $LAST_SERIAL_WEEK || $week > $LAST_SERIAL_WEEK ]]; then
            LAST_SERIAL_WEEK=$week
            LAST_SERIAL=$serial
        fi
    done < "$record"
}

# Choose the report number, or stop when the record gives no basis for one.
# Arguments: record path, week label, report name, optional requested number.
# Sets REPORT_SERIAL_NUMBER, REPORT_SERIAL_BASIS, and REPORT_SERIAL_NOTE, which
# points out a build that may belong to another week and is otherwise empty.
resolve_report_serial() {
    local record=$1
    local week=$2
    local report_name=$3
    local requested=${4:-}

    REPORT_SERIAL_NOTE=""
    read_report_serials "$record" "$week" "$report_name" || return

    if [[ -n $requested ]]; then
        REPORT_SERIAL_NUMBER=$requested
        REPORT_SERIAL_BASIS="given by --serial"
        if [[ -n $RECORDED_SERIAL && $RECORDED_SERIAL != "$requested" ]]; then
            REPORT_SERIAL_BASIS="$REPORT_SERIAL_BASIS instead of the recorded #$RECORDED_SERIAL"
        fi
        return 0
    elif [[ -n $RECORDED_SERIAL ]]; then
        REPORT_SERIAL_NUMBER=$RECORDED_SERIAL
        REPORT_SERIAL_BASIS="recorded for $week"
        if [[ -n $RECORDED_NAME && $RECORDED_NAME != "$report_name" ]]; then
            REPORT_SERIAL_NOTE="note: $week is recorded for $RECORDED_NAME, so $report_name shares its number; use --date if this report is for another week."
        fi
        return 0
    fi

    if [[ -z $LAST_SERIAL_WEEK ]]; then
        echo "No report number is recorded yet in $record" >&2
        echo "Check that this is your output directory: ${record%/*}" >&2
        echo "Pass this report's number: --serial 1 for a first report, or the number after your last report." >&2
    elif [[ $week < $LAST_SERIAL_WEEK ]]; then
        echo "No report number is recorded for $week, which precedes the last recorded week, $LAST_SERIAL_WEEK (#$LAST_SERIAL)." >&2
        echo "Pass this report's number with --serial, or remove the line for $LAST_SERIAL_WEEK if it is a mistake: $record" >&2
    elif [[ ${week%%-*} != "${LAST_SERIAL_WEEK%%-*}" ]]; then
        echo "The last recorded report is #$LAST_SERIAL for $LAST_SERIAL_WEEK, but this report is for $week." >&2
        echo "Check that the output directory is still right for ${week%%-*}: ${record%/*}" >&2
        echo "Then pass this report's number: --serial 1 starts over, --serial $((LAST_SERIAL + 1)) continues." >&2
    else
        REPORT_SERIAL_NUMBER=$((LAST_SERIAL + 1))
        REPORT_SERIAL_BASIS="follows #$LAST_SERIAL for $LAST_SERIAL_WEEK"
    fi
    if [[ -n $SAME_NAME_WEEK ]]; then
        REPORT_SERIAL_NOTE="note: $report_name is recorded as #$SAME_NAME_SERIAL for $SAME_NAME_WEEK; use --date to rebuild that week's report."
    fi
    if [[ -z $REPORT_SERIAL_NUMBER ]]; then
        [[ -z $REPORT_SERIAL_NOTE ]] || echo "$REPORT_SERIAL_NOTE" >&2
        return 2
    fi
    if [[ -n $REPORT_SERIAL_NOTE ]]; then
        REPORT_SERIAL_NOTE="$REPORT_SERIAL_NOTE If this was that report, also remove the line for $week from $record"
    fi
}

# Record the number of a published report, keeping every other line.
# Arguments: record path, week label, report name, report number.
record_report_serial() {
    local record=$1
    local week=$2
    local report_name=$3
    local serial=$4
    local stage="$record.tmp.$$"

    read_report_serials "$record" "$week" "$report_name" || return
    if [[ $RECORDED_SERIAL == "$serial" ]]; then
        return 0
    fi

    if {
        if [[ -f $record ]]; then
            LC_ALL=C awk -F '\t' -v week="$week" '
                { key = $1; if (NR == 1) sub(/^\357\273\277/, "", key) }
                key != week' "$record"
        else
            printf '# week\treport number\treport name\n'
        fi &&
            printf '%s\t%s\t%s\n' "$week" "$serial" "$report_name"
    } > "$stage" && mv -f -- "$stage" "$record"; then
        return 0
    fi
    rm -f -- "$stage"
    return 1
}
