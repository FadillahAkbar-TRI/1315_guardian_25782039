import csv
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import yaml
from netmiko import ConnectHandler


PLAYBOOK = "deploy_golden.yaml"
INVENTORY_FILE = "inventory.yaml"
POLICY_FILE = "desired_state.yaml"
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


def poll_all(devices, policy, max_workers=7):
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = [pool.submit(poll_device, d, policy) for d in devices]
        return [f.result() for f in futures]


def ensure_csv(csv_file):
    if not os.path.exists(csv_file):
        with open(csv_file, "w", newline="") as f:
            csv.writer(f).writerow(CSV_HEADERS)

def main():
    policy = load_policy()
    devices = load_devices()
    xyz = policy["npm_xyz"]
    interval = policy["guardian"]["poll_interval"]
    csv_file = f"monitoring_log_{xyz}.csv"
    ensure_csv(csv_file)


    dev_names = ", ".join(d["name"] for d in devices)
    print(f"[GUARDIAN-{xyz}] monitoring {dev_names} every {interval}s")


    cycle = 0

    try:

        while True:
            cycle += 1
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            print(f"\n[{now}] === cycle {cycle} ===")


            t0 = time.time()
            results = poll_all(devices, policy, max_workers=len(devices))
            elapsed = time.time() - t0



            rows = []

            for dev_name, checks, err in results:

                if err:
                    print(f"  [UNREACHABLE] {dev_name}: {err}")
                    rows.append([
                        now, cycle, dev_name, "CONN", "ssh",
                        "reachable", "unreachable", "UNREACHABLE", "NONE"

                    ])

                    continue

                for chk in checks:

                    if chk["status"] == "COMPLIANT":
                        print(f"  [OK]    {dev_name:<5} {chk['code']} {chk['item']}")

                    else:
                        print(

                            f"  [DRIFT] {dev_name:<5} {chk['code']} {chk['item']}: "
                            f"expected {chk['expected']}, actual {chk['actual']}"

                        )

                    rows.append([

                        now, cycle, dev_name, chk["code"], chk["item"],
                        chk["expected"], chk["actual"], chk["status"], "NONE"

                    ])



            print(f"polled {len(devices)} devices in {elapsed:.1f}s")

            with open(csv_file, "a", newline="") as f:
                csv.writer(f).writerows(rows)

            time.sleep(interval)

    except KeyboardInterrupt:
        print("\n[GUARDIAN] stopped by user.")


if __name__ == "__main__":

    main()

