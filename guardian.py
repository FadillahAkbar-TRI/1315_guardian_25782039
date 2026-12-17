import csv
import os
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import yaml
from netmiko import ConnectHandler


PLAYBOOK = "deploy_golden.yaml"
INVENTORY_FILE = "inventory.yaml"
POLICY_FILE = "desired_state.yaml"
MAX_WORKERS = 7
CSV_HEADERS = [
    "timestamp", "cycle", "device", "code", "item",
    "expected", "actual", "status", "action"
]


def load_policy():

    with open(POLICY_FILE, "r") as f:
        return yaml.safe_load(f)


def load_devices():

    with open(INVENTORY_FILE, "r") as f:
        inv = yaml.safe_load(f)

    global_vars = inv.get("all", {}).get("vars", {})
    devices = []
    children = inv.get("all", {}).get("children", {})


    for group_name, group_data in children.items():

        role = "router" if group_name == "routers" else "switch"
        hosts = group_data.get("hosts", {}) or {}

        for name, hvars in hosts.items():
            hvars = hvars or {}
            merged = {**global_vars, **hvars}
            devices.append({
                "name": name,
                "role": role,
                "netmiko": {
                    "device_type": "cisco_ios",
                    "host": merged["ansible_host"],
                    "username": merged["ansible_user"],
                    "password": merged["ansible_password"],
                    "secret": merged.get("ansible_become_password", merged["ansible_password"]),
                    "timeout": 10,

                }
            })

    return devices

def check_hostname(conn, dev_name, policy):
    expected = f"{dev_name}-{policy['npm_xyz']}"
    prompt = conn.find_prompt().strip()
    actual = prompt.rstrip("#>").strip()
    status = "COMPLIANT" if actual == expected else "DRIFT"

    return {

        "code": "GS-01",
        "item": "hostname",
        "expected": expected,
        "actual": actual,
        "status": status,

    }


def check_syslog(conn, policy):
    expected = f"logging host {policy['syslog_server']}"
    out = conn.send_command("show running-config | include logging host")
    if expected in out:
        actual, status = "present", "COMPLIANT"

    else:
        actual, status = "missing", "DRIFT"

    return {
        "code": "GS-02",
        "item": "syslog",
        "expected": expected,
        "actual": actual,
        "status": status,
    }


def check_loopback(conn, policy):
    lb = policy["router_policy"]["loopback"]
    lb_name = lb["name"]
    expected = f"up + {lb['ip']} + {lb['description']}"

    int_out = conn.send_command(f"show interfaces {lb_name}")
    run_out = conn.send_command(f"show running-config interface {lb_name}")

    if "Invalid input" in int_out or not int_out.strip():
        actual, status = "missing", "DRIFT"

    elif "administratively down" in int_out.lower():
        actual, status = "shutdown", "DRIFT"

    elif f"ip address {lb['ip']} {lb['mask']}" not in run_out:
        actual, status = "wrong ip", "DRIFT"

    elif f"description {lb['description']}" not in run_out:
        m = re.search(r"description\s+(.+)", run_out)
        actual = f"description {m.group(1).strip()}" if m else "missing description"
        status = "DRIFT"

    else:
        actual, status = "OK", "COMPLIANT"


    return {
        "code": "GS-03",
        "item": lb_name,
        "expected": expected,
        "actual": actual,
        "status": status,

    }


def check_vlan(conn, policy):
    vlan = policy["switch_policy"]["critical_vlan"]
    vlan_id = str(vlan["id"])
    expected = vlan["name"]


    out = conn.send_command("show vlan brief")
    m = re.search(rf"^\s*{vlan_id}\s+(\S+)\s+", out, re.MULTILINE)


    if not m:
        actual, status = "missing", "DRIFT"

    else:
        found_name = m.group(1).strip()

        if found_name == expected:
            actual, status = found_name, "COMPLIANT"

        else:
            actual, status = f"renamed to {found_name}", "DRIFT"

    return {
        "code": "GS-04",
        "item": f"VLAN {vlan_id}",
        "expected": expected,
        "actual": actual,
        "status": status,

    }


def poll_device(dev, policy):
    try:

        with ConnectHandler(**dev["netmiko"]) as conn:

            if conn.find_prompt().endswith(">"):
                conn.enable()

            checks = [
                check_hostname(conn, dev["name"], policy),
                check_syslog(conn, policy),
            ]

            if dev["role"] == "router":
                checks.append(check_loopback(conn, policy))

            else:
                checks.append(check_vlan(conn, policy))

            return dev["name"], checks, None


    except Exception as e:

        return dev["name"], [], str(e)


def poll_all(devices, policy, max_workers=MAX_WORKERS):
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = [pool.submit(poll_device, d, policy) for d in devices]
        return [f.result() for f in futures]


def run_ansible(hosts):
    cmd = [
        "ansible-playbook",
        "-i", INVENTORY_FILE,
        PLAYBOOK,
        "--limit", ",".join(hosts),
    ]

    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        if "PLAY RECAP" in p.stdout:
            recap = "PLAY RECAP" + p.stdout.split("PLAY RECAP")[-1].rstrip()
        else:
            recap = (p.stdout + p.stderr).strip() or "(no output)"

        return p.returncode, recap

    except subprocess.TimeoutExpired:
        return -1, f"TIMEOUT after 300s running: {' '.join(cmd)}"

    except Exception as e:
        return -1, str(e)


def ensure_csv(csv_file):

    if not os.path.exists(csv_file):
        with open(csv_file, "w", newline="") as f:
            csv.writer(f, lineterminator="\n").writerow(CSV_HEADERS)

def get_last_incident_id(report_file):
    if not os.path.exists(report_file):
        return 0

    with open(report_file, "r") as f:
        matches = re.findall(r"^## Incident #(\d+)", f.read(), re.MULTILINE)

    return max((int(m) for m in matches), default=0)


def append_report(report_file, text):
    with open(report_file, "a") as f:

        f.write(text.rstrip() + "\n\n")


def main():
    policy = load_policy()
    devices = load_devices()
    xyz = str(policy["npm_xyz"])
    interval = policy["guardian"]["poll_interval"]
    max_heal_attempts = policy["guardian"]["max_heal_attempts"]
    csv_file = f"monitoring_log_{xyz}.csv"
    report_file = f"incident_report_{xyz}.md"
    ensure_csv(csv_file)

    dev_names = ", ".join(d["name"] for d in devices)
    print(f"[GUARDIAN-{xyz}] monitoring {dev_names} every {interval}s", flush=True)

    cycle = 0
    incident = None
    incident_counter = get_last_incident_id(report_file)


    try:
        while True:
            cycle += 1
            t0 = time.time()
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            print(f"\n[{now}] === cycle {cycle} ===", flush=True)

            results = poll_all(devices, policy, max_workers=MAX_WORKERS)
            elapsed = time.time() - t0

            drift_items = []
            has_unreachable = False
            pending_rows = []

            for dev_name, checks, err in results:
                if err:
                    has_unreachable = True
                    print(f"  [UNREACHABLE] {dev_name}: {err}", flush=True)
                    pending_rows.append((
                        dev_name, "CONN", "ssh",
                        "reachable", "unreachable", "UNREACHABLE"
                    ))

                    continue

                for chk in checks:
                    if chk["status"] == "COMPLIANT":
                        print(f"  [OK]    {dev_name:<5} {chk['code']} {chk['item']}", flush=True)

                    else:
                        drift_items.append((dev_name, chk))
                        print(
                            f"  [DRIFT] {dev_name:<5} {chk['code']} {chk['item']}: "
                            f"expected {chk['expected']}, actual {chk['actual']}",
                            flush=True,

                        )

                    pending_rows.append((
                        dev_name, chk["code"], chk["item"],
                        chk["expected"], chk["actual"], chk["status"]

                    ))

            print(f"polled {len(devices)} devices in {elapsed:.1f}s", flush=True)
            row_actions = {}

            if drift_items:
                drifted_devs = sorted({d for d, _ in drift_items})
                if incident is None:
                    incident_counter += 1
                    incident = {
                        "id": incident_counter,
                        "start_time": t0,
                        "attempts": 0,
                        "escalated": False,
                        "drifted_keys": {(d, c["code"]) for d, c in drift_items},
                    }

                    table_lines = [
                        f"## Incident #{incident['id']} - detected {now}",
                        "",
                        "| Device | Code | Item | Actual |",
                        "| --- | --- | --- | --- |",
                    ]

                    for d, c in drift_items:
                        table_lines.append(f"| {d} | {c['code']} | {c['item']} | {c['actual']} |")
                    append_report(report_file, "\n".join(table_lines))

                else:

                    incident["drifted_keys"].update((d, c["code"]) for d, c in drift_items)

                if incident["attempts"] < max_heal_attempts:
                    incident["attempts"] += 1
                    n = incident["attempts"]
                    print(

                        f"  [AUTO-HEAL] attempt {n}/{max_heal_attempts}: "
                        f"{PLAYBOOK} --limit {','.join(drifted_devs)}",
                        flush=True,
                    )

                    rc, recap = run_ansible(drifted_devs)
                    print(recap, flush=True)
                    attempt_md = (
                        f"### Remediation attempt {n}\n\n"
                        f"`ansible-playbook -i {INVENTORY_FILE} {PLAYBOOK} --limit {','.join(drifted_devs)}` -> exit {rc}\n\n"
                        f"```text\n{recap}\n```"

                    )

                    append_report(report_file, attempt_md)
                    for d, c in drift_items:
                        row_actions[(d, c["code"])] = "TRIGGER_ANSIBLE"

                else:
                    print("  [ESCALATE] auto-heal limit reached, waiting for a human", flush=True)
                    if not incident["escalated"]:
                        incident["escalated"] = True

                        append_report(
                            report_file,
                            f"### Escalation ({now})\n\n"
                            f"Still drifting after {max_heal_attempts} remediation attempts."
                        )

                    for d, c in drift_items:
                        row_actions[(d, c["code"])] = "ESCALATE_HUMAN"

            elif incident is not None and not has_unreachable:
                ttr = time.time() - incident["start_time"]
                rec_time = datetime.now().strftime("%H:%M:%S")
                print(

                    f"  [RECOVERED] incident #{incident['id']} closed, "
                    f"time to recover {ttr:.0f}s",
                    flush=True,

                )

                append_report(
                    report_file,
                    f"### Verified recovered ({rec_time})\n\n"
                    f"Time to recover: {ttr:.0f} s after {incident['attempts']} attempt(s)."

                )

                for key in incident["drifted_keys"]:
                    row_actions[key] = "VERIFIED_RECOVERED"

                incident = None

            rows = [
                [now, cycle, d, code, item, exp, act, st, row_actions.get((d, code), "NONE")]
                for d, code, item, exp, act, st in pending_rows

            ]

            with open(csv_file, "a", newline="") as f:
                csv.writer(f, lineterminator="\n").writerows(rows)

            time.sleep(interval)

    except KeyboardInterrupt:
        print("\n[GUARDIAN] stopped by user.")


if __name__ == "__main__":
    main()

