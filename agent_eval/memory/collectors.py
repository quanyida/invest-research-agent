def memory(row):
    memory = {key: row[field] for key, field in (("context", "memory_context"),
              ("writes", "memory_write"), ("ranking", "ranking")) if field in row}
    if "ranking" in row:
        memory["ranking_source"] = "independent_probe"
    if "memory_write" in row:
        memory["write_source"] = row.get("write_source", "event")
    if "trace" in row:
        if "writes" in memory:
            memory["write_event"] = memory.pop("writes")
        memory.update(row["trace"])
        memory["write_source"] = "memory_extract"
    return {"memory": memory}


def trace_memory(row):
    from .capture import monitor
    return monitor(row)
