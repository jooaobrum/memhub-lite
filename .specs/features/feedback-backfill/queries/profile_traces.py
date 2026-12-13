"""Read-only profile of an MLflow experiment for the feedback backfill plan (Source behavior rows).

    MLFLOW_TRACKING_URI=... uv run --with mlflow python .specs/features/feedback-backfill/queries/profile_traces.py <experiment> [max_traces]

Prints counts and the SHAPE of what the backfill relies on (keys and types, never values, except the
user_feedback values themselves and span names). Writes nothing. Paste the output into the chat.
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from typing import Any


def shape(value: Any, depth: int = 0) -> Any:
    """Keys and types of a value, no content."""
    if isinstance(value, str):
        try:
            return {"json": shape(json.loads(value), depth)} if value[:1] in "[{" else "str"
        except ValueError:
            return "str"
    if isinstance(value, dict) and depth < 3:
        return {k: shape(v, depth + 1) for k, v in list(value.items())[:15]}
    if isinstance(value, list) and depth < 3:
        return [shape(value[0], depth + 1)] if value else []
    return type(value).__name__


def main(experiment: str, limit: int) -> None:
    import mlflow

    client = mlflow.MlflowClient()
    exp = client.get_experiment_by_name(experiment)
    seen, token = [], None
    while len(seen) < limit:
        page = client.search_traces(locations=[exp.experiment_id], order_by=["timestamp_ms ASC"], page_token=token)
        seen += list(page)
        token = page.token
        if not token:
            break
    seen = seen[:limit]
    tags, users, untagged, same_rater = Counter(), set(), 0, 0
    names, values, sources, per_trace, meta_keys, rationale = Counter(), Counter(), Counter(), Counter(), Counter(), 0
    overridden = invalid = 0
    span_types, tool_names, tool_status = Counter(), Counter(), Counter()
    sample_request = sample_response = sample_tool = None
    for t in seen:
        info = t.info
        tags.update(k for k in {**(info.trace_metadata or {}), **(info.tags or {})} if k.startswith("mlflow.trace"))
        user = {**(info.trace_metadata or {}), **(info.tags or {})}.get("mlflow.trace.user")
        users.add(user) if user else None
        untagged += not user
        fb = [a for a in (getattr(info, "assessments", None) or []) if a.name == "user_feedback"]
        raters = Counter(getattr(getattr(a, "source", None), "source_id", None) for a in fb)
        same_rater += any(n > 1 for n in raters.values())
        names.update(a.name for a in (getattr(info, "assessments", None) or []))
        per_trace[len(fb)] += 1
        for a in fb:
            value = getattr(getattr(a, "feedback", None), "value", getattr(a, "value", None))
            values[repr(value)] += 1
            src = getattr(a, "source", None)
            sources[(getattr(src, "source_type", None), "same as trace user" if getattr(src, "source_id", None) == (
                info.trace_metadata or {}).get("mlflow.trace.user") else "other")] += 1
            meta_keys.update((a.metadata or {}).keys())
            rationale += bool(getattr(a, "rationale", None))
            overridden += bool(getattr(a, "overrides", None))
            invalid += getattr(a, "valid", True) is False
        sample_request = sample_request or shape(t.data.request)
        sample_response = sample_response or shape(t.data.response)
        for s in t.data.spans:
            span_types[str(s.span_type)] += 1
            if str(s.span_type) == "TOOL":
                tool_names[s.name] += 1
                tool_status[str(getattr(s.status, "status_code", None))] += 1
                sample_tool = sample_tool or {"inputs": shape(s.inputs), "outputs": shape(s.outputs)}
    out = {
        "traces_read": len(seen), "trace_tags": tags,
        "distinct_users": len(users), "traces_without_user": untagged,
        "user_id_looks_like": sorted({"email" if "@" in u else "uuid" if len(u) == 36 and u.count("-") == 4
                                      else "other" for u in users}),
        "ratings_by_same_rater_on_one_trace": same_rater, "assessment_names": names,
        "user_feedback_per_trace": per_trace, "user_feedback_values": values,
        "rater_source_type_and_identity": {str(k): v for k, v in sources.items()},
        "user_feedback_metadata_keys": meta_keys, "user_feedback_with_rationale": rationale,
        "user_feedback_overriding_another": overridden, "user_feedback_invalid": invalid,
        "span_types": span_types, "tool_span_names": tool_names, "tool_span_status": tool_status,
        "request_shape": sample_request, "response_shape": sample_response, "tool_span_shape": sample_tool,
    }
    print(json.dumps(out, indent=2, default=dict))


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 500)
