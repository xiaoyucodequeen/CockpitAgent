"""Check the published task catalog without database, model services or hardware."""
import csv
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent

def check(version, expected):
    tasks = [json.loads(line) for line in (ROOT / f"ivi_tasks_{version}.jsonl").read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    with (ROOT / f"ivi_tasks_{version}.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    if len(tasks) != expected or len(rows) != expected:
        raise ValueError(f"{version}: expected {expected} tasks")
    if {t["task_id"] for t in tasks} != {f"T{i:02d}" for i in range(1, expected+1)}:
        raise ValueError(f"{version}: invalid or duplicate task IDs")
    csv_by_id = {r["task_id"]: r for r in rows}
    if len(csv_by_id) != expected:
        raise ValueError(f"{version}: duplicate CSV task IDs")
    for task in tasks:
        row = csv_by_id[task["task_id"]]
        if set(task) != set(row):
            raise ValueError(f"{version}/{task['task_id']}: fields differ")
        for key, value in task.items():
            expected_value = "" if value is None else str(value)
            if row[key] != expected_value:
                raise ValueError(f"{version}/{task['task_id']}/{key}: CSV and JSONL differ")
    print(f"{version}: {expected} tasks; unique IDs and CSV/JSONL agreement verified")
    if version == "v2":
        counts = Counter(t["scenario"] for t in tasks)
        if sorted(counts.values()) != [5, 8, 11, 16]:
            raise ValueError("v2: scenario distribution differs from documented catalog")
        print("v2: four scenario counts verified (11, 16, 8, 5)")

if __name__ == "__main__":
    check("v2", 40)
