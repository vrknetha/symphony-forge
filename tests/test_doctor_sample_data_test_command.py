"""Doctor accepts configured test commands in sample-data prototypes.

Test audit:
1. Protect forge doctor's missing-test-command check in sample_data = true mode
   when test is configured, while keeping the refusal when sample_data is off
   and test is empty.
2. Checking cfg["test"] on sample-masked config causes a false missing-test-command
   error whenever sample_data = true.
3. Closest existing test is tests/test_setup.py::test_29_doctor, which owns
   FORGE-NEXT-1 spec criteria; fix regressions belong in their own file with
   the fix's STORY key. Reuses _prepared_client and _settings from test_sample_setup.
4. No production seam is needed; invokes the real forge doctor CLI command.
"""
from test_sample_setup import _prepared_client, _settings

STORY = "FIX-DOCTOR-SAMPLE-DATA-TEST"


def test_1_doctor_ignores_masked_test_in_sample_data_mode(repo, gh, tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))

    marker = tmp_path / "sample-test-ran"
    top, config = _prepared_client(repo, gh, tmp_path, "new client", marker)
    gh.respond("auth", "status")

    # _prepared_client sets sample_data = true with test configured.
    checked = repo.forge("doctor", cwd=top)
    output = checked.stdout + checked.stderr
    assert "Test processes in use:" in checked.stdout, output
    assert "forge.toml has no test command." not in output, output

    # Turning sample_data off with no test command still reports the missing test command.
    _settings(config, sample_data=False, test="", fast_test="")
    missing = repo.forge("doctor", cwd=top)
    missing_output = missing.stdout + missing.stderr
    assert missing.returncode != 0, missing_output
    assert "forge.toml has no test command." in missing_output, missing_output
