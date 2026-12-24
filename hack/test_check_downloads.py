"""Unit tests for hack/check_downloads.py. Run: python3 -m unittest hack/test_check_downloads.py"""
import contextlib
import io
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import check_downloads  # noqa: E402

FLAGS = "--retry 5 --retry-all-errors --retry-delay 5 --connect-timeout 20 --max-time 300"
GOOD = f'curl -fsSLO {FLAGS} "https://example.test/x.tar.gz"\necho "abc  x.tar.gz" | sha256sum -c\n'


class CheckText(unittest.TestCase):
    def codes(self, text):
        return [e.split()[0] for e in check_downloads.check_text("f", text)]

    def test_good_download_passes(self):
        self.assertEqual(self.codes(GOOD), [])

    def test_sha256_helper_counts(self):
        text = f'curl -fsSL {FLAGS} "$u" -o "$t"\ngot="$(sha256 "$t")"\n'
        self.assertEqual(self.codes(text), [])

    def test_missing_retry(self):
        errs = check_downloads.check_text("f", 'curl -fsSLO "https://e.test/x"\nsha256sum -c s\n')
        self.assertEqual(len(errs), 1)
        self.assertIn("D2", errs[0])
        self.assertIn("--retry 5", errs[0])

    def test_missing_fail_flag(self):
        errs = check_downloads.check_text("f", f"curl -sSL {FLAGS} https://e.test/x | tar xz\nsha256sum -c s\n")
        self.assertEqual([e.split()[0] for e in errs], ["D2"])
        self.assertIn("-f", errs[0])

    def test_url_first_is_a_call(self):
        self.assertEqual(self.codes("curl https://e.test/x -o x\nsha256sum -c s\n"), ["D2"])

    def test_quoted_variable_first_is_a_call(self):
        self.assertEqual(self.codes('curl "$URL" -o tool\n'), ["D2", "D3"])

    def test_quoted_braced_variable_piped_is_a_call(self):
        self.assertEqual(self.codes('curl "${BASE}/tool.tgz" | tar xz\n'), ["D2", "D3"])

    def test_long_fail_flag(self):
        self.assertEqual(self.codes(f"curl --fail -sSL {FLAGS} -o x u\nsha256sum -c s\n"), [])

    def test_missing_checksum(self):
        self.assertEqual(self.codes(f"curl -fsSL {FLAGS} -o x u\ntar xzf x\n"), ["D3"])

    def test_checksum_too_far(self):
        text = f"curl -fsSL {FLAGS} -o x u\n" + "true\n" * 5 + "sha256sum -c s\n"
        self.assertEqual(self.codes(text), ["D3"])

    def test_local_probes_skipped(self):
        text = ('if curl -s -o /dev/null "http://localhost:$PORT/"; then :; fi\n'
                'code=$(curl -s -w "%{http_code}" http://127.0.0.1:8080/)\n')
        self.assertEqual(self.codes(text), [])

    def test_continued_line_with_die_tail(self):
        text = (f'curl -fsSL {FLAGS} "https://e.test/i.yaml" -o "$t" \\\n'
                '  || die "$(ksn "$code" "could not download")"\ngot="$(sha256 "$t")"\n')
        self.assertEqual(self.codes(text), [])

    def test_fail_flag_after_pipe_does_not_count(self):
        # "-xzf" belongs to tar, not curl.
        text = f"curl -sSL {FLAGS} https://e.test/x.tgz | tar -xzf -\nsha256sum -c s\n"
        errs = check_downloads.check_text("f", text)
        self.assertEqual([e.split()[0] for e in errs], ["D2"])
        self.assertIn("-f", errs[0])

    def test_flags_after_semicolon_do_not_count(self):
        text = 'curl -fsSL "https://e.test/x" -o x; echo "--retry 5 --retry-all-errors"\nsha256sum -c s\n'
        self.assertEqual(self.codes(text), ["D2"])

    def test_makefile_recipe_at_prefix(self):
        self.assertEqual(self.codes("\t@curl -sSL https://e.test/x -o x\n"), ["D2", "D3"])

    def test_missing_max_time(self):
        flags = FLAGS.replace(" --max-time 300", "")
        errs = check_downloads.check_text("f", f"curl -fsSL {flags} -o x u\nsha256sum -c s\n")
        self.assertEqual(len(errs), 1)
        self.assertIn("--max-time", errs[0])

    def test_flags_on_continuation_line(self):
        text = f'curl -fsSL \\\n  {FLAGS} \\\n  "https://e.test/x" -o x\nsha256sum -c s\n'
        self.assertEqual(self.codes(text), [])

    def test_continuation_reports_first_line(self):
        errs = check_downloads.check_text("f", "true\ncurl -sSL \\\n  https://e.test/x -o x\n")
        self.assertTrue(errs[0].startswith("D2 f:2:"), errs)

    def test_localhost_elsewhere_is_not_a_probe(self):
        text = f"curl -sSL {FLAGS} https://e.test/x --noproxy localhost -o x\nsha256sum -c s\n"
        self.assertEqual(self.codes(text), ["D2"])

    def test_wget_rejected(self):
        self.assertEqual(self.codes("wget -q https://e.test/x\nsha256sum -c s\n"), ["D1"])

    def test_comments_and_curl_mentions_ignored(self):
        text = "# curl -fsSL https://e.test/x | sha256sum\necho 'need curl on PATH'\nfor bin in kind kubectl curl \"$provider\"; do :; done\n"
        text += 'h="$(curl --help all; curl --help)"\ndie "found: $(curl --version | head -1)"\n'
        self.assertEqual(self.codes(text), [])


class Repo(unittest.TestCase):
    def test_hack_mk_files_are_scanned(self):
        with tempfile.TemporaryDirectory() as tmp:
            gate = pathlib.Path(tmp) / "hack/mk/gate.mk"
            gate.parent.mkdir(parents=True)
            gate.write_text("gate:\n\t@curl -sSL https://e.test/x -o x\n")
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(check_downloads.main(["--repo", tmp]), 1)
        self.assertIn("FAIL D3 hack/mk/gate.mk:2", out.getvalue())

    def test_repo_is_clean(self):
        repo = pathlib.Path(__file__).resolve().parent.parent
        errors = []
        for f in check_downloads.files(repo):
            errors += check_downloads.check_text(str(f.relative_to(repo)), f.read_text())
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
