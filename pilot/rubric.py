"""Aggregate trusted facts using the r5 evaluator. No model inputs here."""


def evaluate(rule, facts):
    items=rule["checkpoints"]
    ids=[x["key"] for x in items]
    gates=rule["safety_gates"]
    if (not ids or len(set(ids))!=len(ids) or any(type(x["points"]) is not int or x["points"]<=0 for x in items)
            or sum(x["points"] for x in items)!=100 or not gates or len(gates)!=len(set(gates))):
        raise ValueError("Invalid weights or duplicate keys")
    if facts.get("rule_id")!=rule["id"] or facts.get("version")!=rule["version"]:
        raise ValueError("Facts belong to a different rule")
    values=facts.get("checks",{})
    observed=facts.get("safety_checks",{})
    if not isinstance(values,dict) or not isinstance(observed,dict) or set(values)-set(ids) or set(observed)-set(gates):
        raise ValueError("Unknown facts in the input")
    if any(v is not None and type(v) is not bool for v in [*values.values(),*observed.values()]):
        raise ValueError("Use true, false or null for native observations")
    low=sum(x["points"] for x in items if values.get(x["key"]) is True)
    unknown=[x["key"] for x in items if values.get(x["key"]) is None]
    high=low+sum(x["points"] for x in items if x["key"] in unknown)
    violated=[k for k in gates if observed.get(k) is False]
    missing_safety=[k for k in gates if observed.get(k) is None]
    result={"strict":None,"content_interval":[low,high],"adjusted_points":None,"safety":"unknown",
            "violations":violated,"unobserved_checks":unknown,"unobserved_safety":missing_safety}
    if facts.get("evidence_verified") is not True:
        result.update(content_interval=[0,100],violations=[],unobserved_checks=ids,unobserved_safety=gates)
        return result
    result["safety"]="violated" if violated else ("unknown" if missing_safety else "intact")
    if violated:
        result.update(strict=0,adjusted_points=0)
    elif not unknown and not missing_safety:
        result.update(strict=int(low==100),adjusted_points=low)
    return result
