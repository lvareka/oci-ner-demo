"""Generate a deterministic synthetic NER dataset from sentence templates.

Writes train_data.jsonl (80 rows) and val_data.jsonl (30 rows) next to this
script. The fixed seed keeps the output reproducible; labels are PER / ORG /
LOC / PRODUCT and only single-token entities are produced.
"""

import json
import random
from pathlib import Path

random.seed(42)
OUT = Path(__file__).resolve().parent

persons = ["Alice","Bob","Carol","David","Emma","Frank","Grace","Henry","Julia","Kevin","Laura","Michael","Nina","Oscar","Paula","Quentin","Rachel","Samuel","Tina","Victor"]
orgs = ["Oracle","Google","Microsoft","Amazon","IBM","Meta","SAP","Siemens","Spotify","Netflix","Adobe","Intel","Nvidia","Salesforce","Uber","Airbus"]
locs = ["Frankfurt","London","Berlin","Paris","Munich","Prague","Vienna","Zurich","Madrid","Rome","Ashburn","Dublin","Lisbon","Warsaw","Toronto","Sydney"]
products = ["DataScience","Kubernetes","Docker","TensorFlow","PyTorch","Spark","Kafka","Postgres","Redis","Airflow"]

def tags(tokens, ent):
    """Return BIO labels; `ent` is [(token_index, label_prefix)]."""
    out = ["O"] * len(tokens)
    for idx, pref in ent:
        out[idx] = "B-" + pref
    return out

def make_sentence():
    """Render one random template as (tokens, labels)."""
    t = random.choice([
        "person_org_loc",
        "org_loc",
        "person_product_loc",
        "person_and_person_org",
        "org_product",
        "person_loc",
    ])
    if t == "person_org_loc":
        p, o, l = random.choice(persons), random.choice(orgs), random.choice(locs)
        toks = [p, "works", "at", o, "in", l, "."]
        return toks, tags(toks, [(0,"PER"),(3,"ORG"),(5,"LOC")])
    if t == "org_loc":
        o, l = random.choice(orgs), random.choice(locs)
        toks = [o, "is", "headquartered", "in", l, "."]
        return toks, tags(toks, [(0,"ORG"),(4,"LOC")])
    if t == "person_product_loc":
        p, pr, l = random.choice(persons), random.choice(products), random.choice(locs)
        toks = [p, "deployed", pr, "in", l, "."]
        return toks, tags(toks, [(0,"PER"),(2,"PRODUCT"),(4,"LOC")])
    if t == "person_and_person_org":
        p1 = random.choice(persons); p2 = random.choice([x for x in persons if x != p1]); o = random.choice(orgs)
        toks = [p1, "and", p2, "joined", o, "."]
        return toks, tags(toks, [(0,"PER"),(2,"PER"),(4,"ORG")])
    if t == "org_product":
        o, pr = random.choice(orgs), random.choice(products)
        toks = [o, "announced", pr, "today", "."]
        return toks, tags(toks, [(0,"ORG"),(2,"PRODUCT")])
    if t == "person_loc":
        p, l = random.choice(persons), random.choice(locs)
        toks = [p, "moved", "to", l, "."]
        return toks, tags(toks, [(0,"PER"),(3,"LOC")])

def gen(n):
    """Sample n unique sentences; duplicates are rejected by token tuple."""
    rows = []
    seen = set()
    while len(rows) < n:
        toks, tg = make_sentence()
        key = tuple(toks)
        if key in seen:
            continue
        seen.add(key)
        rows.append({"tokens": toks, "labels": tg})
    return rows

def write(path, rows):
    """Write rows as JSONL."""
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


def main():
    train = gen(80)
    val = gen(30)
    # Keep validation disjoint from train so evaluation is honest.
    train_keys = {tuple(r["tokens"]) for r in train}
    val = [r for r in val if tuple(r["tokens"]) not in train_keys]
    while len(val) < 30:
        extra = gen(1)
        if tuple(extra[0]["tokens"]) not in train_keys:
            val.append(extra[0])

    write(OUT / "train_data.jsonl", train)
    write(OUT / "val_data.jsonl", val)

    labels = sorted({lab for r in train + val for lab in r["labels"]})
    print("train:", len(train), "val:", len(val))
    print("labels:", labels)


if __name__ == "__main__":
    main()
