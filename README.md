# Autonomous Network Guardian (`1315_guardian_25782039`)

A self-healing network automation system built for the **PIE 1315 Pemrograman Jaringan II** final project at **Politeknik Negeri Lampung**. 

This project continuously monitors 7 virtualized Cisco devices (`R1`, `CORE`, `S1–S5`) in **PNETLab** from a Network Automation Controller (`NAC-039`), detects configuration drift against a single source of truth (`desired_state.yaml`), and automatically triggers idempotent **Ansible** playbooks strictly on drifted nodes.

---

## ⚙️ How It Works (Architecture Loop)

Every **15 seconds**, `guardian.py` executes the following closed-loop workflow:

1. **Poll (Parallel):** Connects to all 7 devices simultaneously via SSH using `Netmiko` and Python `ThreadPoolExecutor` (`max_workers=7`).
2. **Compare:** Validates actual device state against the golden state defined in `desired_state.yaml` (`GS-01` to `GS-04`).
3. **Heal (Targeted):** If drift is detected, calls `deploy_golden.yaml --limit <drifted_hosts>` via `subprocess.run`. Healthy and `UNREACHABLE` devices are never touched.
4. **Verify & Report:** Re-checks on the next cycle to confirm recovery (`VERIFIED_RECOVERED`), measures **time to recover**, and logs everything to CSV and Markdown incident reports.
5. **Escalate:** Stops calling Ansible and escalates to a human (`ESCALATE_HUMAN`) if drift persists after **3 remediation attempts**.

---

## 📋 Golden State Policy (`desired_state.yaml`)

| Code | Target Devices | Item | Standard Requirement |
| :--- | :--- | :--- | :--- |
| **GS-01** | All 7 | Hostname | `<name>-039` (e.g., `R1-039`, `S3-039`) |
| **GS-02** | All 7 | Syslog | `logging host <NAC_IP>` |
| **GS-03** | `R1` | Critical Loopback | `Loopback39` (`up`), `10.39.39.1/32`, description `PROTECTED_BY_GUARDIAN_039` |
| **GS-04** | `CORE`, `S1–S5` | Critical VLAN | `VLAN 539`, name `GUARDIAN_039` |

*(Sabotage Variant A tested: `R1` loopback shutdown, `S3` missing VLAN, and `CORE` missing syslog host.)*

---

## 📂 Repository Structure

| File | Description |
| :--- | :--- |
| `guardian.py` | Main Python daemon for parallel polling, drift detection, auto-healing, and reporting |
| `desired_state.yaml` | Single source of truth defining golden state policies, poll interval, and retry limits |
| `deploy_golden.yaml` | Idempotent Ansible playbook used for both baseline provisioning and auto-remediation |
| `inventory.yaml` | Device inventory containing management IPs and roles for the 7 Cisco nodes |
| `ansible.cfg` | Ansible configuration file |
| `monitoring_log_039.csv` | Automated telemetry log recording every check per device per cycle |
| `incident_report_039.md` | Automated Markdown incident report detailing drift detection, remediation attempts, and time to recover |

---

## 🚀 Usage

1. **Provision / verify idempotency (baseline):**

```bash
ansible-playbook deploy_golden.yaml -v
```

*(A 2nd run must return `changed=0` on all 7 devices.)*

2. **Start the self-healing guardian:**

```bash
python3 guardian.py
```

3. **Run the escalation test (simulated playbook failure):**

```bash
python3 -c "import guardian; guardian.PLAYBOOK='x.yaml'; guardian.main()"
```

---

## 🛠️ Tech Stack

* **Languages & Libraries:** Python 3, `Netmiko`, `PyYAML`, `concurrent.futures` (`ThreadPoolExecutor`), `subprocess`
* **Automation & IaC:** Ansible (`cisco.ios.ios_interfaces`, `cisco.ios.ios_config`)
* **Lab Environment:** PNETLab (Cisco IOSv / IOL), Docker (`NAC-039`), `syslog-ng`

---

## 👤 Author

**Fadillah Akbar** (`25782039`)  
D-IV Teknologi Rekayasa Internet — Politeknik Negeri Lampung  
GitHub: [@FadillahAkbar-TRI](https://github.com/FadillahAkbar-TRI)
