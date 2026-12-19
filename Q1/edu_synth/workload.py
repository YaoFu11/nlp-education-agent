from .contracts import require, plain


def workload_vote(obj):
    require(obj.get("direction") in ("up","down") and obj.get("winner") in ("A","B","tie"), "invalid winner")
    require(plain(obj.get("reason"),500),"missing evidence")
    for side in "AB":
        require(obj.get("level_"+side) in ("basic","advanced","standard"),"level")
        for key in ("hint_","valid_"):
            require(type(obj.get(key+side)) is bool,"missing criterion")
    return obj


def compare_levels(client,row):
    votes=[]
    for side in "AB":
        other="B" if side=="A" else "A"
        data=dict(dialogue=row["prompt"],replies={side:row["chosen"],other:row["rejected"]})
        obj=client.call("workload",data,400,workload_vote)
        expected=("advanced","basic") if row["direction"]=="up" else ("basic","advanced")
        aligned=(obj["direction"]==row["direction"] and (obj["level_"+side],obj["level_"+other])==expected
                 and all(obj[k+s] for k in ("valid_","hint_") for s in "AB"))
        votes.append(dict(obj,side=side,defect="difficulty_mismatch" if aligned else "other"))
    return votes
