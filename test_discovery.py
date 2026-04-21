import subprocess
import sys
import time
import json
import argparse
import urllib.request
import urllib.error
from datetime import datetime

REST_BASE = "http://127.0.0.1:8080"
EXPECTED_HOSTS = 4

PASS = "\033[92m[PASS]\033[0m"
FAIL = "\033[91m[FAIL]\033[0m"
INFO = "\033[94m[INFO]\033[0m"
WARN = "\033[93m[WARN]\033[0m"
SEP = "─" * 55

results = {"pass": 0, "fail": 0}


# ---------------- REST ---------------- #

def rest_get(path):
    try:
        with urllib.request.urlopen(REST_BASE + path, timeout=5) as resp:
            return json.loads(resp.read())
    except:
        return None


# ---------------- HELPERS ---------------- #

def check(cond, ok, bad):
    if cond:
        print(f"  {PASS} {ok}")
        results["pass"] += 1
    else:
        print(f"  {FAIL} {bad}")
        results["fail"] += 1


def section(title):
    print(f"\n{SEP}\n  TEST: {title}\n{SEP}")


# 🔥 FORCE TRAFFIC (FIXES YOUR FAILING TEST)
def generate_traffic():
    pairs = [
        ("h1", "10.0.0.2"),
        ("h2", "10.0.0.1"),
        ("h3", "10.0.0.4"),
        ("h4", "10.0.0.3"),
    ]

    for h, ip in pairs:
        subprocess.Popen(
            ["mnexec", "-a", h, "ping", "-c", "2", "-W", "1", ip],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL
        )


# ---------------- TEST 1 ---------------- #

def test_host_join():
    section("Host Join Detection")

    data = rest_get("/hosts")
    if not data:
        print(f"  {FAIL} REST API unreachable")
        results["fail"] += 1
        return

    count = data.get("count", 0)

    check(
        count >= EXPECTED_HOSTS,
        f"{count} hosts discovered",
        f"Only {count} hosts found"
    )


# ---------------- TEST 2 ---------------- #

def test_dynamic_update():
    section("Dynamic Update")

    before = rest_get("/hosts")
    if not before:
        print(f"  {FAIL} REST API unreachable")
        results["fail"] += 1
        return

    before_counts = {h["mac"]: h["packet_count"] for h in before["hosts"]}

    print(f"  {INFO} Generating traffic...")
    generate_traffic()
    time.sleep(4)   # 🔥 give controller time

    after = rest_get("/hosts")
    if not after:
        print(f"  {FAIL} REST API unreachable")
        results["fail"] += 1
        return

    increased = sum(
        1 for h in after["hosts"]
        if h["packet_count"] > before_counts.get(h["mac"], 0)
    )

    check(
        increased > 0,
        f"{increased} hosts packet count increased",
        "No packet count increase detected"
    )


# ---------------- TEST 3 ---------------- #

def test_rest_api():
    section("REST API")

    data = rest_get("/hosts")
    if not data:
        results["fail"] += 1
        return

    sample = data["hosts"][0]

    mac_test = rest_get(f"/hosts/{sample['mac']}")
    check(
        mac_test is not None,
        "MAC query works",
        "MAC query failed"
    )

    stats = rest_get("/hosts/stats")
    check(
        stats is not None,
        "Stats API works",
        "Stats API failed"
    )


# ---------------- TEST 4 ---------------- #

def test_flow_table():
    section("Flow Table")

    res = subprocess.run(
        ["ovs-ofctl", "dump-flows", "s1"],
        capture_output=True, text=True
    )

    check(
        res.returncode == 0,
        "Flow table accessible",
        "Could not read flow table"
    )


# ---------------- TEST 5 ---------------- #

def test_regression():
    section("Regression Checks")

    data = rest_get("/hosts")
    if not data:
        results["fail"] += 1
        return

    hosts = data["hosts"]

    check(
        all(h["packet_count"] >= 1 for h in hosts),
        "All hosts have valid packet counts",
        "Invalid packet count detected"
    )

    check(
        all(h["port"] > 0 for h in hosts),
        "All hosts have valid ports",
        "Invalid port detected"
    )


# ---------------- SUMMARY ---------------- #

def summary():
    total = results["pass"] + results["fail"]

    print(f"\n{'═'*55}")
    print(f"  RESULTS: {results['pass']}/{total}")
    if results["fail"] == 0:
        print(f"{PASS} ALL PASSED")
    else:
        print(f"{FAIL} {results['fail']} FAILED")
    print(f"{'═'*55}")


# ---------------- MAIN ---------------- #

if __name__ == "__main__":
    print("\n=== SDN TEST SUITE ===")

    test_host_join()
    test_dynamic_update()
    test_rest_api()
    test_flow_table()
    test_regression()

    summary()

    sys.exit(0 if results["fail"] == 0 else 1)