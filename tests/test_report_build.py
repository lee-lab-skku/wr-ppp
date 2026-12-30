"""Report serial-number checks with a substituted Docker build."""

import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

if os.name == 'nt':
    raise unittest.SkipTest('POSIX shell workflow; run in WSL. Native coverage is in windows/tests.')


REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "windows"))
from wr import core


class ReportSerialTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="report-count-test ")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.repo = self.root / "repo"
        shutil.copytree(REPO / "scripts", self.repo / "scripts")
        self.output = self.root / "output"
        self.output.mkdir()
        self.source = self.root / "current report"
        self.source.mkdir()
        (self.source / "main.tex").write_text("test source\n")
        (self.repo / ".local-config").write_text(
            f"PDF_OUTPUT_DIR={shlex.quote(str(self.output))}\n"
            "DOCKER_IMAGE=test-image\n"
        )
        self.bin = self.root / "bin"
        self.bin.mkdir()
        docker = self.bin / "docker"
        docker.write_text("#!/bin/sh\ncat >/dev/null\nprintf '%%PDF-1.4\\n'\n")
        docker.chmod(0o755)

    def run_build(self, *args):
        return subprocess.run(
            ["bash", str(self.repo / "scripts/report-build"), *args],
            cwd=self.source,
            env=dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}"),
            capture_output=True, text=True,
        )

    def build(self, serial, *args):
        result = self.run_build(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"serial : #{serial}\n", result.stderr)
        return result.stderr

    def refuse(self, *args):
        """Require a refusal before compilation, leaving the record and PDFs alone."""
        before = {path: path.read_bytes() for path in self.output.iterdir() if path.is_file()}
        result = self.run_build(*args)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertNotIn("serial :", result.stderr)
        self.assertEqual({path: path.read_bytes() for path in self.output.iterdir() if path.is_file()}, before)
        return result.stderr

    @property
    def record(self):
        return self.output / ".wr-serials.tsv"

    def rows(self):
        return [line for line in self.record.read_text().splitlines() if not line.startswith("#")]

    def test_empty_record_asks_once_then_numbers_by_week(self):
        # PDFs beside the record are not evidence: a translation is not another report.
        (self.output / "previous.pdf").write_bytes(b"fixture")
        message = self.refuse("--date", "2027-01-08")
        self.assertIn(f"your output directory: {self.output}\n", message)
        self.assertIn("--serial 1 for a first report, or the number after your last", message)
        self.build(1, "--date", "2027-01-08", "--serial", "1")
        self.assertIn("basis  : recorded for 2027-01-W1\n", self.build(1, "--date", "2027-01-05"))
        self.assertIn("basis  : follows #1 for 2027-01-W1\n", self.build(2, "--date", "2027-01-15"))
        # A week without a report takes no number.
        self.build(3, "--date", "2027-01-29")
        self.build(1, "--date", "2027-01-08")
        self.assertEqual(self.rows(), ["2027-01-W1\t1\tcurrent report", "2027-01-W2\t2\tcurrent report",
                                       "2027-01-W4\t3\tcurrent report"])

    def test_new_year_asks_again_and_names_the_output_directory(self):
        self.record.write_text("2026-12-W5\t15\tWR15\n")
        # January 1 to 3 still belong to the last week of 2026.
        self.build(15, "--date", "2027-01-03")
        message = self.refuse("--date", "2027-01-04")
        self.assertIn(f"right for 2027: {self.output}\n", message)
        self.assertIn("--serial 1 starts over, --serial 16 continues", message)
        self.build(16, "--date", "2027-01-04", "--serial", "16")
        self.build(17, "--date", "2027-01-11")

    def test_unrecorded_earlier_week_is_not_guessed(self):
        self.record.write_text("2027-01-W1\t1\tA\n2027-01-W4\t2\tB\n")
        self.assertIn("precedes the last recorded week, 2027-01-W4 (#2)", self.refuse("--date", "2027-01-15"))
        # A mistaken later line would otherwise make every build ask for a number.
        self.assertIn(f"remove the line for 2027-01-W4 if it is a mistake: {self.record}\n",
                      self.refuse("--date", "2026-12-31"))

    def test_explicit_number_corrects_only_its_own_line(self):
        self.record.write_text("\ufeff# kept comment\r\n2026-12-W1\t13\tWR13\r\n2026-12-W4\t41\tWR14\r\n\r\n# end")
        self.assertIn("instead of the recorded #41", self.build(14, "--date", "2026-12-24", "--serial", "14"))
        self.assertEqual(self.record.read_bytes().decode(),
                         "\ufeff# kept comment\r\n2026-12-W1\t13\tWR13\r\n\r\n# end\n2026-12-W4\t14\tcurrent report\n")
        self.build(15, "--date", "2026-12-31")

    def test_same_name_in_an_earlier_week_is_pointed_out(self):
        self.record.write_text("2026-12-W3\t13\tcurrent report\n2026-12-W4\t14\tother\n")
        output = self.build(15, "--date", "2026-12-31")
        # After the compiler output, where the author still sees it.
        self.assertIn("recorded as #13 for 2026-12-W3; use --date", output[output.index("written:"):])
        self.assertIn(f"remove the line for 2026-12-W5 from {self.record}\n", output)
        self.assertNotIn("note:", self.build(13, "--date", "2026-12-17"))

    def test_another_report_in_a_recorded_week_is_pointed_out(self):
        self.record.write_text("2026-12-W5\t14\tWR14\n")
        self.assertIn("2026-12-W5 is recorded for WR14, so current report shares its number",
                      self.build(14, "--date", "2026-12-31"))

    def test_timestamp_failure_still_records_the_published_number(self):
        touch = self.bin / "touch"
        touch.write_text("#!/bin/sh\nexit 1\n")
        touch.chmod(0o755)
        result = self.run_build("--serial", "5", "--date", "2026-12-31")
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertEqual(self.rows(), ["2026-12-W5\t5\tcurrent report"])

    def test_here_reads_the_record_without_changing_it(self):
        self.refuse("--here", "--date", "2026-12-31")
        self.record.write_text("2026-12-W4\t14\tWR14\n")
        self.build(15, "--here", "--date", "2026-12-31")
        self.assertEqual(self.record.read_text(), "2026-12-W4\t14\tWR14\n")
        self.record.write_text("broken\n")
        self.build(7, "--here", "--serial", "7")
        self.assertEqual(self.record.read_text(), "broken\n")

    def test_failed_build_records_nothing(self):
        (self.bin / "docker").write_text("#!/bin/sh\ncat >/dev/null\nexit 1\n")
        self.assertNotEqual(self.run_build("--serial", "1").returncode, 0)
        self.assertFalse(self.record.exists())

    def test_unreadable_record_stops_even_with_an_explicit_number(self):
        for text, line in (("2026-12-W4 14 WR14\n", 1), ("2026-12-W4\t14\tA\n2026-12-W5\t0\tB\n", 2),
                           ("2026-12-W4\t\t14\tA\n", 1), ("\t2026-12-W4\t14\tA\n", 1),
                           ("2026-13-W1\t1\tA\n", 1), ("2026-12-W4\t14\tA\n2026-12-W4\t15\tB\n", 2)):
            for args in ((), ("--serial", "3")):
                with self.subTest(text=text, args=args):
                    self.record.write_text(text)
                    self.assertIn(f"line {line}:", self.refuse("--date", "2026-12-31", *args))
        self.record.unlink()
        self.record.symlink_to(self.root / "elsewhere.tsv")
        self.assertIn("not a readable regular file", self.run_build("--serial", "3").stderr)

    def test_unwritable_record_is_reported_after_the_pdf(self):
        mv = self.bin / "mv"
        mv.write_text('#!/bin/sh\ncase "$*" in *wr-serials*) exit 1;; esac\nexec /bin/mv "$@"\n')
        mv.chmod(0o755)
        result = self.run_build("--serial", "5")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Build again with --serial 5", result.stderr)
        self.assertTrue((self.output / "current report.pdf").exists())
        self.assertEqual([path.name for path in self.output.iterdir()], ["current report.pdf"])

    def test_replace_failure_reports_reason_and_keeps_previous_pdf(self):
        target = self.output / "current report.pdf"
        target.write_bytes(b"previous")
        # Substitute a silent failure for the final replacement step.
        mv = self.bin / "mv"
        mv.write_text("#!/bin/sh\nexit 1\n")
        mv.chmod(0o755)
        result = self.run_build("--serial", "1")
        self.assertEqual(result.returncode, 1)
        self.assertIn("could not move the staged PDF", result.stderr)
        self.assertIn("reason: no error message (exit status 1)", result.stderr)
        self.assertIn("LaTeX build succeeded, but the PDF could not be written", result.stderr)
        self.assertNotIn("written:", result.stderr)
        self.assertEqual(target.read_bytes(), b"previous")

    def test_unreachable_docker_is_reported_instead_of_latex_failure(self):
        # Substitute a stopped daemon: every docker call fails as the real client does.
        docker = self.bin / "docker"
        docker.write_text(
            "#!/bin/sh\ncat >/dev/null\n"
            "echo 'Cannot connect to the Docker daemon' >&2\nexit 1\n"
        )
        result = self.run_build("--serial", "1")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Docker is not reachable", result.stderr)
        self.assertNotIn("LaTeX build failed", result.stderr)
        self.assertFalse((self.output / "current report.pdf").exists())

    def test_latex_failure_with_reachable_docker_keeps_latex_message(self):
        docker = self.bin / "docker"
        docker.write_text(
            "#!/bin/sh\ncat >/dev/null\n"
            "[ \"$1\" = info ] && exit 0\nexit 1\n"
        )
        result = self.run_build("--serial", "1")
        self.assertEqual(result.returncode, 1)
        self.assertIn("LaTeX build failed", result.stderr)
        self.assertNotIn("Docker is not reachable", result.stderr)

    def test_denied_docker_socket_is_reported_as_access_problem(self):
        docker = self.bin / "docker"
        docker.write_text(
            "#!/bin/sh\ncat >/dev/null\n"
            "echo 'permission denied while trying to connect to the Docker daemon socket' >&2\nexit 1\n"
        )
        result = self.run_build("--serial", "1")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Docker socket access was denied", result.stderr)
        self.assertNotIn("Docker is not reachable", result.stderr)
        self.assertNotIn("LaTeX build failed", result.stderr)


class SharedRecordTests(unittest.TestCase):
    """The Bash and Windows builds may share one record, so they must agree on it."""

    RECORDS = (
        None, "", "# only a comment\n", "2026-12-W4\t14\tWR14", "\ufeff2026-12-W4\t14\tWR14\r\n",
        "2026-12-W5\t15\t보고서 원본\n2026-12-W1\t13\tWR13\n", "2027-01-W2\t2\tWR2\n", "2026-12-W4\t14\n",
        "2026-12-W4\t14\ta\tb\n", "2026-12-W5\t99\tWR 15\n\n# end", "2026-12-W4 14 WR14\n",
        "2026-12-W4\t\t14\n", "\t2026-12-W4\t14\n", "2026-12-W4\t014\n", "2026-12-W4\t14 \tA\n",
        "2026-12-W4\t1\n2026-12-W4\t2\n", " \n",
    )

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="shared-record ")
        self.addCleanup(temp.cleanup)
        self.record = Path(temp.name) / core.SERIAL_RECORD

    def reset(self, text):
        self.record.unlink(missing_ok=True)
        if text is not None:
            self.record.write_bytes(text.encode())

    def bash(self, function, *args, note=False):
        result = subprocess.run(
            ["bash", "-c", 'set -euo pipefail; REPORT_SERIAL_NUMBER=""; source "$1"; "$2" "${@:3}"; '
             + ('echo "$REPORT_SERIAL_NOTE"' if note else 'echo "$REPORT_SERIAL_NUMBER"'), "_", str(REPO / "scripts/report-serials.sh"), function,
             str(self.record), *args], capture_output=True, text=True)
        return result.stdout.strip() if result.returncode == 0 else None

    def native(self, function, *args):
        try:
            return function(self.record, *args)
        except ValueError:
            return None

    def test_both_choose_the_same_number_or_refuse(self):
        for text in self.RECORDS:
            for week in ("2026-12-W1", "2026-12-W2", "2026-12-W4", "2026-12-W5", "2027-01-W1"):
                with self.subTest(text=text, week=week):
                    self.reset(text)
                    native = self.native(core.resolve_serial, week, "보고서 원본")
                    self.assertEqual(self.bash("resolve_report_serial", week, "보고서 원본"),
                                     native and str(native[0]))
                    if native:
                        self.assertEqual(bool(native[1]), bool(self.bash('resolve_report_serial', week, '보고서 원본', note=True)))

    def test_both_write_the_same_record(self):
        for text in self.RECORDS:
            for week, serial in (("2026-12-W4", "14"), ("2026-12-W4", "3"), ("2027-01-W1", "1")):
                with self.subTest(text=text, week=week, serial=serial):
                    self.reset(text)
                    self.bash("record_report_serial", week, "보고서 원본", serial)
                    shell = self.record.read_bytes() if self.record.exists() else None
                    self.reset(text)
                    self.native(core.record_serial, week, "보고서 원본", serial)
                    self.assertEqual(shell, self.record.read_bytes() if self.record.exists() else None)
