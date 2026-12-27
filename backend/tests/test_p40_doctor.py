from pathlib import Path
import runpy


def test_doctor_detects_dependency_drift():
    doctor = runpy.run_path(str(Path(__file__).parents[2] / "scripts/doctor.py"))
    problems = list(doctor["dependencies"](["", "# ignored", "pytest==0", "lena-no-such-package==1"]))
    assert len(problems) == 2
    assert "missing" in problems[-1]
