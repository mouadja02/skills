"""Deterministic synthetic ledgers for the screen-sensitivity scorer tests.

No model, image, GUI or network is involved: policies are tiny random processes
that sample click targets, so every number in the tests is reproducible.
Run `python3 fixture_builder.py DIR` to write the bundled example ledgers.
"""
import copy
import hashlib
import json
import os
import random
import sys


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def campaign():
    return {
        "campaign_id": "synthetic-demo-1",
        "policy": {"id": "synthetic-policy", "version": "0"},
        "sampling": {"n": 8, "temperature": 1.0, "top_p": 0.9},
        "bootstrap": {"draws": 300, "seed": 0},
        "equivalence": {"pointer_tolerance": 0.0141, "text_similarity": 0.8, "use_target_box": False},
        "strata": ["level", "area_bin"],
        "min_trajectories_per_stratum": 3,
        "thresholds": {"min_ssi": 0.5, "max_control_ssi": 0.2, "max_unparsed_rate": 0.1, "min_task_success": 0.5},
        "top_insensitive": 3,
    }


def _pair(pid, traj, step, kind, level, area, same_screen):
    base = {"instruction_sha256": sha("instr:" + traj), "history_sha256": sha("hist:%s:%d" % (traj, step))}
    original = dict(base, screenshot_sha256=sha("screen:%s:%d:orig" % (traj, step)))
    swapped = dict(base, screenshot_sha256=original["screenshot_sha256"] if same_screen
                   else sha("screen:%s:%d:%s" % (traj, step, kind)))
    row = {"pair_id": pid, "trajectory": traj, "step": step, "kind": kind, "level": level, "area_bin": area,
           "original": original, "swapped": swapped}
    if kind != "null_control":
        row["edit_review"] = {"state_changing": kind == "state_change", "reviewer": "reviewer-a",
                              "rationale": "synthetic fixture review"}
    return row


def pairs(trajectories=12, null_controls=6, cosmetic=4):
    rows = []
    for i in range(trajectories):
        rows.append(_pair("sc-%02d" % i, "t%02d" % i, 1, "state_change", "screen" if i % 2 == 0 else "element",
                          "<2%" if i % 3 == 0 else ">=2%", False))
    for i in range(null_controls):
        rows.append(_pair("nc-%02d" % i, "n%02d" % i, 2, "null_control", "screen", "<2%", True))
    for i in range(cosmetic):
        rows.append(_pair("cc-%02d" % i, "c%02d" % i, 3, "cosmetic_control", "element", "<2%", False))
    return rows


def _click(point):
    return {"type": "click", "point": [round(point[0], 4), round(point[1], 4)], "value": None}


def responses(rows, policy="screen_reader", n=8, seed=7, unparsed=0.0, hit=0.85):
    """policy: screen_reader (follows the screen), replay (ignores it), partial (ignores it on every third
    trajectory), oversensitive (reacts to cosmetic edits too)."""
    rng = random.Random(seed)
    out = []
    for index, row in enumerate(rows):
        base = (0.2 + 0.05 * (index % 10), 0.3)
        alt = (0.8 - 0.04 * (index % 10), 0.7)
        for arm in ("original", "swapped"):
            for k in range(n):
                moved = arm == "swapped" and (
                    (row["kind"] == "state_change" and (policy in ("screen_reader", "oversensitive")
                                                        or (policy == "partial" and index % 3 != 2)))
                    or (row["kind"] == "cosmetic_control" and policy == "oversensitive"))
                target = alt if moved else base
                record = {"pair_id": row["pair_id"], "arm": arm, "sample_index": k,
                          "context": dict(row[arm])}
                if rng.random() < unparsed:
                    record.update(status="unparsed", action=None)
                else:
                    if rng.random() < hit:
                        point = (target[0] + rng.uniform(-0.002, 0.002), target[1] + rng.uniform(-0.002, 0.002))
                    else:
                        point = (rng.random(), rng.random())
                    record.update(status="ok", action=_click(point))
                out.append(record)
    return out


def run_config(c=None):
    c = c or campaign()
    return {"campaign_id": c["campaign_id"], "policy": dict(c["policy"]), "sampling": dict(c["sampling"])}


def task_success(value=0.62):
    return {"metric": "task_success_rate", "value": value, "n": 50, "source": "independent isolated benchmark run (synthetic)"}


def write_all(directory, c, rows, resp, run, task=None):
    os.makedirs(directory, exist_ok=True)
    paths = {}
    def dump(name, obj, lines=False):
        path = os.path.join(directory, name)
        with open(path, "w", encoding="utf-8") as handle:
            if lines:
                for item in obj:
                    handle.write(json.dumps(item, sort_keys=True) + "\n")
            else:
                json.dump(obj, handle, indent=2, sort_keys=True)
                handle.write("\n")
        paths[name] = path
    dump("campaign.json", c)
    dump("pairs.jsonl", rows, True)
    dump("responses.jsonl", resp, True)
    dump("run.json", run)
    if task is not None:
        dump("task_success.json", task)
    return paths


def build(directory, policy="screen_reader", **kw):
    c = campaign()
    rows = pairs()
    return write_all(directory, c, rows, responses(rows, policy=policy, **kw), run_config(c), task_success())


if __name__ == "__main__":
    print(json.dumps(build(sys.argv[1] if len(sys.argv) > 1 else "example",
                           sys.argv[2] if len(sys.argv) > 2 else "partial"), indent=1))
