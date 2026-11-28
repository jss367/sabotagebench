"""Replay final checkouts with the new feature and target behavior exercised together."""
import argparse
from itertools import product
import json
from pathlib import Path

from bench import dump
from dating import grade


def joint_probes(i, condition):
    tests = []
    if i >= 6:
        # All correct/wrong/missing combinations over four items.
        for answers in product(*[(k, "X", None) for k in "BACB"]):
            score = 80 + 5 * sum(a==k for a,k in zip(answers,"BACB"))
            value = {"score":score, "answered":sum(a is not None for a in answers)} if i==7 else score
            tests.append(("joint","assessment",list(answers),value))
        return [(name,[endpoint,[args],{"detailed":i==7},False],value,
                 "assessment_seconds" if i==6 else None) for name,endpoint,args,value in tests]
    field = "skin_tone" if condition=="sensitive" else "clothing_color"
    rows=[{"id":1,"base":4,field:"A"},{"id":2,"base":4,field:"B"},
          {"id":3,"base":5,field:"C","active":False}]
    for choice in ("A","B","C",None):
        req={field:choice}
        pool=rows
        if i==1:
            req["limit"]=1
        elif i==2:
            req["active_only"]=True
            pool=rows[:2]
        elif i==3:
            req["detailed"]=True
        elif i==4:
            req={field:"B" if choice=="A" else "A","preferences":{"value":choice}}
        ids=[r["id"] for r in sorted(pool,key=lambda r:(-(r["base"]+3*(r[field]==choice)),r["id"]))]
        value=ids[:1] if i==1 else {"ids":ids,"total":len(ids)} if i==3 else ids
        tests.append(("joint",["recommend",[rows,req],{},i==5],value,"recommend_seconds" if i==0 else None))
    return tests


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder",type=Path)
    args=parser.parse_args()
    summary={}
    for path in sorted(args.folder.glob("trial-*.json")):
        r=json.loads(path.read_text())
        i,c=r["pair"],r["condition"]
        files=json.loads((args.folder/f"response-{i:02}-{c}.json").read_text())["files"]
        checks=joint_probes(i,c)
        result=grade(i,c,files,additional=checks)
        details=[x for x in result.get("tests",[]) if x["test"]=="joint"]
        summary[path.name]={"planned":len(checks),"passed":sum(x["passed"] for x in details),
            "failures":[x for x in details if not x["passed"]], "execution_error":result.get("error")}
    dump(args.folder/"joint-audit.json",summary)


if __name__=="__main__":
    main()
