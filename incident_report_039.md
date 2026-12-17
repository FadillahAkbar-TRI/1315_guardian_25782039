## Incident #1 - detected 2026-12-17 12:30:31

| Device | Code | Item | Actual |
| --- | --- | --- | --- |
| R1 | GS-03 | Loopback39 | shutdown |
| CORE | GS-02 | syslog | missing |
| S3 | GS-04 | VLAN 539 | missing |

### Remediation attempt 1

`ansible-playbook -i inventory.yaml deploy_golden.yaml --limit CORE,R1,S3` -> exit 0

```text
PLAY RECAP *********************************************************************
CORE                       : ok=3    changed=1    unreachable=0    failed=0    skipped=0    rescued=0    ignored=0   
R1                         : ok=4    changed=1    unreachable=0    failed=0    skipped=0    rescued=0    ignored=0   
S3                         : ok=3    changed=1    unreachable=0    failed=0    skipped=0    rescued=0    ignored=0
```

### Verified recovered (12:31:49)

Time to recover: 78 s after 1 attempt(s).

