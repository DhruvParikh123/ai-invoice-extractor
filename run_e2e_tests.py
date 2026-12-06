#!/usr/bin/env python
"""
Unified Single Entry-Point Test Runner for AI Invoice Assistant E2E Selenium Suite.

Usage:
    python run_e2e_tests.py
    python run_e2e_tests.py --headed
    python run_e2e_tests.py --filter "auth"
    python run_e2e_tests.py --url "http://127.0.0.1:8000"

Outputs:
    - HTML Report:      reports/report.html
    - JUnit XML Report: reports/junit.xml
    - Screenshots:      reports/screenshots/
"""
import os
import sys
import argparse
import subprocess
import time
import xml.etree.ElementTree as ET
from pathlib import Path

# Paths
BASE_DIR = Path(__file__).resolve().parent
REPORTS_DIR = BASE_DIR / "reports"
SCREENSHOTS_DIR = REPORTS_DIR / "screenshots"

REPORTS_DIR.mkdir(parents=True, exist_ok=True)
SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)


def parse_arguments():
    parser = argparse.ArgumentParser(description="Run AI Invoice Assistant Selenium E2E Tests")
    parser.add_argument("--url", default=None, help="Base URL of application (default: from .env or http://127.0.0.1:8000)")
    parser.add_argument("--headed", action="store_true", help="Run browser in visible mode (default is headless)")
    parser.add_argument("--filter", "-k", default=None, help="Filter tests by expression (e.g. 'auth', 'workflow')")
    parser.add_argument("--marker", "-m", default=None, help="Filter tests by marker (e.g. 'auth', 'invoices', 'superadmin')")
    parser.add_argument("--timeout", type=int, default=None, help="Explicit wait timeout in seconds")
    parser.add_argument("--ai-mode", choices=["real", "mock"], default=None, help="External AI service mode")
    parser.add_argument("--html", default=str(REPORTS_DIR / "report.html"), help="HTML report output path")
    parser.add_argument("--xml", default=str(REPORTS_DIR / "junit.xml"), help="JUnit XML report output path")
    return parser.parse_args()


def setup_environment(args):
    """Sets environment variables based on CLI flags."""
    if args.url:
        os.environ["AIA_TEST_BASE_URL"] = args.url
    if args.headed:
        os.environ["AIA_TEST_HEADLESS"] = "false"
    if args.timeout:
        os.environ["AIA_TEST_TIMEOUT"] = str(args.timeout)
    if args.ai_mode:
        os.environ["AIA_TEST_AI_MODE"] = args.ai_mode


def print_banner():
    print("=" * 72)
    print("   AI INVOICE ASSISTANT — AUTOMATED SELENIUM E2E TESTING SUITE")
    print("=" * 72)
    print(f" Python Interpreter : {sys.executable}")
    print(f" Working Directory  : {BASE_DIR}")
    print(f" HTML Report Target : {REPORTS_DIR / 'report.html'}")
    print(f" JUnit XML Target   : {REPORTS_DIR / 'junit.xml'}")
    print(f" Screenshot Folder  : {SCREENSHOTS_DIR}")
    print("=" * 72)


def run_pytest(args):
    """Executes pytest with all reporting flags."""
    pytest_cmd = [
        sys.executable,
        "-m",
        "pytest",
        "tests/e2e",
        f"--junitxml={args.xml}",
        f"--html={args.html}",
        "--self-contained-html",
    ]

    if args.filter:
        pytest_cmd.extend(["-k", args.filter])
    if args.marker:
        pytest_cmd.extend(["-m", args.marker])

    print(f"\n[Runner] Executing: {' '.join(pytest_cmd)}\n")
    start_time = time.time()
    result = subprocess.run(pytest_cmd, cwd=str(BASE_DIR))
    duration = time.time() - start_time
    return result.returncode, duration


def parse_and_display_summary(xml_path: str, duration: float):
    """Parses JUnit XML to present an actionable, structured terminal summary."""
    print("\n" + "=" * 72)
    print("                      E2E TEST EXECUTION SUMMARY")
    print("=" * 72)

    xml_file = Path(xml_path)
    if not xml_file.exists():
        print(f"[Warning] JUnit XML file was not generated at {xml_path}")
        return

    try:
        tree = ET.parse(xml_file)
        root = tree.getroot()

        # Handle testsuite or testsuites root
        suite = root if root.tag == "testsuite" else root.find("testsuite")
        if suite is None:
            suite = root

        total = int(suite.attrib.get("tests", 0))
        failures = int(suite.attrib.get("failures", 0))
        errors = int(suite.attrib.get("errors", 0))
        skipped = int(suite.attrib.get("skipped", 0))
        passed = max(0, total - failures - errors - skipped)

        print(f" Total Tests Run : {total}")
        print(f" \033[92mPASSED\033[0m          : {passed}")
        print(f" \033[91mFAILED\033[0m          : {failures + errors}")
        print(f" \033[93mSKIPPED/BLOCKED\033[0m : {skipped}")
        print(f" Total Duration  : {duration:.2f} seconds")
        print("-" * 72)

        # Inspect failure specifics
        failed_cases = []
        for case in suite.findall("testcase"):
            failure_el = case.find("failure") or case.find("error")
            if failure_el is not None:
                failed_cases.append({
                    "classname": case.attrib.get("classname", ""),
                    "name": case.attrib.get("name", ""),
                    "message": failure_el.attrib.get("message", "Failure without detailed message"),
                })

        if failed_cases:
            print("\n \033[91mFAILED TESTS DETAIL:\033[0m")
            for idx, fc in enumerate(failed_cases, 1):
                print(f"  {idx}. {fc['classname']}.{fc['name']}")
                print(f"     Reason: {fc['message'][:200]}")
            print(f"\n Check screenshots in: {SCREENSHOTS_DIR}")
        else:
            print("\n \033[92mAll executed tests PASSED successfully!\033[0m")

        print("=" * 72)
        print(f" Interactive HTML Report : file:///{Path(xml_path).parent / 'report.html'}")
        print(f" Machine JUnit XML       : file:///{xml_path}")
        print("=" * 72 + "\n")

    except Exception as e:
        print(f"[Error parsing JUnit report]: {e}")


def main():
    args = parse_arguments()
    setup_environment(args)
    print_banner()

    exit_code, duration = run_pytest(args)
    parse_and_display_summary(args.xml, duration)

    sys.exit(exit_code)


if __name__ == "__main__":
    main()
